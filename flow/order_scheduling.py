"""
Order Scheduling Integration
Connects order management with production scheduling
"""

from django.db import transaction
from django.utils import timezone
from spout.scheduling import ProductionScheduler
from spout.models import Production_Plan, Machinery_Product_Mapping
from .models import Orders
import logging

logger = logging.getLogger(__name__)


class OrderProductionIntegration:
    """
    Handles automatic production planning when orders are created/updated
    """
    
    def __init__(self, user):
        self.user = user
        self.scheduler = ProductionScheduler(user)
    
    def schedule_order_for_production(self, order, buffer_days=2):
        """
        Schedule production for a single order
        
        Args:
            order: Order object
            buffer_days: Days to add after production completion for delivery (default: 2)
        
        Returns: dict with scheduling results including delivery_date
        """
        try:
            # Validate order has product master
            if not order.inv_item:
                logger.warning(f"Order {order.id} has no inventory item mapped")
                return {
                    'success': False,
                    'error': 'Order must have an inventory item mapped',
                    'order_id': order.id
                }
            
            # Check if machinery mapping exists for this product
            mapping_exists = Machinery_Product_Mapping.objects.filter(
                user=self.user,
                inv_item=order.inv_item,
                is_active=True
            ).exists()
            
            if not mapping_exists:
                logger.warning(
                    f"No machinery mapping found for item {order.inv_item.item_name} "
                    f"in order {order.id}"
                )
                return {
                    'success': False,
                    'error': f'No machinery mapping found for {order.inv_item.item_name}. Please create machinery mapping first.',
                    'order_id': order.id
                }
            
            # Check if production plan already exists for this order
            existing_plan = Production_Plan.objects.filter(
                user=self.user,
                inv_item=order.inv_item,
                capacity=order.order_quantity,
                action__in=['Pending', 'In Progress']
            ).first()
            
            if existing_plan:
                logger.info(f"Production plan already exists for order {order.id}: {existing_plan.plan_name}")
                return {
                    'success': False,
                    'error': f'Production plan already exists: {existing_plan.plan_name}',
                    'order_id': order.id,
                    'existing_plan_id': existing_plan.plan_id
                }
            
            # Perform auto-scheduling
            result = self.scheduler.auto_schedule_production(order, buffer_days=buffer_days)
            
            if result['success']:
                production_plan = result['production_plan']
                
                logger.info(
                    f"Production scheduled successfully for order {order.id} ({order.order_name}): "
                    f"Plan ID: {production_plan.plan_id}, "
                    f"Machine: {result['scheduled_machine'].asset_name}, "
                    f"Start: {result['start_date']}, "
                    f"Completion: {result['completion_date']}, "
                    f"Delivery: {result['delivery_date']}"
                )
                
                return {
                    'success': True,
                    'message': f'Production scheduled successfully for {order.order_name}',
                    'order_id': order.id,
                    'production_plan_id': production_plan.plan_id,
                    'scheduled_machine': result['scheduled_machine'].asset_name,
                    'start_date': result['start_date'],
                    'completion_date': result['completion_date'],
                    'delivery_date': result['delivery_date'],  # NEW: Include delivery date
                    'batch_info': result['batch_info']
                }
            else:
                logger.error(f"Failed to schedule order {order.id}: {result.get('error')}")
                return {
                    'success': False,
                    'error': result.get('error', 'Unknown scheduling error'),
                    'order_id': order.id
                }
        
        except Exception as e:
            logger.error(f"Error scheduling order {order.id}: {str(e)}", exc_info=True)
            return {
                'success': False,
                'error': f'Scheduling error: {str(e)}',
                'order_id': order.id
            }
    
    def bulk_schedule_orders(self, orders_queryset, buffer_days=2):
        """
        Schedule production for multiple orders
        
        Args:
            orders_queryset: QuerySet of orders to schedule
            buffer_days: Days to add after production completion for delivery (default: 2)
        
        Returns: dict with results for each order
        """
        results = {
            'successful': [],
            'failed': [],
            'total': orders_queryset.count()
        }
        
        logger.info(f"Starting bulk scheduling for {results['total']} orders")
        
        for order in orders_queryset:
            try:
                result = self.schedule_order_for_production(order, buffer_days=buffer_days)
                
                if result['success']:
                    results['successful'].append(result)
                else:
                    results['failed'].append(result)
            
            except Exception as e:
                logger.error(f"Error processing order {order.id} in bulk schedule: {str(e)}", exc_info=True)
                results['failed'].append({
                    'success': False,
                    'error': str(e),
                    'order_id': order.id
                })
        
        logger.info(
            f"Bulk scheduling complete: {len(results['successful'])} successful, "
            f"{len(results['failed'])} failed out of {results['total']} total"
        )
        
        return results
    
    def get_order_production_status(self, order):
        """
        Get production status for an order
        
        Returns: dict with production information
        """
        try:
            if not order.inv_item:
                return {
                    'has_production': False,
                    'reason': 'No inventory item mapped'
                }
            
            # Find production plans for this order
            production_plans = Production_Plan.objects.filter(
                user=self.user,
                inv_item=order.inv_item,
                capacity=order.order_quantity
            ).order_by('-created')
            
            if not production_plans.exists():
                return {
                    'has_production': False,
                    'reason': 'No production plan created',
                    'can_schedule': True
                }
            
            latest_plan = production_plans.first()
            
            return {
                'has_production': True,
                'production_plan_id': latest_plan.plan_id,
                'plan_name': latest_plan.plan_name,
                'status': latest_plan.action,
                'scheduled_date': latest_plan.date,
                'capacity': latest_plan.capacity,
                'can_schedule': latest_plan.action in ['Completed', 'Cancelled']
            }
        
        except Exception as e:
            logger.error(f"Error getting production status for order {order.id}: {str(e)}", exc_info=True)
            return {
                'has_production': False,
                'error': str(e)
            }
    
    def update_order_delivery_date(self, order, delivery_date):
        """
        Update order's delivery date based on production schedule
        
        Args:
            order: Order object
            delivery_date: New delivery date
        
        Returns: bool indicating success
        """
        try:
            order.delivery_date = delivery_date
            order.save(update_fields=['delivery_date'])
            logger.info(f"Updated delivery date for order {order.id} to {delivery_date}")
            return True
        except Exception as e:
            logger.error(f"Error updating delivery date for order {order.id}: {str(e)}", exc_info=True)
            return False


def auto_schedule_order(order, user, buffer_days=2, update_delivery_date=True):
    """
    Convenience function to auto-schedule a single order
    
    Args:
        order: Order object to schedule
        user: User object
        buffer_days: Days to add after production completion for delivery (default: 2)
        update_delivery_date: Whether to update the order's delivery_date field (default: True)
    
    Returns: dict with scheduling results
    """
    try:
        integration = OrderProductionIntegration(user)
        result = integration.schedule_order_for_production(order, buffer_days=buffer_days)
        
        # Optionally update the order's delivery date with the calculated one
        if result['success'] and update_delivery_date and 'delivery_date' in result:
            integration.update_order_delivery_date(order, result['delivery_date'])
        
        return result
    
    except Exception as e:
        logger.error(f"Auto-schedule failed for order {order.id}: {str(e)}", exc_info=True)
        return {
            'success': False,
            'error': f'Auto-schedule failed: {str(e)}'
        }