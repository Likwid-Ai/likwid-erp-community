"""
Pool machine-count override (preview + save) for Pending pool plans.

Completion model (documented):
- days_needed = ceil(capacity / (N * capacity_per_machine)) using Decimal (no division if cpm invalid).
- Last calendar day of work: plan.date + (days_needed - 1) when days_needed >= 1 (inclusive calendar days).
- pool_allocation_schedule: day 1..days_needed; full days use N machines; last day uses only machines
  needed for remaining quantity (partial day).

Pool availability: aggregates daily machine usage the same way as asset availability / scheduler
(schedule rows → calendar dates; else constant machines per day through estimated_completion_date;
if end date missing, applies constant load from plan.date for 365 days — conservative).
Overdue active plans (still Pending / In Progress): if the last scheduled day or estimated_completion_date
is before today, usage is extended through today so pools are not shown as free while work is unfinished.

Validation calls MultiMachineScheduler.get_pool_availability(pool, from_date=today) and also
recomputes daily totals with this plan swapped to N (must not exceed pool.total_machines_in_pool).

Override history: scheduling_metadata['override_history'] keeps last 50 entries; older entries
moved to scheduling_metadata['override_history_archive'] (single archive list, capped loosely).
"""

from __future__ import annotations

import logging
from collections import defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_UP
from types import SimpleNamespace
from typing import Any, Dict, List, Optional, Tuple

from django.utils import dateparse
from django.utils import timezone

from spout.models import Production_Plan
from spout.multi_machine_scheduler import MultiMachineScheduler

logger = logging.getLogger(__name__)

OVERRIDE_HISTORY_MAX = 50


def aggregate_pool_daily_machines_for_plans(
    plans,
    horizon_days: int = 365,
) -> Dict[date, int]:
    """
    Sum per-calendar-day pool machine usage for the given plans (queryset or list).
    Aligns with machinery availability column semantics.
    """
    today = timezone.now().date()
    horizon_end = today + timedelta(days=horizon_days)
    out: Dict[date, int] = defaultdict(int)

    for plan in plans:
        plan_date = plan.date
        if plan_date is None:
            continue
        machines_fallback = int(plan.machines_allocated_from_pool or 0)

        if plan.pool_allocation_schedule:
            try:
                last_scheduled: Optional[date] = None
                last_scheduled_machines = 0
                for day_info in plan.pool_allocation_schedule:
                    day_number = int(day_info.get("day", 1))
                    allocation_date = plan_date + timedelta(days=day_number - 1)
                    machines_used = int(day_info.get("machines_used", 0))
                    out[allocation_date] += machines_used
                    if last_scheduled is None or allocation_date > last_scheduled:
                        last_scheduled = allocation_date
                        last_scheduled_machines = machines_used
                if (
                    last_scheduled is not None
                    and last_scheduled < today
                    and today <= horizon_end
                ):
                    extend_machines = max(machines_fallback, last_scheduled_machines)
                    if extend_machines > 0:
                        d = last_scheduled + timedelta(days=1)
                        while d <= today and d <= horizon_end:
                            out[d] += extend_machines
                            d += timedelta(days=1)
                continue
            except (TypeError, ValueError) as e:
                logger.warning(
                    "pool_allocation_schedule parse error for plan %s: %s",
                    getattr(plan, "plan_id", None),
                    e,
                )

        end_d = plan.estimated_completion_date
        if end_d is None:
            end_d = plan_date + timedelta(days=horizon_days)
        if end_d < today:
            end_d = today

        d = plan_date
        while d <= end_d and d <= horizon_end:
            out[d] += machines_fallback
            d += timedelta(days=1)

    return dict(out)


def daily_pool_machines_by_date(user, pool_machinery, horizon_days: int = 365) -> Dict[date, int]:
    """
    Single entry point for “all active plans on this pool → per-calendar-day machine totals”.
    Used by MultiMachineScheduler.get_pool_availability and get_asset_availability so they never drift.
    """
    plans = Production_Plan.objects.filter(
        user=user,
        allocated_machinery=pool_machinery,
        action__in=["Pending", "In Progress"],
    )
    return aggregate_pool_daily_machines_for_plans(plans, horizon_days=horizon_days)


