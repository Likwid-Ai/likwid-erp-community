"""
Maintenance Automation Service - Production Level
Handles automatic generation of maintenance records from rules
with proper date handling, bulk operations, and cron support

Author: Likwid AI Team
Version: 2.4 - Fixed same-day output counting issue
"""

from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from datetime import timedelta, datetime, date, time
from decimal import Decimal
from dateutil.relativedelta import relativedelta  # pip install python-dateutil
from .models import (
    MaintenanceRule,
    MaintenanceRecord,
    Machinery,
    Production_Plan,
    Assign_Resources,
    prod_output,
)
import logging

logger = logging.getLogger(__name__)


def get_local_today():
    """
    Get today's date in LOCAL timezone (respects TIME_ZONE setting in settings.py)
    """
    return timezone.localdate()


class MaintenanceAutomationService:
    """
    Service for automating maintenance scheduling based on rules
    Optimized for production with efficient queries and bulk operations
    """
    
    def __init__(self, user=None):
        self.user = user
    
    # ==================== CORE GENERATION METHODS ====================
    
    @transaction.atomic
    def generate_maintenance_from_rule(self, rule, base_date=None):
        """Generate a maintenance record from a time-based rule"""
        try:
            if not rule.is_active or not rule.is_recurring:
                return None
            
            if base_date is None:
                base_date = self._get_base_date_for_rule(rule)
            elif isinstance(base_date, datetime):
                base_date = base_date.date()
            
            due_date = self._calculate_next_date(
                base_date,
                rule.recurrence_type,
                float(rule.recurrence_interval)
            )
            
            if isinstance(due_date, datetime):
                due_date = due_date.date()
            
            scheduled_date = due_date
            if rule.auto_schedule_days_ahead > 0:
                auto_schedule_value = float(rule.auto_schedule_days_ahead)
                if rule.recurrence_type == 'hours':
                    OPERATING_HOURS_PER_DAY = 8
                    days_ahead = auto_schedule_value / OPERATING_HOURS_PER_DAY
                    scheduled_date = due_date - timedelta(days=max(1, int(days_ahead)))
                else:
                    scheduled_date = due_date - timedelta(days=int(auto_schedule_value))
            
            today = get_local_today()
            if scheduled_date > today:
                logger.debug(
                    f"Rule {rule.id}: Scheduled date {scheduled_date} is in the future. "
                    f"Today is {today}. Will be generated when we reach that date."
                )
                return None
            
            tolerance_days = 7
            existing = MaintenanceRecord.objects.filter(
                rule=rule,
                scheduled_date__range=(
                    due_date - timedelta(days=tolerance_days),
                    due_date + timedelta(days=tolerance_days)
                ),
                status__in=['Scheduled', 'In Progress', 'Overdue']
            ).exists()
            
            if existing:
                logger.info(f"Maintenance already scheduled for rule {rule.id} around {due_date}")
                return None
            
            maintenance = MaintenanceRecord.objects.create(
                user=rule.user,
                machinery=rule.machinery,
                rule=rule,
                title=rule.rule_name,
                description=rule.description or f"Auto-generated from rule: {rule.rule_name}",
                maintenance_type=rule.maintenance_type,
                scheduled_date=due_date,
                estimated_duration_hours=rule.estimated_duration_hours,
                estimated_cost=rule.estimated_cost,
                is_auto_generated=True,
                status='Scheduled'
            )
            
            rule.last_generated = timezone.now()
            rule.save(update_fields=['last_generated'])
            
            logger.info(
                f"Generated maintenance record {maintenance.id} from rule {rule.id} "
                f"for {rule.machinery.asset_name} due on {due_date}"
            )
            
            return maintenance
            
        except Exception as e:
            logger.error(f"Error generating maintenance from rule {rule.id}: {str(e)}", exc_info=True)
            return None
    
    def _get_base_date_for_rule(self, rule):
        """
        Get the base date to calculate next maintenance from.
        MANUFACTURING STANDARD: Uses COMPLETED DATE.
        """
        last_maintenance = MaintenanceRecord.objects.filter(
            rule=rule,
            status='Completed'
        ).order_by('-completed_date').first()
        
        if last_maintenance:
            # Prefer completed_at timestamp if available
            if getattr(last_maintenance, 'completed_at', None):
                return last_maintenance.completed_at.date()
            if last_maintenance.completed_date:
                return last_maintenance.completed_date
        
        if rule.created:
            return rule.created.date()
        
        return get_local_today()
    
    def _calculate_next_date(self, base_date, recurrence_type, interval):
        """Calculate next maintenance date based on recurrence pattern"""
        if isinstance(base_date, datetime):
            base_date = base_date.date()
        
        interval_float = float(interval)
        
        if recurrence_type == 'days':
            return base_date + timedelta(days=int(interval_float))
        
        elif recurrence_type == 'weeks':
            return base_date + timedelta(weeks=int(interval_float))
        
        elif recurrence_type == 'months':
            months = int(interval_float)
            fractional_days = int((interval_float - months) * 30)
            return base_date + relativedelta(months=months, days=fractional_days)
        
        elif recurrence_type == 'hours':
            OPERATING_HOURS_PER_DAY = 8
            days_equivalent = interval_float / OPERATING_HOURS_PER_DAY
            return base_date + timedelta(days=max(1, int(days_equivalent)))
        
        else:
            return base_date + timedelta(days=int(interval_float))
    
    # ==================== USAGE / OUTPUT-BASED METHODS ====================

    def _get_last_completed_maintenance_date(self, rule):
        """
        Determine the point from which usage should be accumulated.
        
        Returns datetime if completed_at is available, otherwise returns date.
        For new rules with no completed maintenance, returns rule creation datetime.
        """
        last_completed = MaintenanceRecord.objects.filter(
            rule=rule,
            status='Completed',
        ).order_by('-completed_at', '-completed_date').first()

        if last_completed:
            # Prefer high-resolution timestamp when present
            if getattr(last_completed, "completed_at", None):
                return last_completed.completed_at
            if last_completed.completed_date:
                # Return as datetime at END of day so same-day outputs after completion count
                # But we need to be careful - if completed today, only count outputs AFTER completion
                # Since we don't have exact time, assume completion was at START of day
                # So same-day outputs WILL be counted
                return last_completed.completed_date

        # For new rules, use creation datetime so outputs after rule creation are counted
        if rule.created:
            return rule.created  # Return datetime, not date

        return get_local_today() - timedelta(days=365)

    def _convert_output_to_usage_unit(self, quantity, from_unit, usage_unit):
        """Convert prod_output quantity to the rule's usage_unit."""
        if quantity is None:
            return Decimal('0')

        q = Decimal(str(quantity))
        from_unit = (from_unit or '').strip()
        usage_unit = (usage_unit or '').strip()

        if not from_unit or not usage_unit:
            return Decimal('0')

        fu = from_unit.lower()
        uu = usage_unit.lower()

        # kg-based usage
        if uu == 'kg':
            if fu == 'kg':
                return q
            if fu == 'grams':
                return q / Decimal('1000')
            if fu in ('tonne', 'metric tonne'):
                return q * Decimal('1000')
            if fu == 'quintal':
                return q * Decimal('100')
            return q

        # units / pieces
        if uu == 'units':
            if fu in ('no', 'units', 'pieces', 'pcs'):
                return q
            return q

        # liters
        if uu == 'liters':
            if fu in ('ltr', 'liters', 'litres', 'l'):
                return q
            return Decimal('0')

        # meters
        if uu == 'meters':
            if fu in ('mtr', 'meters', 'm'):
                return q
            return Decimal('0')

        # tons (metric)
        if uu == 'tons':
            if fu in ('tonne', 'metric tonne', 'tons'):
                return q
            if fu == 'kg':
                return q / Decimal('1000')
            if fu == 'grams':
                return q / Decimal('1000000')
            if fu == 'quintal':
                return q / Decimal('10')
            return Decimal('0')

        return q

    def _get_machine_output_since(self, rule, from_point):
        """
        Calculate total output for rule.machinery since the given baseline point.
        
        FIXED: Handles same-day output counting properly:
        - If from_point is datetime: use entry_datetime__gt (precise)
        - If from_point is date: use entry_date__gte to include same-day outputs
        """
        mach = rule.machinery

        prod_plans = Production_Plan.objects.filter(
            (Q(allocated_machinery=mach) | Q(assign_resources__mach=mach)),
            user=rule.user,
        ).distinct()

        if not prod_plans.exists():
            logger.debug(f"No production plans found for machinery {mach.asset_name}")
            return Decimal('0')

        baseline = from_point
        
        if isinstance(baseline, datetime):
            # High-resolution: use datetime comparison
            # entry_datetime > baseline (precise to the second)
            outputs = prod_output.objects.filter(
                user=rule.user,
                prod_plan__in=prod_plans,
                entry_datetime__gt=baseline,
            ).only('output_qty', 'unit')
            logger.debug(f"Using datetime filter: entry_datetime > {baseline}")
        else:
            # Date-only: Use entry_date__gte (>=) to include same-day outputs
            # This is correct because:
            # 1. For completed maintenance: outputs on same day should count for NEXT cycle
            # 2. For new rules: outputs on creation day should count
            outputs = prod_output.objects.filter(
                user=rule.user,
                prod_plan__in=prod_plans,
                entry_date__gte=baseline,  # FIXED: >= instead of >
            ).only('output_qty', 'unit')
            logger.debug(f"Using date filter: entry_date >= {baseline}")

        total = Decimal('0')
        for o in outputs:
            converted = self._convert_output_to_usage_unit(
                o.output_qty,
                o.unit,
                rule.usage_unit,
            )
            total += converted
            logger.debug(f"Output {o.id}: {o.output_qty} {o.unit} -> {converted} {rule.usage_unit}")

        logger.debug(f"Total output for {mach.asset_name}: {total} {rule.usage_unit}")
        return total

    @transaction.atomic
    def _generate_output_based_maintenance(self, rule):
        """Generate maintenance when production output reaches threshold."""
        if not rule.is_active or not rule.is_recurring:
            return None

        existing_pending = MaintenanceRecord.objects.filter(
            rule=rule,
            status__in=['Scheduled', 'In Progress', 'Overdue']
        ).exists()

        if existing_pending:
            logger.info(f"Rule {rule.id}: Maintenance already scheduled/pending.")
            return None

        from_point = self._get_last_completed_maintenance_date(rule)
        total_output = self._get_machine_output_since(rule, from_point)
        
        raw_threshold = (
            rule.usage_threshold
            if getattr(rule, "usage_threshold", None) not in (None, "")
            else rule.recurrence_interval
        )

        try:
            threshold = Decimal(str(raw_threshold))
        except Exception:
            threshold = Decimal('0')

        if threshold <= 0:
            logger.warning(f"Rule {rule.id} has non-positive threshold: {threshold}")
            return None

        if total_output < threshold:
            logger.debug(
                f"Rule {rule.id}: output {total_output} < threshold {threshold}. Skipping."
            )
            return None

        today = get_local_today()

        maintenance = MaintenanceRecord.objects.create(
            user=rule.user,
            machinery=rule.machinery,
            rule=rule,
            title=rule.rule_name,
            description=rule.description or f"Usage-based maintenance after {threshold} {rule.usage_unit}",
            maintenance_type=rule.maintenance_type,
            scheduled_date=today,
            estimated_duration_hours=rule.estimated_duration_hours,
            estimated_cost=rule.estimated_cost,
            is_auto_generated=True,
            status='Scheduled',
        )

        rule.last_generated = timezone.now()
        rule.save(update_fields=['last_generated'])

        logger.info(
            f"Generated usage-based maintenance {maintenance.id} for {rule.machinery.asset_name} "
            f"after {total_output} {rule.usage_unit}"
        )

        return maintenance
    
    # ==================== BULK GENERATION METHODS ====================
    
    def generate_all_pending_maintenance(self, user=None):
        """Generate all pending maintenance from active rules"""
        results = {
            'generated': [],
            'skipped': [],
            'errors': [],
            'details': []
        }
        
        try:
            rules_query = MaintenanceRule.objects.filter(
                is_active=True,
                is_recurring=True
            ).select_related('machinery', 'user')
            
            if user:
                rules_query = rules_query.filter(user=user)
            
            for rule in rules_query:
                try:
                    if rule.recurrence_type == 'output':
                        maintenance = self._generate_output_based_maintenance(rule)
                    else:
                        maintenance = self.generate_maintenance_from_rule(rule)
                    
                    if maintenance:
                        results['generated'].append(maintenance.id)
                        results['details'].append({
                            'rule_id': rule.id,
                            'rule_name': rule.rule_name,
                            'machinery': rule.machinery.asset_name,
                            'maintenance_id': maintenance.id,
                            'scheduled_date': maintenance.scheduled_date.isoformat(),
                            'trigger_type': 'output' if rule.recurrence_type == 'output' else 'time'
                        })
                    else:
                        results['skipped'].append(rule.id)
                        
                except Exception as e:
                    logger.error(f"Error processing rule {rule.id}: {str(e)}", exc_info=True)
                    results['errors'].append({'rule_id': rule.id, 'error': str(e)})
            
            logger.info(
                f"Maintenance generation: Generated {len(results['generated'])}, "
                f"Skipped {len(results['skipped'])}, Errors {len(results['errors'])}"
            )
            
            return results
            
        except Exception as e:
            logger.error(f"Error in generate_all_pending_maintenance: {str(e)}", exc_info=True)
            return {'generated': [], 'skipped': [], 'errors': [str(e)], 'details': []}
    
    def update_overdue_maintenance(self, user=None):
        """Update status of overdue maintenance records"""
        try:
            today = get_local_today()
            
            query = MaintenanceRecord.objects.filter(
                status__in=['Scheduled', 'In Progress'],
                scheduled_date__lt=today
            )
            
            if user:
                query = query.filter(user=user)
            
            overdue_records = list(query.values('id', 'title', 'machinery__asset_name', 'scheduled_date'))
            updated_count = query.update(status='Overdue')
            
            if updated_count > 0:
                logger.info(f"Updated {updated_count} maintenance records to Overdue")
            
            return {'updated_count': updated_count, 'records': overdue_records}
            
        except Exception as e:
            logger.error(f"Error updating overdue maintenance: {str(e)}", exc_info=True)
            return {'updated_count': 0, 'records': [], 'error': str(e)}
    
    # ==================== CRON JOB METHOD ====================
    
    def process_all_maintenance(self, user=None):
        """Main method for cron job"""
        logger.info("Starting maintenance processing job...")
        logger.info(f"Local date: {get_local_today()}, UTC date: {timezone.now().date()}")
        
        results = {
            'timestamp': timezone.now().isoformat(),
            'local_date': get_local_today().isoformat(),
            'overdue_update': {},
            'generation': {},
            'success': True
        }
        
        try:
            results['overdue_update'] = self.update_overdue_maintenance(user)
            results['generation'] = self.generate_all_pending_maintenance(user)
            
            logger.info(
                f"Processing complete: Overdue updated: {results['overdue_update'].get('updated_count', 0)}, "
                f"Generated: {len(results['generation'].get('generated', []))}"
            )
            
        except Exception as e:
            logger.error(f"Error in process_all_maintenance: {str(e)}", exc_info=True)
            results['success'] = False
            results['error'] = str(e)
        
        return results
    
    # ==================== QUERY METHODS ====================
    
    def get_upcoming_maintenance(self, user=None, days_ahead=30):
        """Get maintenance due in the next X days"""
        today = get_local_today()
        cutoff = today + timedelta(days=days_ahead)
        
        query = MaintenanceRecord.objects.filter(
            status__in=['Scheduled', 'Overdue', 'In Progress'],
            scheduled_date__lte=cutoff
        ).select_related('machinery', 'rule')
        
        if user:
            query = query.filter(user=user)
        
        return query.order_by('scheduled_date')
    
    def get_overdue_maintenance(self, user=None):
        """Get all overdue maintenance records"""
        query = MaintenanceRecord.objects.filter(
            status='Overdue'
        ).select_related('machinery', 'rule')
        
        if user:
            query = query.filter(user=user)
        
        return query.order_by('scheduled_date')
    
    def get_maintenance_summary(self, user=None):
        """Get summary statistics for dashboard"""
        from django.db.models import Count
        
        today = get_local_today()
        next_week = today + timedelta(days=7)
        next_month = today + timedelta(days=30)
        
        base_query = MaintenanceRecord.objects.all()
        if user:
            base_query = base_query.filter(user=user)
        
        summary = base_query.aggregate(
            total_scheduled=Count('id', filter=Q(status='Scheduled')),
            total_overdue=Count('id', filter=Q(status='Overdue')),
            total_in_progress=Count('id', filter=Q(status='In Progress')),
            due_this_week=Count('id', filter=Q(
                status__in=['Scheduled', 'Overdue'],
                scheduled_date__lte=next_week
            )),
            due_this_month=Count('id', filter=Q(
                status__in=['Scheduled', 'Overdue'],
                scheduled_date__lte=next_month
            )),
        )
        
        rules_query = MaintenanceRule.objects.filter(is_active=True, is_recurring=True)
        if user:
            rules_query = rules_query.filter(user=user)
        summary['active_rules'] = rules_query.count()
        summary['output_based_rules'] = rules_query.filter(recurrence_type='output').count()
        summary['time_based_rules'] = rules_query.exclude(recurrence_type='output').count()
        
        return summary
    
    def get_machinery_maintenance_status(self, machinery):
        """Get maintenance status for a specific machinery"""
        records = MaintenanceRecord.objects.filter(
            machinery=machinery
        ).order_by('-scheduled_date')
        
        rules = MaintenanceRule.objects.filter(
            machinery=machinery,
            is_active=True
        )
        
        last_completed = records.filter(status='Completed').first()
        next_scheduled = records.filter(
            status__in=['Scheduled', 'Overdue']
        ).order_by('scheduled_date').first()
        
        return {
            'total_records': records.count(),
            'active_rules': rules.count(),
            'last_completed': last_completed,
            'next_scheduled': next_scheduled,
            'overdue_count': records.filter(status='Overdue').count(),
            'pending_count': records.filter(status__in=['Scheduled', 'In Progress']).count(),
        }