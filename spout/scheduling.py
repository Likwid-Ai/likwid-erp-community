"""
Production Scheduling Engine
Handles automatic production planning based on machinery availability and FIFO logic
"""

from django.db.models import Sum, Q
from django.utils import timezone
from datetime import datetime, timedelta
from decimal import Decimal
from .models import (
    Machinery_Product_Mapping, Production_Plan, Planning_WF, 
    Machinery, Assign_Resources
)
from flow.models import Orders, Product_Master, Inv_Item
import logging

logger = logging.getLogger(__name__)


def _item_filter(item_obj):
    """Return ORM filter kwargs based on whether item_obj is Inv_Item or Product_Master."""
    if isinstance(item_obj, Inv_Item):
        return {'inv_item': item_obj}
    return {'prod_master': item_obj}


def _item_name(item_obj):
    if isinstance(item_obj, Inv_Item):
        return item_obj.item_name
    return getattr(item_obj, 'prod_master_name', 'N/A')


class ProductionScheduler:
    """
    Main class for production scheduling automation
    """
    
    def __init__(self, user):
        self.user = user
    
    def get_machine_availability(self, machinery, from_date=None):
        """
        Calculate when a machine will be available based on existing production plans
        Returns: (available_date, current_load_hours)
        """
        try:
            if from_date is None:
                from_date = timezone.now().date()
            
            # Get all pending and in-progress production plans using this machine
            assigned_resources = Assign_Resources.objects.filter(
                user=self.user,
                mach=machinery,
                prod_plan__action__in=['Pending', 'In Progress'],
                prod_plan__date__gte=from_date
            ).select_related('prod_plan').order_by('prod_plan__date')
            
            if not assigned_resources.exists():
                # Machine is available immediately
                return from_date, 0
            
            # Calculate total hours needed for all queued jobs
            total_hours_needed = Decimal('0')
            latest_completion_date = from_date
            
            for resource in assigned_resources:
                prod_plan = resource.prod_plan
                
                # Get machinery mapping for this product
                try:
                    mapping = Machinery_Product_Mapping.objects.get(
                        user=self.user,
                        **_item_filter(prod_plan.inv_item or prod_plan.prod_master),
                        machinery=machinery,
                        is_active=True
                    )
                    
                    if not mapping.output_per_day or mapping.output_per_day <= 0:
                        logger.warning(f"No daily output rate for mapping {mapping.id}, skipping")
                        continue

                    # Use the new calculate_production_days method
                    production_calc = mapping.calculate_production_days(prod_plan.capacity)

                    if 'error' in production_calc:
                        logger.warning(f"Error calculating production for plan {prod_plan.plan_id}: {production_calc['error']}")
                        continue

                    # Get calculated values
                    working_hours = production_calc['working_hours_per_day']
                    total_hours = (production_calc['efficiency_adjusted_days'] + production_calc['setup_days']) * working_hours

                    total_hours_needed += total_hours
                
                except Machinery_Product_Mapping.DoesNotExist:
                    # If no mapping exists, skip this production plan
                    logger.warning(f"No machinery mapping found for production plan {prod_plan.plan_id}")
                    continue
                except Exception as e:
                    logger.error(f"Error processing production plan {prod_plan.plan_id}: {str(e)}")
                    continue
            
            default_working_hours = Decimal('8')

            days_needed = int(total_hours_needed / default_working_hours)
            if total_hours_needed % default_working_hours > 0:
                days_needed += 1  # Round up partial days

            # Calculate available date
            available_date = from_date + timedelta(days=days_needed)

            logger.debug(
                f"Machine {machinery.asset_name} availability: "
                f"{total_hours_needed} hours = {days_needed} days, "
                f"available from {available_date}"
            )
            
            return available_date, float(total_hours_needed)
        
        except Exception as e:
            logger.error(f"Error calculating machine availability: {str(e)}")
            return from_date, 0
    
    def find_best_machine_for_product(self, prod_master, required_capacity, required_date):
        """
        Find the best available machine for a product based on:
        1. Earliest availability
        2. Highest efficiency
        3. Adequate capacity
        
        Returns: (best_machine, estimated_start_date, estimated_completion_date)
        """
        try:
            # Get all machinery mappings for this product
            mappings = Machinery_Product_Mapping.objects.filter(
                user=self.user,
                **_item_filter(prod_master),
                is_active=True
            ).select_related('machinery').order_by('-efficiency_percentage')
            
            if not mappings.exists():
                return None, None, None
            
            best_option = None
            earliest_completion = None
            
            for mapping in mappings:
                # Calculate when this machine will be available
                available_date, current_load = self.get_machine_availability(
                    mapping.machinery, 
                    required_date
                )
                
                if not mapping.output_per_day or mapping.output_per_day <= 0:
                    continue  # Skip this machine if no daily output rate

                # Use the new calculate_production_days method
                production_calc = mapping.calculate_production_days(required_capacity)

                if 'error' in production_calc:
                    continue  # Skip this machine if calculation fails

                # Get calculated values
                total_days = production_calc['total_days']
                working_hours = production_calc['working_hours_per_day']

                # Calculate total hours (for backward compatibility)
                hours_needed = (production_calc['efficiency_adjusted_days'] + production_calc['setup_days']) * working_hours
                
                # Calculate completion date
                days_to_complete = int(hours_needed / Decimal('8'))
                if hours_needed % Decimal('8') > 0:
                    days_to_complete += 1
                
                completion_date = available_date + timedelta(days=days_to_complete)
                
                # Check if this is the best option so far
                if earliest_completion is None or completion_date < earliest_completion:
                    earliest_completion = completion_date
                    best_option = {
                        'machine': mapping.machinery,
                        'mapping': mapping,
                        'start_date': available_date,
                        'completion_date': completion_date,
                        'hours_needed': float(hours_needed)
                    }
            
            if best_option:
                return (
                    best_option['machine'],
                    best_option['start_date'],
                    best_option['completion_date']
                )
            
            return None, None, None
        
        except Exception as e:
            logger.error(f"Error finding best machine: {str(e)}")
            return None, None, None
    
    def check_batch_opportunity(self, prod_master, required_capacity, target_date, tolerance_days=3):
        """
        Check if there are similar pending orders that can be batched together
        
        Args:
            prod_master: Product master to check
            required_capacity: Required production capacity
            target_date: Target production date
            tolerance_days: Days before/after target_date to look for similar orders
        
        Returns: List of similar orders that can be batched
        """
        try:
            start_date = target_date - timedelta(days=tolerance_days)
            end_date = target_date + timedelta(days=tolerance_days)
            
            # Find pending production plans for the same product within date range
            similar_plans = Production_Plan.objects.filter(
                user=self.user,
                **_item_filter(prod_master),
                action='Pending',
                date__range=[start_date, end_date]
            ).exclude(
                capacity=required_capacity  # Exclude exact match to avoid duplicates
            )
            
            batch_opportunities = []
            total_capacity = float(required_capacity)

            for plan in similar_plans:
                total_capacity += float(plan.capacity)
                batch_opportunities.append({
                    'plan_id': str(plan.plan_id),
                    'plan_name': plan.plan_name,
                    'capacity': float(plan.capacity),
                    'date': plan.date.isoformat() if plan.date else None,
                })
            
            if batch_opportunities:
                return {
                    'can_batch': True,
                    'plans': batch_opportunities,
                    'total_capacity': total_capacity,
                    'efficiency_gain': len(batch_opportunities)  # Number of setup times saved
                }
            
            return {'can_batch': False, 'plans': [], 'total_capacity': required_capacity}
        
        except Exception as e:
            logger.error(f"Error checking batch opportunities: {str(e)}")
            return {'can_batch': False, 'plans': [], 'total_capacity': required_capacity}
    
    def auto_schedule_production(self, order, buffer_days=2):
        """
        Automatically schedule production when an order is created/mapped to prod_master
        
        Args:
            order: Order object
            buffer_days: Number of days to add after production completion for delivery (default: 2)
        
        Returns: Dictionary with scheduling results including realistic delivery date
        """
        try:
            if not order.prod_master and not order.inv_item:
                return {
                    'success': False,
                    'error': 'Order has no product master mapped'
                }

            item = order.inv_item or order.prod_master
            required_capacity = order.order_quantity

            # CRITICAL: Always check machine availability from TODAY, not from delivery date
            current_date = timezone.now().date()

            # Find best machine for this product
            best_machine, start_date, completion_date = self.find_best_machine_for_product(
                item,
                required_capacity,
                current_date  # Always start checking from today
            )

            if not best_machine:
                return {
                    'success': False,
                    'error': f'No machinery mapping found for {_item_name(item)}'
                }

            # Check if we can batch with other orders
            batch_info = self.check_batch_opportunity(
                item,
                required_capacity,
                start_date
            )

            # Calculate realistic delivery date (completion + buffer)
            delivery_date = completion_date + timedelta(days=buffer_days)

            # Create production plan
            production_plan = Production_Plan.objects.create(
                user=self.user,
                prod_master=order.prod_master,
                inv_item=order.inv_item,
                capacity=required_capacity,
                unit=order.inv_item.unit if hasattr(order, 'inv_item') else 'No',
                date=start_date,
                action='Pending',
                prod_type='Made-to-Order'
            )
            
            logger.info(
                f"Production scheduled for order {order.id}: "
                f"Start: {start_date}, Complete: {completion_date}, Delivery: {delivery_date}"
            )
            
            return {
                'success': True,
                'production_plan': production_plan,
                'scheduled_machine': best_machine,
                'start_date': start_date,
                'completion_date': completion_date,
                'delivery_date': delivery_date,  # NEW: Calculated delivery date
                'batch_info': batch_info
            }
        
        except Exception as e:
            logger.error(f"Error in auto_schedule_production: {str(e)}")
            return {
                'success': False,
                'error': str(e)
            }