def build_pool_allocation_schedule_for_override(
    plan_date: date,
    capacity: Decimal,
    n_machines: int,
    capacity_per_machine: Decimal,
) -> Tuple[int, Decimal, List[Dict[str, Any]], date]:
    """
    Returns (days_needed, estimated_duration_days_decimal, schedule_rows, completion_date inclusive).
    """
    if capacity_per_machine is None or capacity_per_machine <= 0:
        raise ValueError("Pool capacity_per_machine is missing or not positive.")
    if n_machines < 1:
        raise ValueError("Machine count must be at least 1.")

    per_day = Decimal(n_machines) * capacity_per_machine
    if per_day <= 0:
        raise ValueError("Effective daily throughput is zero.")

    cap = Decimal(capacity)
    days_needed = int((cap / per_day).to_integral_value(rounding=ROUND_UP))
    if days_needed < 1:
        days_needed = 1

    schedule: List[Dict[str, Any]] = []
    remaining = cap
    for day_index in range(1, days_needed + 1):
        if day_index < days_needed:
            day_qty = per_day
            machines_used = n_machines
        else:
            day_qty = remaining
            need = day_qty / capacity_per_machine
            machines_used = int(need.to_integral_value(rounding=ROUND_UP))
            machines_used = max(1, min(machines_used, n_machines))

        schedule.append(
            {
                "day": day_index,
                "machines_used": machines_used,
                "quantity": float(day_qty),
                "capacity_per_machine": float(capacity_per_machine),
            }
        )
        if day_index < days_needed:
            remaining -= day_qty

    duration_dec = Decimal(days_needed)
    completion = plan_date + timedelta(days=days_needed - 1)
    return days_needed, duration_dec, schedule, completion


def plan_eligible_for_pool_machine_override(plan: Production_Plan) -> bool:
    """
    Pool row + Pending; is_pool_allocation may be NULL on legacy rows — treat like pool if not False.
    """
    if plan.action != "Pending":
        return False
    pool = plan.allocated_machinery
    if pool is None or not getattr(pool, "is_pool", False):
        return False
    if plan.is_pool_allocation is False:
        return False
    return True


