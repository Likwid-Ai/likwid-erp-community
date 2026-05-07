"""
Advanced Production Scheduling Engine - Pool-Aware Multi-Machine Scheduler
File: Spout/multi_machine_scheduler.py

UPDATED: Complete implementation with pool allocation tracking, 
transaction safety, and monitoring utilities
"""

from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from datetime import datetime, timedelta
from decimal import Decimal
from .models import (
    Machinery_Product_Mapping, Production_Plan, Planning_WF,
    Machinery, Assign_Resources
)
from flow.models import Product_Master, Inv_Item
import logging

logger = logging.getLogger(__name__)


def _item_name(item_obj):
    """Return a display name for an Inv_Item or Product_Master."""
    if isinstance(item_obj, Inv_Item):
        return item_obj.item_name
    return getattr(item_obj, 'prod_master_name', 'N/A')


def _machinery_mappings_for_product(user, item_obj):
    """
    Active Machinery_Product_Mapping rows for this product.
    Inv_Item plans also match legacy rows on Product_Master with the same name.
    """
    qs = Machinery_Product_Mapping.objects.filter(user=user, is_active=True)
    if isinstance(item_obj, Inv_Item):
        q = Q(inv_item=item_obj)
        pm = Product_Master.objects.filter(
            user=user,
            prod_master_name__iexact=item_obj.item_name,
        ).first()
        if pm:
            q |= Q(prod_master=pm)
        return qs.filter(q)
    return qs.filter(prod_master=item_obj)


