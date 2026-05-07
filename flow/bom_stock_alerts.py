"""
BOM raw material shortfall alerts after order creation.

Uses the same Master_requirements and availability_of_stock() logic as the rest of
the ERP so toasts match planning and inventory. Only flags lines that are true
consumption BOM rows (inv_item set, not a semi-finished product master link).

Also checks Bill_of_materials on production plans linked to the order (via
Dist_plan) for semi-finished and other non-FG plans. Finished-good plan BOM lines
are skipped here because they duplicate Master_requirements for order.inv_item.
"""
import logging
from collections import defaultdict
from decimal import Decimal

from django.contrib import messages

logger = logging.getLogger(__name__)


def get_raw_bom_shortfalls_for_order(order):
    """
    Returns a list of dicts: name, required, available, short, unit
    for raw-style BOM lines where on-hand stock is below requirement.
    """
    if not getattr(order, 'inv_item_id', None):
        return []

    from flow.models import Master_requirements
    from flow.functions import availability_of_stock

    qs = Master_requirements.objects.filter(
        inv_item=order.inv_item,
        is_active=True,
        inv_item__isnull=False,
        semi_finished_prod_master__isnull=True,
    ).select_related('inv_item')

    shortfalls = []
    for mr in qs:
        it = mr.inv_item
        if it.item_type == 'Semi-Finished Goods':
            continue
        try:
            req = mr.calculate_required_quantity(order.order_quantity)
        except Exception as exc:
            logger.warning('BOM qty calculation failed for master requirement %s: %s', mr.pk, exc)
            continue
        if req is None:
            continue
        req = Decimal(str(req))
        if req <= 0:
            continue
        try:
            av = Decimal(str(availability_of_stock(it)))
        except Exception as exc:
            logger.warning('availability_of_stock failed for inv_item %s: %s', it.pk, exc)
            continue
        if av < req:
            short = req - av
            unit = (mr.unit or it.unit or '').strip()
            shortfalls.append({
                'inv_item_id': it.id,
                'name': it.item_name,
                'required': req,
                'available': av,
                'short': short,
                'unit': unit,
            })
    return shortfalls


def get_semi_and_nested_plan_bom_shortfalls_for_order(order):
    """
    Raw-material shortfalls from Bill_of_materials on Dist_plan-linked plans whose
    prod_master is not the order's finished-good master (e.g. semi-finished jobs).

    Scheduling creates these BOM rows after Master_requirements are expanded per
    plan quantity; materials only defined on semi PM (e.g. tape on UL) never appear
    in get_raw_bom_shortfalls_for_order().
    """
    if not getattr(order, 'pk', None):
        return []

    fg_id = getattr(order, 'inv_item_id', None)
    if not fg_id:
        return []

    from spout.models import Bill_of_materials, Dist_plan

    # Plans for this order that are not the FG production plan (semi / nested)
    plan_ids = (
        Dist_plan.objects.filter(order=order, prod_plan__isnull=False)
        .exclude(prod_plan__inv_item_id=fg_id)
        .values_list('prod_plan_id', flat=True)
        .distinct()
    )
    plan_ids = list(plan_ids)
    if not plan_ids:
        return []

    from flow.functions import availability_of_stock

    qs = Bill_of_materials.objects.filter(
        prod_plan_id__in=plan_ids,
        inv_item__isnull=False,
    ).select_related('inv_item')

    req_by_item = defaultdict(lambda: Decimal('0'))
    item_by_id = {}

    for bom in qs:
        it = bom.inv_item
        if it.item_type == 'Semi-Finished Goods':
            continue
        q = Decimal(str(bom.req_quantity or 0))
        if q <= 0:
            continue
        req_by_item[it.id] += q
        item_by_id[it.id] = it

    shortfalls = []
    for iid, req in req_by_item.items():
        it = item_by_id[iid]
        try:
            av = Decimal(str(availability_of_stock(it)))
        except Exception as exc:
            logger.warning('availability_of_stock failed for inv_item %s: %s', iid, exc)
            continue
        if av < req:
            short = req - av
            unit = (it.unit or '').strip()
            shortfalls.append({
                'inv_item_id': iid,
                'name': it.item_name,
                'required': req,
                'available': av,
                'short': short,
                'unit': unit,
            })
    return shortfalls


def _format_qty(q):
    q = Decimal(str(q))
    s = f'{q:.4f}'.rstrip('0').rstrip('.')
    return s if s else '0'


def add_raw_bom_shortfall_messages(request, order):
    """Emit one messages.warning per shortfall; wording uses ASCII hyphens only."""
    seen_ids = set()
    for row in get_raw_bom_shortfalls_for_order(order):
        seen_ids.add(row['inv_item_id'])
        req = _format_qty(row['required'])
        av = _format_qty(row['available'])
        sh = _format_qty(row['short'])
        u = row['unit'] or ''
        msg = (
            f'BOM raw material: {row["name"]} is short for this order. '
            f'Need {req} {u}, on hand {av} {u}, short by {sh} {u}.'
        )
        messages.warning(request, msg)

    for row in get_semi_and_nested_plan_bom_shortfalls_for_order(order):
        if row['inv_item_id'] in seen_ids:
            continue
        req = _format_qty(row['required'])
        av = _format_qty(row['available'])
        sh = _format_qty(row['short'])
        u = row['unit'] or ''
        msg = (
            f'BOM raw material: {row["name"]} is short for this order. '
            f'Need {req} {u}, on hand {av} {u}, short by {sh} {u}.'
        )
        messages.warning(request, msg)