def evaluate_pool_machine_override(
    plan: Production_Plan,
    n_machines: int,
    acting_user,
) -> Dict[str, Any]:
    """
    Shared preview + save evaluation. Returns dict with:
    valid, blocked, warning, error, days_needed, new_completion_date, estimated_duration_days,
    pool_allocation_schedule, pool_availability_snapshot
    """
    pool = plan.allocated_machinery
    result: Dict[str, Any] = {
        "valid": False,
        "blocked": True,
        "warning": None,
        "error": None,
        "days_needed": None,
        "new_completion_date": None,
        "estimated_duration_days": None,
        "pool_allocation_schedule": None,
        "pool_availability_snapshot": None,
    }

    if not plan_eligible_for_pool_machine_override(plan):
        result["error"] = "Override applies only to pending jobs on a machine pool (pool allocation)."
        return result

    total_pool = int(pool.total_machines_in_pool or 0)
    if n_machines < 1 or n_machines > total_pool:
        result["error"] = f"Machines must be between 1 and {total_pool} for this pool."
        return result

    cpm = pool.capacity_per_machine
    if cpm is None or cpm <= 0:
        result["error"] = "Pool capacity_per_machine is missing or not positive; cannot compute days."
        return result

    if plan.capacity is None or Decimal(plan.capacity) <= 0:
        result["error"] = "Plan capacity must be positive."
        return result

    scheduler = MultiMachineScheduler(acting_user)
    # Measure availability from today — not plan.date (past starts skew the snapshot).
    today = timezone.now().date()
    snap = scheduler.get_pool_availability(pool, from_date=today)
    result["pool_availability_snapshot"] = snap
    if snap.get("error"):
        result["warning"] = str(snap.get("error"))

    try:
        days_needed, duration_dec, schedule, completion = build_pool_allocation_schedule_for_override(
            plan.date, Decimal(plan.capacity), n_machines, Decimal(cpm)
        )
    except ValueError as e:
        result["error"] = str(e)
        return result

    result["days_needed"] = days_needed
    result["new_completion_date"] = completion
    result["estimated_duration_days"] = duration_dec
    result["pool_allocation_schedule"] = schedule

    # Hypothetical daily load: all other active pool plans + this plan at N
    others = Production_Plan.objects.filter(
        user=acting_user,
        allocated_machinery=pool,
        action__in=["Pending", "In Progress"],
    ).exclude(plan_id=plan.plan_id)

    combined = aggregate_pool_daily_machines_for_plans(others, horizon_days=365)
    syn_plan = SimpleNamespace(
        date=plan.date,
        pool_allocation_schedule=schedule,
        machines_allocated_from_pool=n_machines,
        estimated_completion_date=completion,
    )
    syn_contrib = aggregate_pool_daily_machines_for_plans([syn_plan], horizon_days=365)
    for d, v in syn_contrib.items():
        combined[d] = combined.get(d, 0) + v

    # Only enforce capacity on today and future dates. Past calendar days are not re-bookable;
    # blocking on March when "today" is April caused false conflicts with the Assets page (which
    # reports free_now for today only).
    offending: List[str] = []
    first_over: Optional[Tuple[date, int]] = None
    for d, used in sorted(combined.items()):
        if d < today:
            continue
        if used > total_pool:
            if first_over is None:
                first_over = (d, int(used))
            offending.append(f"{d}: {used} machines needed (pool max {total_pool})")

    if offending:
        peak = first_over[1] if first_over else 0
        result["error"] = (
            f"This pool has {total_pool} machines in total. "
            "From today onward, machine usage from every Pending and In Progress job on this pool "
            f"is added per calendar day. With N={n_machines} for this job, at least one day on or "
            f"after {today} would need {peak} machines in total, which exceeds {total_pool}. "
            "(Past dates are not used for this check.) "
            "Try a smaller N, move other jobs, or wait until capacity frees up. "
            "Days over limit: "
            + "; ".join(offending[:5])
            + (" …" if len(offending) > 5 else "")
        )
        result["blocked"] = True
        result["valid"] = False
        return result

    result["blocked"] = False
    result["valid"] = True
    return result


def append_override_history(
    scheduling_metadata: Optional[dict],
    entry: dict,
) -> dict:
    meta = dict(scheduling_metadata or {})
    hist = list(meta.get("override_history") or [])
    hist.append(entry)
    if len(hist) > OVERRIDE_HISTORY_MAX:
        archive = list(meta.get("override_history_archive") or [])
        overflow = hist[: len(hist) - OVERRIDE_HISTORY_MAX]
        archive.extend(overflow)
        meta["override_history_archive"] = archive[-2000:]
        hist = hist[-OVERRIDE_HISTORY_MAX:]
    meta["override_history"] = hist
    return meta


def parse_expected_updated(body: dict) -> Optional[datetime]:
    raw = body.get("expected_updated")
    if raw is None:
        return None
    if isinstance(raw, datetime):
        return raw if timezone.is_aware(raw) else timezone.make_aware(raw)
    if isinstance(raw, str):
        dt = dateparse.parse_datetime(raw)
        if dt is None:
            return None
        return dt if timezone.is_aware(dt) else timezone.make_aware(dt)
    return None


def concurrency_ok(plan: Production_Plan, body: dict) -> Tuple[bool, Optional[str]]:
    """
    Uses Production_Plan.updated (auto_now) vs body expected_updated ISO datetime.
    """
    expected = parse_expected_updated(body)
    if expected is None:
        return False, "Request must include expected_updated (ISO timestamp of last known plan update)."
    current = plan.updated
    if current is None:
        return True, None
    if not timezone.is_aware(current):
        current = timezone.make_aware(current)
    if not timezone.is_aware(expected):
        expected = timezone.make_aware(expected)
    cu = timezone.localtime(current).replace(microsecond=0)
    eu = timezone.localtime(expected).replace(microsecond=0)
    if cu != eu:
        return False, "Plan was modified by another user. Refresh and try again."
    return True, None