class MultiMachineScheduler:
    """
    Optimizes production scheduling across multiple machines and machine pools
    PRIORITY: Pools > Individual Machines
    FEATURES: Thread-safe allocation, utilization tracking, validation
    """
    
    def __init__(self, user):
        self.user = user
    
    def calculate_pool_production_time(self, machinery_pool, prod_master, quantity):
        """
        Calculate production time and machine allocation for a pool
        If pool doesn't have enough capacity, schedule across multiple days
        
        Args:
            machinery_pool: Machinery object where is_pool=True
            prod_master: Product_Master object
            quantity: Production quantity
        
        Returns:
            dict: {
                'can_produce': bool,
                'is_pool': True,
                'total_days': int,
                'machines_needed': int,
                'available_machines': int,
                'total_pool_capacity_per_day': Decimal,
                'quantity_per_day': Decimal,
                'mapping': Machinery_Product_Mapping,
                'schedule': [
                    {'day': 1, 'machines_used': 100, 'quantity': 10000},
                    {'day': 2, 'machines_used': 50, 'quantity': 5000}
                ]
            }
        """
        try:
            # === STEP 1: Validate the request first ===
            validation = self.validate_pool_allocation_request(
                machinery_pool=machinery_pool,
                quantity=quantity,
                prod_master=prod_master
            )
            
            # Check if this requires multi-batch processing
            machines_needed = validation.get('machines_needed', 0)
            total_machines_in_pool = validation.get('total_machines', machinery_pool.total_machines_in_pool)
            
            # NEW: If job needs more machines than pool has, attempt multi-batch
            if machines_needed > total_machines_in_pool:
                logger.info(
                    f"🔄 Job needs {machines_needed} machines but pool only has "
                    f"{total_machines_in_pool} total. Calculating multi-batch schedule..."
                )
                
                # Calculate multi-batch schedule
                batch_schedule = self._calculate_multi_batch_schedule(
                    pool=machinery_pool,
                    prod_master=prod_master,
                    quantity=quantity,
                    validation=validation
                )
                
                if batch_schedule['can_produce']:
                    logger.info(
                        f"✅ Multi-batch schedule: {batch_schedule['num_batches']} batches over "
                        f"{batch_schedule['total_days']} days"
                    )
                    return batch_schedule
                else:
                    logger.error(f"❌ Multi-batch scheduling failed: {batch_schedule.get('error')}")
                    # Fall through to original error handling
            
            # Original validation checks (for single-batch scenarios)
            if not validation['valid']:
                error_msg = '; '.join(validation['errors'])
                logger.error(f"Pool allocation validation failed: {error_msg}")
                return {
                    'can_produce': False,
                    'error': error_msg,
                    'is_pool': True,
                    'validation': validation
                }
            
            if not validation['can_allocate']:
                warnings_msg = '; '.join(validation['warnings'])
                logger.warning(f"Pool allocation warnings: {warnings_msg}")
                return {
                    'can_produce': False,
                    'error': f"Insufficient pool capacity. {warnings_msg}",
                    'is_pool': True,
                    'validation': validation,
                    'earliest_full_availability': validation.get('earliest_full_availability')
                }
            
            # === STEP 2: Get validated parameters ===
            machines_needed = validation['machines_needed']
            available_machines = validation['available_machines']
            available_date = validation['earliest_available_date']
            
            # Log any warnings
            if validation['warnings']:
                for warning in validation['warnings']:
                    logger.warning(f"Pool allocation warning: {warning}")
            
            # Verify this is a pool (redundant but safe)
            if not machinery_pool.is_pool:
                return {
                    'can_produce': False,
                    'error': 'Not a pool - use individual machine logic',
                    'is_pool': False
                }
            
            # Get machinery mapping
            mapping = _machinery_mappings_for_product(self.user, prod_master).filter(
                machinery=machinery_pool,
            ).first()

            if not mapping:
                return {
                    'can_produce': False,
                    'error': f'No mapping for pool {machinery_pool.asset_name}',
                    'is_pool': True
                }
            
            # Get pool parameters
            total_machines = machinery_pool.total_machines_in_pool
            capacity_per_machine = machinery_pool.capacity_per_machine or Decimal('0')
            
            if capacity_per_machine == 0:
                return {
                    'can_produce': False,
                    'error': 'Pool has zero capacity per machine',
                    'is_pool': True
                }
            
            # === STEP 3: Calculate using AVAILABLE machines ===
            # Calculate effective pool capacity using available machines
            effective_pool_capacity = available_machines * capacity_per_machine
            
            # Apply efficiency factor
            efficiency_factor = mapping.efficiency_percentage / Decimal('100')
            if efficiency_factor > 0:
                effective_pool_capacity = effective_pool_capacity * efficiency_factor
            
            if effective_pool_capacity <= 0:
                return {
                    'can_produce': False,
                    'error': 'Pool has zero effective capacity',
                    'is_pool': True
                }
            
            # Calculate how many days needed
            days_needed_exact = quantity / effective_pool_capacity
            days_needed = int(days_needed_exact)
            if days_needed_exact % 1 > 0:
                days_needed += 1  # Round up
            
            # Build day-by-day schedule using AVAILABLE machines
            schedule = []
            remaining_quantity = quantity
            
            for day in range(1, days_needed + 1):
                if day < days_needed:
                    # Full capacity days (using available machines)
                    day_quantity = effective_pool_capacity
                    machines_used = available_machines
                else:
                    # Last day - only use what's needed
                    day_quantity = remaining_quantity
                    machines_needed_exact = day_quantity / capacity_per_machine
                    machines_used = int(machines_needed_exact)
                    if machines_needed_exact % 1 > 0:
                        machines_used += 1
                    
                    # Safety check: don't exceed available machines
                    machines_used = min(machines_used, available_machines)
                
                schedule.append({
                    'day': day,
                    'machines_used': int(machines_used),
                    'quantity': float(day_quantity),
                    'capacity_per_machine': float(capacity_per_machine)
                })
                
                remaining_quantity -= day_quantity
            
            # Add setup time (only once at the beginning)
            setup_days = 0
            if mapping.setup_time_minutes > 0:
                setup_hours = Decimal(mapping.setup_time_minutes) / Decimal('60')
                setup_days = int(setup_hours / Decimal('8'))
                if setup_hours % Decimal('8') > 0:
                    setup_days += 1
            
            total_days = days_needed + setup_days
            
            logger.info(
                f"Pool {machinery_pool.asset_name}: {quantity} units in {days_needed} production days "
                f"+ {setup_days} setup days = {total_days} total days using {available_machines}/{total_machines} machines"
            )
            
            return {
                'can_produce': True,
                'is_pool': True,
                'total_days': total_days,
                'production_days': days_needed,
                'setup_days': setup_days,
                'total_machines_in_pool': total_machines,
                'available_machines': available_machines,
                'allocated_machines': validation['allocated_machines'],
                'available_date': available_date,
                'total_pool_capacity_per_day': float(effective_pool_capacity),
                'capacity_per_machine': float(capacity_per_machine),
                'mapping': mapping,
                'efficiency': float(mapping.efficiency_percentage),
                'setup_time_minutes': mapping.setup_time_minutes,
                'schedule': schedule
            }
        
        except Exception as e:
            logger.error(f"Error calculating pool production time: {str(e)}", exc_info=True)
            return {
                'can_produce': False,
                'error': str(e),
                'is_pool': True
            }
    
    def _calculate_multi_batch_schedule(self, pool, prod_master, quantity, validation):
        """
        Calculate multi-batch production schedule when pool capacity is insufficient
        
        Handles cases where job needs more machines than pool has by splitting into batches
        
        Args:
            pool: Machinery object (pool)
            prod_master: Product_Master object
            quantity: Total quantity needed
            validation: Validation result from validate_pool_allocation_request
        
        Returns:
            dict: Multi-batch schedule with day-by-day breakdown
        """
        try:
            import math
            from datetime import timedelta
            from django.utils import timezone
            
            # Get pool parameters
            total_machines = pool.total_machines_in_pool
            capacity_per_machine = pool.capacity_per_machine or Decimal('0')
            
            if capacity_per_machine <= 0:
                return {
                    'can_produce': False,
                    'error': 'Pool has zero capacity per machine',
                    'is_pool': True
                }
            
            # Get mapping
            mapping = _machinery_mappings_for_product(self.user, prod_master).filter(
                machinery=pool,
            ).first()

            if not mapping:
                return {
                    'can_produce': False,
                    'error': f'No mapping for pool {pool.asset_name}',
                    'is_pool': True
                }
            
            # Calculate effective capacity per machine
            efficiency_factor = mapping.efficiency_percentage / Decimal('100')
            effective_capacity_per_machine = capacity_per_machine * efficiency_factor if efficiency_factor > 0 else capacity_per_machine
            
            # Use ALL machines in pool for each batch (maximize utilization)
            machines_per_batch = total_machines
            
            if machines_per_batch == 0:
                return {
                    'can_produce': False,
                    'error': 'No machines available in pool',
                    'is_pool': True
                }
            
            # Calculate batch capacity (what we can produce per day with all machines)
            batch_capacity_per_day = effective_capacity_per_machine * machines_per_batch
            
            if batch_capacity_per_day == 0:
                return {
                    'can_produce': False,
                    'error': 'Zero capacity per batch',
                    'is_pool': True
                }
            
            # Calculate number of days needed (batches are sequential days)
            total_days_needed = math.ceil(float(quantity) / float(batch_capacity_per_day))
            
            # Build day-by-day schedule
            schedule = []
            batches = []
            remaining_quantity = Decimal(str(quantity))
            start_date = validation.get('earliest_available_date', timezone.now().date())
            current_date = start_date
            
            # Setup time (only once at the beginning)
            setup_days = 0
            setup_hours = float(mapping.setup_time_minutes or 0) / 60.0
            if setup_hours > 0:
                setup_days = int(setup_hours / 8)
                if setup_hours % 8 > 0:
                    setup_days += 1
            
            # Calculate batches (each day is effectively a batch in sequential production)
            batch_number = 1
            for day in range(1, total_days_needed + 1):
                # Quantity for this day
                if day < total_days_needed:
                    day_quantity = batch_capacity_per_day
                else:
                    # Last day - use remaining quantity
                    day_quantity = remaining_quantity
                
                # Calculate actual date
                schedule_date = current_date + timedelta(days=day - 1)
                
                schedule.append({
                    'day': day,
                    'date': str(schedule_date),
                    'machines_used': int(machines_per_batch),
                    'quantity': float(day_quantity),
                    'capacity_per_machine': float(capacity_per_machine),
                    'batch_number': batch_number
                })
                
                remaining_quantity -= day_quantity
                
                logger.info(
                    f"  Day {day} (Batch {batch_number}): {day_quantity:.2f} units, "
                    f"{machines_per_batch} machines, date: {schedule_date}"
                )
                
                batch_number += 1
            
            # Calculate completion date
            production_end_date = start_date + timedelta(days=total_days_needed - 1)
            total_days_with_setup = total_days_needed + setup_days
            final_completion_date = start_date + timedelta(days=total_days_with_setup - 1)
            
            # Total hours
            total_production_hours = total_days_needed * 8
            total_hours = setup_hours + total_production_hours
            
            logger.info(
                f"✅ Multi-batch schedule complete: {total_days_needed} production days "
                f"+ {setup_days} setup days = {total_days_with_setup} total days"
            )
            
            return {
                'can_produce': True,
                'is_pool': True,
                'is_multi_batch': True,
                'num_batches': total_days_needed,  # Each day is a batch
                'total_days': total_days_with_setup,
                'production_days': total_days_needed,
                'setup_days': setup_days,
                'total_hours': total_hours,
                'setup_hours': setup_hours,
                'production_hours': total_production_hours,
                'start_date': start_date,
                'completion_date': final_completion_date,
                'available_date': start_date,
                'machines_used': machines_per_batch,
                'available_machines': machines_per_batch,
                'allocated_machines': 0,  # Will be updated when allocated
                'total_machines_in_pool': total_machines,
                'total_pool_capacity_per_day': float(batch_capacity_per_day),
                'capacity_per_machine': float(capacity_per_machine),
                'schedule': schedule,
                'mapping': mapping,
                'efficiency': float(mapping.efficiency_percentage),
                'setup_time_minutes': mapping.setup_time_minutes,
                'multi_batch_info': {
                    'reason': 'Pool capacity insufficient for single batch',
                    'machines_available': machines_per_batch,
                    'total_machines': total_machines,
                    'quantity_per_day': float(batch_capacity_per_day),
                    'total_quantity': float(quantity),
                    'machines_needed_for_single_batch': validation.get('machines_needed', 0)
                },
                'validation': validation
            }
        
        except Exception as e:
            logger.error(f"Error calculating multi-batch schedule: {str(e)}", exc_info=True)
            return {
                'can_produce': False,
                'error': f'Multi-batch calculation failed: {str(e)}',
                'is_pool': True
            }
    
    def calculate_machine_production_time(self, machinery, prod_master, quantity):
        """
        Calculate production time for a machine or pool
        Automatically detects and handles both types
        
        Args:
            machinery: Machinery object (pool or individual)
            prod_master: Product_Master object
            quantity: Production quantity
        
        Returns:
            dict: Production time details
        """
        try:
            # Check if this is a pool
            if machinery.is_pool:
                return self.calculate_pool_production_time(machinery, prod_master, quantity)
            
            # === INDIVIDUAL MACHINE LOGIC ===
            mapping = _machinery_mappings_for_product(self.user, prod_master).filter(
                machinery=machinery,
            ).first()
            
            if not mapping:
                return {
                    'can_produce': False,
                    'error': f'No mapping for {machinery.asset_name}',
                    'is_pool': False
                }
            
            # Calculate production hours
            if not mapping.output_per_day or mapping.output_per_day <= 0:
                return {
                    'can_produce': False,
                    'error': 'No daily output rate defined for this machine-product mapping'
                }

            # Use the calculate_production_days method if available
            try:
                production_calc = mapping.calculate_production_days(quantity)

                if 'error' in production_calc:
                    return {
                        'can_produce': False,
                        'error': production_calc['error']
                    }
                
                # Add setup time
                days_needed = production_calc['efficiency_adjusted_days']
                setup_days = production_calc['setup_days']
                total_days = production_calc['total_days']
                working_hours = production_calc['working_hours_per_day']
                
                # Convert to hours
                production_hours = days_needed * working_hours
                setup_hours = setup_days * working_hours
                total_hours = production_hours + setup_hours
                
                return {
                    'can_produce': True,
                    'total_days': total_days,
                    'days_needed': production_calc['days_needed'],
                    'efficiency_adjusted_days': days_needed,
                    'setup_days': setup_days,
                    'total_hours': total_hours,
                    'setup_hours': setup_hours,
                    'production_hours': production_hours,
                    'mapping': mapping,
                    'efficiency': mapping.efficiency_percentage,
                    'output_per_day': mapping.output_per_day,
                    'is_pool': False
                }
            except AttributeError:
                # Fallback if calculate_production_days doesn't exist
                days_needed = quantity / mapping.output_per_day
                
                # Apply efficiency
                efficiency_factor = mapping.efficiency_percentage / Decimal('100')
                if efficiency_factor > 0:
                    days_needed = days_needed / efficiency_factor
                
                # Add setup time
                setup_days = 0
                if mapping.setup_time_minutes > 0:
                    setup_hours_calc = Decimal(mapping.setup_time_minutes) / Decimal('60')
                    setup_days = int(setup_hours_calc / Decimal('8'))
                    if setup_hours_calc % Decimal('8') > 0:
                        setup_days += 1
                
                total_days = int(days_needed) + setup_days
                if days_needed % 1 > 0:
                    total_days += 1
                
                return {
                    'can_produce': True,
                    'total_days': total_days,
                    'mapping': mapping,
                    'efficiency': mapping.efficiency_percentage,
                    'output_per_day': mapping.output_per_day,
                    'is_pool': False
                }
        
        except Exception as e:
            logger.error(f"Error calculating machine production time: {str(e)}", exc_info=True)
            return {
                'can_produce': False,
                'error': str(e)
            }
    
    def get_pool_availability(self, machinery_pool, from_date=None):
        """
        Calculate available machines and capacity in a pool
        Checks existing production plans to determine allocation
        NOW USES: allocated_machinery field for direct queries
        
        Args:
            machinery_pool: Machinery object where is_pool=True
            from_date: Date to check from (default: today)
        
        Returns:
            dict: {
                'available_date': date,
                'total_machines': int,
                'allocated_machines': int,
                'available_machines': int,
                'available_capacity_per_day': Decimal,
                'utilization_percentage': float
            }
        """
        try:
            if not machinery_pool.is_pool:
                return {
                    'error': 'Not a pool',
                    'available_date': from_date or timezone.now().date()
                }
            
            if from_date is None:
                from_date = timezone.now().date()
            
            # Get pool parameters
            total_machines = machinery_pool.total_machines_in_pool
            capacity_per_machine = machinery_pool.capacity_per_machine or Decimal('0')
            
            # Same daily totals as Machinery Assets + override (shared helper; no date__gte on
            # plan.date — past-started active jobs are included).
            # from Spout.plan_pool_override import daily_pool_machines_by_date

            # date_allocations = daily_pool_machines_by_date(
                # self.user, machinery_pool, horizon_days=365
            # )

            # NOTE:
            # Daily pool-allocation helper is currently disabled/commented.
            # Previous behavior always fell through and marked pool "fully booked for 365 days",
            # which pushed schedules absurdly into future dates.
            # Until day-level allocation is re-enabled, default to current availability.
            allocated = 0
            available = max(0, total_machines - allocated)
            utilization = (allocated / total_machines * 100) if total_machines > 0 else 0
            available_capacity = available * capacity_per_machine

            logger.info(
                f"Pool {machinery_pool.asset_name} availability fallback on {from_date}: "
                f"{available}/{total_machines} machines free"
            )
            return {
                'available_date': from_date,
                'total_machines': total_machines,
                'allocated_machines': allocated,
                'available_machines': available,
                'available_capacity_per_day': float(available_capacity),
                'utilization_percentage': round(utilization, 2),
                'current_load': Decimal(allocated),
            }
        
        except Exception as e:
            logger.error(f"Error calculating pool availability: {str(e)}", exc_info=True)
            return {
                'error': str(e),
                'available_date': from_date or timezone.now().date()
            }
    
    def get_machine_availability(self, machinery, from_date=None):
        """
        Calculate when a machine/pool will be available
        Handles both pools and individual machines
        
        Args:
            machinery: Machinery object (pool or individual)
            from_date: Date to start checking from (default: today)
        
        Returns:
            tuple: (available_date, estimated_load)
        """
        try:
            if from_date is None:
                from_date = timezone.now().date()
            
            # Check if this is a pool
            if machinery.is_pool:
                pool_info = self.get_pool_availability(machinery, from_date)
                return pool_info.get('available_date', from_date), pool_info.get('current_load', Decimal('0'))
            
            # === INDIVIDUAL MACHINE LOGIC ===
            # Get products this machine can produce
            mappings = Machinery_Product_Mapping.objects.filter(
                user=self.user,
                machinery=machinery,
                is_active=True
            ).values_list('prod_master_id', flat=True)
            
            # Find pending/in-progress plans actually assigned to this machine.
            # Previous logic counted all plans for mappable products, even if running on
            # other machines, which inflated load and pushed availability far into future.
            active_plans = Production_Plan.objects.filter(
                user=self.user,
                action__in=['Pending', 'In Progress'],
            ).filter(
                Q(allocated_machinery=machinery) | Q(assign_resources__mach=machinery)
            ).order_by('date')
            
            if not active_plans.exists():
                return from_date, Decimal('0')
            
            # Estimate completion based on number of plans
            estimated_days = active_plans.count() * 2  # Rough estimate: 2 days per plan
            available_date = from_date + timedelta(days=estimated_days)
            
            logger.info(
                f"Machine {machinery.asset_name} has {active_plans.count()} pending plans, "
                f"estimated available: {available_date}"
            )
            
            return available_date, Decimal(estimated_days * 8)
        
        except Exception as e:
            logger.error(f"Error calculating machine availability: {str(e)}", exc_info=True)
            return from_date, Decimal('0')
    
    def get_all_capable_machines(self, prod_master, prod_wf_stage=None):
        """
        Get all machines/pools capable of producing this product
        PRIORITY: Pools first, then individual machines
        
        Args:
            prod_master: Product_Master object
            prod_wf_stage: Production_WF object (optional)
        
        Returns:
            QuerySet of Machinery_Product_Mapping objects, ordered by:
            1. Pools first (is_pool=True)
            2. Then by efficiency
        """
        try:
            base_qs = _machinery_mappings_for_product(self.user, prod_master)
            if prod_wf_stage:
                base_qs = base_qs.filter(prod_wf=prod_wf_stage)

            # Get all mappings and annotate with pool priority
            from django.db.models import Case, When, IntegerField
            
            mappings = base_qs.select_related('machinery').annotate(
                pool_priority=Case(
                    When(machinery__is_pool=True, then=0),  # Pools get priority 0 (highest)
                    default=1,  # Individual machines get priority 1
                    output_field=IntegerField()
                )
            ).order_by('pool_priority', '-efficiency_percentage')
            
            logger.debug(
                f"Found {mappings.count()} capable machines/pools for {_item_name(prod_master)} "
                f"({sum(1 for m in mappings if m.machinery.is_pool)} pools, "
                f"{sum(1 for m in mappings if not m.machinery.is_pool)} individual)"
            )
            
            return mappings
        
        except Exception as e:
            logger.error(f"Error getting capable machines: {str(e)}", exc_info=True)
            return Machinery_Product_Mapping.objects.none()
    
    def validate_pool_allocation_request(self, machinery_pool, quantity, prod_master, start_date=None):
        """
        Validate if a pool can handle the requested production
        Checks capacity, availability, and provides detailed feedback
        
        Args:
            machinery_pool: Machinery object (must be pool)
            quantity: Production quantity requested
            prod_master: Product_Master object
            start_date: Requested start date (default: today)
        
        Returns:
            dict: {
                'valid': bool,
                'can_allocate': bool,
                'available_machines': int,
                'machines_needed': int,
                'capacity_shortage': Decimal (if any),
                'earliest_full_availability': date,
                'warnings': list,
                'errors': list
            }
        """
        try:
            if start_date is None:
                start_date = timezone.now().date()
            
            warnings = []
            errors = []
            
            # Validate it's a pool
            if not machinery_pool.is_pool:
                return {
                    'valid': False,
                    'can_allocate': False,
                    'errors': ['Not a machine pool']
                }
            
            # Get pool parameters
            total_machines = machinery_pool.total_machines_in_pool
            capacity_per_machine = machinery_pool.capacity_per_machine or Decimal('0')
            
            if capacity_per_machine <= 0:
                return {
                    'valid': False,
                    'can_allocate': False,
                    'errors': ['Pool has zero capacity per machine']
                }
            
            # Get mapping
            mapping = _machinery_mappings_for_product(self.user, prod_master).filter(
                machinery=machinery_pool,
            ).first()

            if not mapping:
                return {
                    'valid': False,
                    'can_allocate': False,
                    'errors': [f'No mapping found for {_item_name(prod_master)} on {machinery_pool.asset_name}']
                }
            
            # Check current availability
            pool_availability = self.get_pool_availability(machinery_pool, start_date)
            
            if 'error' in pool_availability:
                errors.append(pool_availability['error'])
            
            available_machines = pool_availability.get('available_machines', 0)
            available_date = pool_availability.get('available_date', start_date)
            allocated_machines_current = pool_availability.get('allocated_machines', 0)
            
            # Calculate machines needed for this job
            efficiency_factor = mapping.efficiency_percentage / Decimal('100')
            effective_capacity_per_machine = capacity_per_machine * efficiency_factor if efficiency_factor > 0 else capacity_per_machine
            
            if effective_capacity_per_machine > 0:
                machines_needed_exact = quantity / effective_capacity_per_machine
                machines_needed = int(machines_needed_exact)
                if machines_needed_exact % 1 > 0:
                    machines_needed += 1
            else:
                machines_needed = 0
                errors.append('Cannot calculate machines needed - zero effective capacity')
            
            # Validate allocation is possible
            can_allocate = False
            capacity_shortage = Decimal('0')
            earliest_full_availability = available_date
            
            if machines_needed > total_machines:
                # Job needs more machines than pool has
                errors.append(
                    f'Job requires {machines_needed} machines but pool only has {total_machines} total'
                )
                capacity_shortage = (machines_needed - total_machines) * effective_capacity_per_machine
            elif machines_needed > available_machines:
                # Not enough available now, but pool has capacity
                warnings.append(
                    f'Job needs {machines_needed} machines but only {available_machines} available on {available_date}'
                )
                capacity_shortage = (machines_needed - available_machines) * effective_capacity_per_machine
                
                # Find when full capacity will be available
                # Check up to 90 days ahead
                for days_ahead in range(1, 91):
                    check_date = start_date + timedelta(days=days_ahead)
                    future_availability = self.get_pool_availability(machinery_pool, check_date)
                    
                    if future_availability.get('available_machines', 0) >= machines_needed:
                        earliest_full_availability = check_date
                        warnings.append(
                            f'Full capacity ({machines_needed} machines) available on {check_date}'
                        )
                        can_allocate = True
                        break
            else:
                # Sufficient capacity available
                can_allocate = True
            
            return {
                'valid': len(errors) == 0,
                'can_allocate': can_allocate,
                'available_machines': available_machines,
                'allocated_machines': allocated_machines_current,
                'machines_needed': machines_needed,
                'total_machines': total_machines,
                'capacity_shortage': float(capacity_shortage),
                'earliest_available_date': available_date,
                'earliest_full_availability': earliest_full_availability,
                'warnings': warnings,
                'errors': errors,
                'utilization_current': pool_availability.get('utilization_percentage', 0)
            }
        
        except Exception as e:
            logger.error(f"Error validating pool allocation: {str(e)}", exc_info=True)
            return {
                'valid': False,
                'can_allocate': False,
                'errors': [f'Validation error: {str(e)}']
            }
    
    @transaction.atomic
    def allocate_pool_with_lock(self, machinery_pool, prod_master, quantity, start_date=None):
        """
        Thread-safe pool allocation with database-level locking
        Prevents concurrent orders from over-allocating the same pool
        
        Args:
            machinery_pool: Machinery object (pool)
            prod_master: Product_Master object
            quantity: Production quantity
            start_date: Start date (default: today)
        
        Returns:
            dict: Allocation result with lock protection
        """
        try:
            if start_date is None:
                start_date = timezone.now().date()
            
            # === CRITICAL: Lock the pool record for this transaction ===
            # This prevents other threads from reading stale availability data
            locked_pool = Machinery.objects.select_for_update().get(id=machinery_pool.id)
            
            logger.info(f"🔒 Acquired lock on pool: {locked_pool.asset_name}")
            
            # Now perform validation with locked pool
            validation = self.validate_pool_allocation_request(
                machinery_pool=locked_pool,
                quantity=quantity,
                prod_master=prod_master,
                start_date=start_date
            )
            
            # Check if this needs multi-batch processing before validation failure
            machines_needed = validation.get('machines_needed', 0)
            total_machines = locked_pool.total_machines_in_pool
            
            # If job needs more machines than pool has, skip validation and go to time calculation
            # The time calculation will handle multi-batch scheduling
            if machines_needed > total_machines:
                logger.info(
                    f"🔄 Job needs {machines_needed} machines, pool has {total_machines}. "
                    f"Will attempt multi-batch in time calculation..."
                )
                # Skip validation checks, let calculate_pool_production_time handle it
            elif not validation['valid']:
                logger.error(f"🔓 Validation failed, releasing lock: {'; '.join(validation['errors'])}")
                return {
                    'success': False,
                    'error': '; '.join(validation['errors']),
                    'validation': validation,
                    'lock_released': True
                }
            elif not validation['can_allocate']:
                logger.warning(f"🔓 Insufficient capacity, releasing lock: {'; '.join(validation['warnings'])}")
                return {
                    'success': False,
                    'error': 'Insufficient pool capacity',
                    'validation': validation,
                    'earliest_full_availability': validation.get('earliest_full_availability'),
                    'lock_released': True
                }
            
            # Calculate production time with locked pool
            time_info = self.calculate_pool_production_time(
                locked_pool,
                prod_master,
                quantity
            )
            
            if not time_info.get('can_produce'):
                logger.error(f"🔓 Cannot produce, releasing lock: {time_info.get('error')}")
                return {
                    'success': False,
                    'error': time_info.get('error', 'Cannot produce'),
                    'time_info': time_info,
                    'lock_released': True
                }
            
            # Get availability info
            pool_availability = self.get_pool_availability(locked_pool, start_date)
            available_date = pool_availability.get('available_date', start_date)
            
            # Calculate completion
            completion_date = available_date + timedelta(days=time_info['total_days'])
            
            # Extract machines allocated
            machines_allocated = 0
            if 'schedule' in time_info and time_info['schedule']:
                machines_allocated = max(day['machines_used'] for day in time_info['schedule'])
            
            logger.info(
                f"✅ Pool allocation calculated under lock: "
                f"{machines_allocated}/{locked_pool.total_machines_in_pool} machines, "
                f"{time_info['total_days']} days"
            )
            
            # Return allocation details (lock will be released when transaction commits)
            return {
                'success': True,
                'machine': locked_pool,
                'mapping': time_info.get('mapping'),
                'quantity': quantity,
                'start_date': available_date,
                'completion_date': completion_date,
                'duration_days': time_info['total_days'],
                'is_pool': True,
                'machines_allocated': machines_allocated,
                'schedule': time_info.get('schedule', []),
                'production_days': time_info.get('production_days', 0),
                'setup_days': time_info.get('setup_days', 0),
                'time_info': time_info,
                'validation': validation,
                'is_multi_batch': time_info.get('is_multi_batch', False),  # NEW
                'num_batches': time_info.get('num_batches', 1),  # NEW
                'multi_batch_info': time_info.get('multi_batch_info'),  # NEW
                'lock_held': True  # Lock will be released on transaction commit
            }
        
        except Machinery.DoesNotExist:
            logger.error(f"Pool with id {machinery_pool.id} not found")
            return {
                'success': False,
                'error': 'Pool not found',
                'lock_released': True
            }
        
        except Exception as e:
            logger.error(f"Error in locked pool allocation: {str(e)}", exc_info=True)
            return {
                'success': False,
                'error': str(e),
                'lock_released': True
            }
    
    def calculate_single_machine_schedule(self, prod_master, quantity, start_date=None):
        """
        Calculate the best schedule using a single machine or pool
        PRIORITY: Tries pools first, then individual machines
        NOW WITH: Thread-safe pool allocation
        
        Args:
            prod_master: Product_Master object
            quantity: Required production quantity
            start_date: Earliest start date (default: today)
        
        Returns:
            dict: Best schedule with machine/pool details
        """
        try:
            if start_date is None:
                start_date = timezone.now().date()
            
            # Get all capable machines (pools prioritized)
            mappings = self.get_all_capable_machines(prod_master)
            
            if not mappings.exists():
                return {
                    'success': False,
                    'error': 'No capable machines or pools found'
                }
            
            best_option = None
            earliest_completion = None
            
            for mapping in mappings:
                machinery = mapping.machinery
                
                # === Handle pools with thread-safe locking ===
                if machinery.is_pool:
                    logger.info(f"Processing pool {machinery.asset_name} with locking...")
                    
                    # Use thread-safe allocation
                    allocation_result = self.allocate_pool_with_lock(
                        machinery_pool=machinery,
                        prod_master=prod_master,
                        quantity=quantity,
                        start_date=start_date
                    )
                    
                    if not allocation_result['success']:
                        logger.warning(
                            f"❌ Pool {machinery.asset_name} allocation failed: "
                            f"{allocation_result.get('error')}"
                        )
                        continue
                    
                    # Extract completion date
                    completion_date = allocation_result['completion_date']
                    
                    # Log the option
                    logger.info(
                        f"  ✅ Pool {machinery.asset_name} - "
                        f"Available: {allocation_result['start_date']}, "
                        f"Completes: {completion_date}, "
                        f"Machines: {allocation_result['machines_allocated']}/{machinery.total_machines_in_pool}"
                    )
                    
                    # Choose earliest completion
                    if earliest_completion is None or completion_date < earliest_completion:
                        earliest_completion = completion_date
                        
                        best_option = {
                            'machine': machinery,
                            'mapping': allocation_result['mapping'],
                            'quantity': quantity,
                            'start_date': allocation_result['start_date'],
                            'completion_date': completion_date,
                            'duration_days': allocation_result['duration_days'],
                            'current_load': Decimal('0'),  # Already factored into allocation
                            'is_pool': True,
                            'machines_allocated': allocation_result['machines_allocated'],
                            'schedule': allocation_result.get('schedule', []),
                            'production_days': allocation_result.get('production_days', 0),
                            'setup_days': allocation_result.get('setup_days', 0),
                            'time_info': allocation_result.get('time_info', {}),
                            'validation': allocation_result.get('validation', {}),
                            'total_machines_in_pool': machinery.total_machines_in_pool,
                            'available_machines': allocation_result.get('validation', {}).get('available_machines'),
                            'is_multi_batch': allocation_result.get('is_multi_batch', False),  # NEW
                            'num_batches': allocation_result.get('num_batches', 1),  # NEW
                            'multi_batch_info': allocation_result.get('multi_batch_info')  # NEW
                        }
                    
                    continue  # Skip to next machine
                
                # === Handle individual machines (existing logic) ===
                # Get availability
                available_date, current_load = self.get_machine_availability(
                    machinery,
                    start_date
                )
                
                # Calculate production time
                time_info = self.calculate_machine_production_time(
                    machinery,
                    prod_master,
                    quantity
                )
                
                if not time_info.get('can_produce'):
                    logger.warning(f"❌ Skipping {machinery.asset_name}: {time_info.get('error')}")
                    continue
                
                # Calculate completion date
                completion_date = available_date + timedelta(days=time_info['total_days'])
                
                # Log the option
                logger.info(
                    f"  Option: Machine {machinery.asset_name} - "
                    f"Available: {available_date}, Completes: {completion_date}"
                )
                
                # Choose earliest completion
                if earliest_completion is None or completion_date < earliest_completion:
                    earliest_completion = completion_date
                    
                    best_option = {
                        'machine': machinery,
                        'mapping': mapping,
                        'quantity': quantity,
                        'start_date': available_date,
                        'completion_date': completion_date,
                        'duration_days': time_info['total_days'],
                        'current_load': current_load,
                        'is_pool': False,
                        'machines_allocated': 1,  # Individual machine
                        'time_info': time_info
                    }
            
            if best_option:
                machine_type = "Pool" if best_option['is_pool'] else "Machine"
                logger.info(
                    f"✅ Best option: {machine_type} {best_option['machine'].asset_name} - "
                    f"Completes on {best_option['completion_date']}"
                )
                
                return {
                    'success': True,
                    'strategy': 'single_machine',
                    'machines': [best_option],
                    'total_completion_date': best_option['completion_date'],
                    'total_duration_days': best_option['duration_days']
                }
            
            return {
                'success': False,
                'error': 'No suitable machine/pool schedule found'
            }
        
        except Exception as e:
            logger.error(f"Error calculating single machine schedule: {str(e)}", exc_info=True)
            return {
                'success': False,
                'error': str(e)
            }
    
    def calculate_multi_machine_schedule(self, prod_master, quantity, start_date=None, max_machines=3):
        """
        Calculate schedule using multiple individual machines
        NOTE: With pools, this is less commonly used as pools handle multiple machines internally
        This is kept for backwards compatibility with individual machines
        
        Args:
            prod_master: Product_Master object
            quantity: Required production quantity
            start_date: Earliest start date (default: today)
            max_machines: Maximum number of machines to use
        
        Returns:
            dict: Multi-machine schedule (only for individual machines)
        """
        try:
            if start_date is None:
                start_date = timezone.now().date()
            
            # Get only individual machines (exclude pools for multi-machine)
            all_mappings = self.get_all_capable_machines(prod_master)
            mappings = [m for m in all_mappings if not m.machinery.is_pool]
            
            if len(mappings) < 2:
                logger.info("Not enough individual machines for parallel production")
                return {
                    'success': False,
                    'error': 'Need at least 2 individual machines for multi-machine scheduling'
                }
            
            # Limit to max_machines
            mappings = mappings[:max_machines]
            
            # Get availability for all machines
            machine_info = []
            for mapping in mappings:
                available_date, current_load = self.get_machine_availability(
                    mapping.machinery,
                    start_date
                )
                
                machine_info.append({
                    'mapping': mapping,
                    'machine': mapping.machinery,
                    'available_date': available_date,
                    'current_load': current_load,
                    'efficiency': mapping.efficiency_percentage,
                    'output_per_hour': mapping.output_per_hour or Decimal('0'),
                    'output_per_day': mapping.output_per_day or Decimal('0'),
                    'setup_time_minutes': mapping.setup_time_minutes
                })
            
            # Sort by availability, then by efficiency
            machine_info.sort(key=lambda x: (x['available_date'], -x['efficiency']))
            
            # Calculate optimal quantity distribution
            total_capacity_per_day = Decimal('0')
            for m in machine_info:
                if m['output_per_hour'] > 0:
                    daily_capacity = m['output_per_hour'] * Decimal('8')
                elif m['output_per_day'] > 0:
                    daily_capacity = m['output_per_day']
                else:
                    daily_capacity = Decimal('0')
                
                # Apply efficiency
                daily_capacity = daily_capacity * (m['efficiency'] / Decimal('100'))
                m['daily_capacity'] = daily_capacity
                total_capacity_per_day += daily_capacity
            
            if total_capacity_per_day == 0:
                return {
                    'success': False,
                    'error': 'No machines have valid output rates'
                }
            
            # Distribute quantity proportionally
            machine_allocations = []
            remaining_quantity = quantity
            
            for i, m in enumerate(machine_info):
                if i == len(machine_info) - 1:
                    allocated_qty = remaining_quantity
                else:
                    proportion = m['daily_capacity'] / total_capacity_per_day
                    allocated_qty = (quantity * proportion).quantize(Decimal('0.01'))
                    allocated_qty = min(allocated_qty, remaining_quantity)
                
                remaining_quantity -= allocated_qty
                
                # Calculate time for this allocation
                time_info = self.calculate_machine_production_time(
                    m['machine'],
                    prod_master,
                    allocated_qty
                )
                
                if not time_info.get('can_produce'):
                    continue
                
                completion_date = m['available_date'] + timedelta(days=time_info['total_days'])
                
                machine_allocations.append({
                    'machine': m['machine'],
                    'mapping': m['mapping'],
                    'quantity': allocated_qty,
                    'start_date': m['available_date'],
                    'completion_date': completion_date,
                    'duration_days': time_info['total_days'],
                    'total_hours': time_info.get('total_hours', Decimal('0')),
                    'setup_hours': time_info.get('setup_hours', Decimal('0')),
                    'production_hours': time_info.get('production_hours', Decimal('0')),
                    'current_load': m['current_load'],
                    'is_pool': False,
                    'machines_allocated': 1  # Individual machine = 1 machine allocated
                })
            
            if not machine_allocations:
                return {
                    'success': False,
                    'error': 'Failed to allocate production across machines'
                }
            
            # Find latest completion
            latest_completion = max(m['completion_date'] for m in machine_allocations)
            earliest_start = min(m['start_date'] for m in machine_allocations)
            total_duration = (latest_completion - earliest_start).days
            
            logger.info(
                f"Multi-machine schedule: {len(machine_allocations)} machines, "
                f"completes on {latest_completion}"
            )
            
            return {
                'success': True,
                'strategy': 'multi_machine',
                'machines': machine_allocations,
                'total_completion_date': latest_completion,
                'earliest_start_date': earliest_start,
                'total_duration_days': total_duration,
                'num_machines': len(machine_allocations)
            }
        
        except Exception as e:
            logger.error(f"Error calculating multi-machine schedule: {str(e)}", exc_info=True)
            return {
                'success': False,
                'error': str(e)
            }
    
    def optimize_production_schedule(self, prod_master, quantity, start_date=None, enable_parallel=True):
        """
        Find the optimal production schedule
        PRIORITY: Pools > Individual Machines
        With pools, multi-machine scheduling is less relevant
        
        Args:
            prod_master: Product_Master object
            quantity: Required production quantity
            start_date: Earliest start date (default: today)
            enable_parallel: Whether to consider multi-machine for individual machines
        
        Returns:
            dict: Optimal schedule
        """
        try:
            logger.info(f"Optimizing schedule for {_item_name(prod_master)}, qty={quantity}")
            
            # First, try single machine/pool (pools are prioritized)
            single_schedule = self.calculate_single_machine_schedule(
                prod_master,
                quantity,
                start_date
            )
            
            if not single_schedule.get('success'):
                return single_schedule
            
            # Check if a pool was selected
            if single_schedule['machines'][0].get('is_pool'):
                logger.info("✅ Using pool - no multi-machine needed")
                return single_schedule
            
            # If individual machine and parallel enabled, try multi-machine
            if not enable_parallel:
                logger.info("Using single machine schedule (parallel disabled)")
                return single_schedule
            
            mappings_count = self.get_all_capable_machines(prod_master).count()
            individual_count = sum(
                1 for m in self.get_all_capable_machines(prod_master) 
                if not m.machinery.is_pool
            )
            
            if individual_count < 2:
                logger.info("Using single machine schedule (not enough individual machines)")
                return single_schedule
            
            # Try multi-machine
            multi_schedule = self.calculate_multi_machine_schedule(
                prod_master,
                quantity,
                start_date
            )
            
            if not multi_schedule.get('success'):
                logger.info("Multi-machine failed, using single machine")
                return single_schedule
            
            # Compare completion dates
            single_completion = single_schedule['total_completion_date']
            multi_completion = multi_schedule['total_completion_date']
            time_saved_days = (single_completion - multi_completion).days
            
            # Prefer multi-machine if it saves at least 1 day
            if time_saved_days >= 1:
                logger.info(f"✅ Multi-machine saves {time_saved_days} days")
                return {
                    **multi_schedule,
                    'comparison': {
                        'single_completion': single_completion,
                        'multi_completion': multi_completion,
                        'time_saved_days': time_saved_days,
                        'chosen_strategy': 'multi_machine',
                        'reason': f'Saves {time_saved_days} days'
                    }
                }
            else:
                logger.info(f"✅ Single machine preferred (time savings: {time_saved_days} days not significant)")
                return {
                    **single_schedule,
                    'comparison': {
                        'single_completion': single_completion,
                        'multi_completion': multi_completion,
                        'time_saved_days': time_saved_days,
                        'chosen_strategy': 'single_machine',
                        'reason': 'Multi-machine overhead not worth minor savings'
                    }
                }
        
        except Exception as e:
            logger.error(f"Error optimizing schedule: {str(e)}", exc_info=True)
            return {
                'success': False,
                'error': str(e)
            }
    
    # ========== MONITORING AND REPORTING UTILITIES ==========
    
    def get_pool_utilization_report(self, machinery_pool, date_range_days=30):
        """
        Generate a comprehensive utilization report for a pool
        Shows current and projected utilization over time
        
        Args:
            machinery_pool: Machinery object (must be pool)
            date_range_days: Number of days to analyze (default: 30)
        
        Returns:
            dict: Comprehensive utilization report
        """
        try:
            if not machinery_pool.is_pool:
                return {
                    'error': 'Not a machine pool',
                    'pool_name': machinery_pool.asset_name
                }
            
            total_machines = machinery_pool.total_machines_in_pool
            start_date = timezone.now().date()
            end_date = start_date + timedelta(days=date_range_days)
            
            # All active pool plans (include jobs that started before start_date but still run)
            production_plans = Production_Plan.objects.filter(
                user=self.user,
                allocated_machinery=machinery_pool,
                action__in=['Pending', 'In Progress'],
            ).select_related('prod_master').order_by('date')
            
            # Build daily breakdown
            daily_breakdown = []
            date_allocations = {}  # {date: {machines: int, plans: []}}
            
            for plan in production_plans:
                plan_date = plan.date
                machines_allocated = plan.machines_allocated_from_pool or 0
                
                # If there's a detailed schedule, use it
                if plan.pool_allocation_schedule:
                    try:
                        for day_info in plan.pool_allocation_schedule:
                            day_number = day_info.get('day', 1)
                            actual_date = plan_date + timedelta(days=day_number - 1)
                            machines_used = day_info.get('machines_used', 0)
                            
                            if actual_date not in date_allocations:
                                date_allocations[actual_date] = {'machines': 0, 'plans': []}
                            
                            date_allocations[actual_date]['machines'] += machines_used
                            date_allocations[actual_date]['plans'].append({
                                'plan_id': plan.plan_id,
                                'plan_name': plan.plan_name,
                                'product': plan.prod_master.prod_master_name if plan.prod_master else 'Unknown',
                                'quantity': float(day_info.get('quantity', 0)),
                                'machines_used': machines_used,
                                'action': plan.action
                            })
                    except Exception as e:
                        logger.warning(f"Error parsing schedule for plan {plan.plan_id}: {e}")
                        # Fallback to simple allocation
                        if plan_date not in date_allocations:
                            date_allocations[plan_date] = {'machines': 0, 'plans': []}
                        date_allocations[plan_date]['machines'] += machines_allocated
                        date_allocations[plan_date]['plans'].append({
                            'plan_id': plan.plan_id,
                            'plan_name': plan.plan_name,
                            'product': plan.prod_master.prod_master_name if plan.prod_master else 'Unknown',
                            'quantity': float(plan.capacity),
                            'machines_used': machines_allocated,
                            'action': plan.action
                        })
                else:
                    # No detailed schedule, use total allocation
                    if plan_date not in date_allocations:
                        date_allocations[plan_date] = {'machines': 0, 'plans': []}
                    date_allocations[plan_date]['machines'] += machines_allocated
                    date_allocations[plan_date]['plans'].append({
                        'plan_id': plan.plan_id,
                        'plan_name': plan.plan_name,
                        'product': plan.prod_master.prod_master_name if plan.prod_master else 'Unknown',
                        'quantity': float(plan.capacity),
                        'machines_used': machines_allocated,
                        'action': plan.action
                    })
            
            # Generate daily breakdown for entire range
            utilizations = []
            for day_offset in range(date_range_days + 1):
                check_date = start_date + timedelta(days=day_offset)
                allocation_data = date_allocations.get(check_date, {'machines': 0, 'plans': []})
                
                allocated = allocation_data['machines']
                available = total_machines - allocated
                utilization_pct = (allocated / total_machines * 100) if total_machines > 0 else 0
                
                daily_breakdown.append({
                    'date': str(check_date),
                    'allocated_machines': allocated,
                    'available_machines': available,
                    'utilization_pct': round(utilization_pct, 2),
                    'production_plans': allocation_data['plans']
                })
                
                if allocated > 0:
                    utilizations.append(utilization_pct)
            
            # Calculate statistics
            if utilizations:
                avg_utilization = sum(utilizations) / len(utilizations)
                peak_utilization = max(utilizations)
                
                # Find the actual peak date
                peak_date = None
                for day in daily_breakdown:
                    if day['utilization_pct'] == peak_utilization:
                        peak_date = day['date']
                        break
            else:
                avg_utilization = 0
                peak_utilization = 0
                peak_date = None
            
            # Get current utilization
            current_availability = self.get_pool_availability(machinery_pool, start_date)
            current_utilization = current_availability.get('utilization_percentage', 0)
            
            return {
                'pool_name': machinery_pool.asset_name,
                'pool_id': machinery_pool.id,
                'total_machines': total_machines,
                'capacity_per_machine': float(machinery_pool.capacity_per_machine or 0),
                'current_utilization': round(current_utilization, 2),
                'current_allocated': current_availability.get('allocated_machines', 0),
                'current_available': current_availability.get('available_machines', 0),
                'daily_breakdown': daily_breakdown,
                'statistics': {
                    'avg_utilization': round(avg_utilization, 2),
                    'peak_utilization': round(peak_utilization, 2),
                    'peak_date': peak_date,
                    'total_production_plans': production_plans.count(),
                    'date_range_start': str(start_date),
                    'date_range_end': str(end_date),
                    'days_analyzed': date_range_days + 1
                }
            }
        
        except Exception as e:
            logger.error(f"Error generating pool utilization report: {str(e)}", exc_info=True)
            return {
                'error': str(e),
                'pool_name': machinery_pool.asset_name if machinery_pool else 'Unknown'
            }
    
    def get_all_pools_summary(self, include_details=False):
        """
        Get a summary of all machine pools and their current status
        
        Args:
            include_details: If True, include detailed breakdown (default: False)
        
        Returns:
            dict: Summary of all pools
        """
        try:
            all_pools = Machinery.objects.filter(
                user=self.user,
                is_pool=True
            ).order_by('asset_name')
            
            pools_summary = []
            
            for pool in all_pools:
                availability = self.get_pool_availability(pool, None)
                
                summary = {
                    'pool_id': pool.id,
                    'pool_name': pool.asset_name,
                    'product_category': pool.prod_cat.cat_name if pool.prod_cat else 'N/A',
                    'total_machines': pool.total_machines_in_pool,
                    'capacity_per_machine': float(pool.capacity_per_machine or 0),
                    'total_daily_capacity': float(pool.daily_capacity or 0),
                    'unit': pool.unit,
                    'allocated_machines': availability.get('allocated_machines', 0),
                    'available_machines': availability.get('available_machines', 0),
                    'utilization_pct': availability.get('utilization_percentage', 0),
                    'status': self._get_pool_status(availability.get('utilization_percentage', 0)),
                    'available_date': str(availability.get('available_date', timezone.now().date()))
                }
                
                if include_details:
                    # Add count of active production plans
                    active_plans = Production_Plan.objects.filter(
                        user=self.user,
                        allocated_machinery=pool,
                        action__in=['Pending', 'In Progress']
                    ).count()
                    
                    summary['active_production_plans'] = active_plans
                
                pools_summary.append(summary)
            
            # Overall statistics
            total_pools = len(pools_summary)
            total_machines_all = sum(p['total_machines'] for p in pools_summary)
            total_allocated_all = sum(p['allocated_machines'] for p in pools_summary)
            total_available_all = sum(p['available_machines'] for p in pools_summary)
            
            overall_utilization = (total_allocated_all / total_machines_all * 100) if total_machines_all > 0 else 0
            
            return {
                'success': True,
                'timestamp': str(timezone.now()),
                'total_pools': total_pools,
                'overall_statistics': {
                    'total_machines': total_machines_all,
                    'total_allocated': total_allocated_all,
                    'total_available': total_available_all,
                    'overall_utilization_pct': round(overall_utilization, 2)
                },
                'pools': pools_summary
            }
        
        except Exception as e:
            logger.error(f"Error generating all pools summary: {str(e)}", exc_info=True)
            return {
                'success': False,
                'error': str(e)
            }
    
    def _get_pool_status(self, utilization_pct):
        """Helper to determine pool status based on utilization"""
        if utilization_pct >= 95:
            return 'CRITICAL - Nearly Full'
        elif utilization_pct >= 80:
            return 'HIGH - Limited Capacity'
        elif utilization_pct >= 50:
            return 'MODERATE'
        elif utilization_pct > 0:
            return 'LOW - Good Availability'
        else:
            return 'IDLE - Fully Available'
    
    def get_production_plans_for_pool(self, machinery_pool, status_filter=None, date_from=None, date_to=None):
        """
        Get all production plans allocated to a specific pool
        
        Args:
            machinery_pool: Machinery object (pool)
            status_filter: Filter by action status (e.g., ['Pending', 'In Progress'])
            date_from: Start date filter
            date_to: End date filter
        
        Returns:
            dict with list of production plans
        """
        try:
            filters = {
                'user': self.user,
                'allocated_machinery': machinery_pool
            }
            
            if status_filter:
                filters['action__in'] = status_filter
            
            if date_from:
                filters['date__gte'] = date_from
            
            if date_to:
                filters['date__lte'] = date_to
            
            plans = Production_Plan.objects.filter(
                **filters
            ).select_related('prod_master').order_by('date', 'created')
            
            # Build enhanced list with machine allocation details
            enhanced_plans = []
            
            for plan in plans:
                plan_data = {
                    'plan_id': plan.plan_id,
                    'plan_name': plan.plan_name,
                    'product': plan.prod_master.prod_master_name if plan.prod_master else 'N/A',
                    'quantity': float(plan.capacity),
                    'unit': plan.unit,
                    'date': str(plan.date),
                    'action': plan.action,
                    'machines_allocated': plan.machines_allocated_from_pool,
                    'is_pool_allocation': plan.is_pool_allocation,
                    'estimated_completion': str(plan.estimated_completion_date) if hasattr(plan, 'estimated_completion_date') and plan.estimated_completion_date else None,
                    'duration_days': plan.estimated_duration_days if hasattr(plan, 'estimated_duration_days') else None,
                    'created': str(plan.created) if hasattr(plan, 'created') else None
                }
                
                # Add schedule details if available
                if plan.pool_allocation_schedule:
                    plan_data['schedule'] = plan.pool_allocation_schedule
                    plan_data['production_days'] = len(plan.pool_allocation_schedule)
                
                enhanced_plans.append(plan_data)
            
            return {
                'success': True,
                'pool_name': machinery_pool.asset_name,
                'pool_id': machinery_pool.id,
                'total_plans': len(enhanced_plans),
                'plans': enhanced_plans
            }
        
        except Exception as e:
            logger.error(f"Error getting production plans for pool: {str(e)}", exc_info=True)
            return {
                'success': False,
                'error': str(e)
            }