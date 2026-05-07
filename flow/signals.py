"""
Signal Handlers for Production Indent System
Handles automatic indent expiry and stock commitment updates
"""

from django.db.models.signals import post_save, pre_save
from django.dispatch import receiver
from spout.models import Production_Plan
from .models import Production_Indent, Stock_Commitment
import logging

logger = logging.getLogger(__name__)


@receiver(post_save, sender=Production_Plan)
def handle_production_plan_completion(sender, instance, created, **kwargs):
    """
    When a production plan is marked as 'Completed', automatically:
    1. Expire the linked indent
    2. Release or mark stock commitments as consumed
    
    Args:
        sender: Production_Plan model
        instance: Production_Plan instance that was saved
        created: Boolean indicating if this is a new instance
        kwargs: Additional arguments
    """
    # Only process if plan was just completed (not newly created)
    if created:
        return
    
    # Check if production plan is completed
    if instance.action != 'Completed':
        return
    
    try:
        # Find linked indent
        indent = Production_Indent.objects.filter(
            production_plan=instance,
            is_expired=False
        ).first()
        
        if not indent:
            logger.debug(f"No active indent found for production plan {instance.plan_id}")
            return
        
        # Expire the indent
        logger.info(f"🏁 Production plan {instance.plan_id} completed. Expiring indent {indent.indent_code}...")
        
        success = indent.check_and_expire()
        
        if success:
            logger.info(f"✅ Indent {indent.indent_code} expired successfully")
            
            # Update stock commitments
            commitments = Stock_Commitment.objects.filter(
                production_plan=instance,
                status='Active'
            )
            
            if commitments.exists():
                logger.info(f"📝 Updating {commitments.count()} stock commitment(s)...")
                
                for commitment in commitments:
                    commitment.status = 'Consumed'
                    commitment.released_at = instance.updated
                    commitment.notes = f"Stock consumed in production plan {instance.plan_id}"
                    commitment.save(update_fields=['status', 'released_at', 'notes'])
                
                logger.info(f"✅ Stock commitments updated to 'Consumed'")
        else:
            logger.warning(f"⚠️ Failed to expire indent {indent.indent_code}")
    
    except Exception as e:
        logger.error(
            f"Error handling production plan completion for {instance.plan_id}: {str(e)}",
            exc_info=True
        )


@receiver(post_save, sender=Production_Plan)
def handle_production_plan_cancellation(sender, instance, created, **kwargs):
    """
    When a production plan is cancelled, release stock commitments.
    
    Args:
        sender: Production_Plan model
        instance: Production_Plan instance that was saved
        created: Boolean indicating if this is a new instance
        kwargs: Additional arguments
    """
    # Only process if plan was cancelled (not newly created)
    if created:
        return
    
    # Check if production plan is cancelled
    if instance.action != 'Cancelled':
        return
    
    try:
        # Find linked indent
        indent = Production_Indent.objects.filter(
            production_plan=instance,
            is_expired=False
        ).first()
        
        if indent:
            logger.info(f"❌ Production plan {instance.plan_id} cancelled. Updating indent {indent.indent_code}...")
            
            # Update indent status
            indent.status = 'Cancelled'
            indent.notes = (indent.notes or '') + f"\n[AUTO] Cancelled because production plan {instance.plan_id} was cancelled."
            indent.save(update_fields=['status', 'notes', 'updated'])
            
            logger.info(f"✅ Indent {indent.indent_code} marked as cancelled")
        
        # Release stock commitments
        commitments = Stock_Commitment.objects.filter(
            production_plan=instance,
            status='Active'
        )
        
        if commitments.exists():
            logger.info(f"🔓 Releasing {commitments.count()} stock commitment(s)...")
            
            for commitment in commitments:
                commitment.release()
            
            logger.info(f"✅ Stock commitments released")
    
    except Exception as e:
        logger.error(
            f"Error handling production plan cancellation for {instance.plan_id}: {str(e)}",
            exc_info=True
        )


# ── Agent: re-trigger blocked production when stock arrives ───────────────────

@receiver(post_save, sender='flow.Inv_item_batches')
def check_blocked_production_on_stock_receive(sender, instance, created, **kwargs):
    """
    When a new Inv_item_batches record is created (new stock received), look for
    Production_Plans that are blocked on procurement waiting for this item.

    If all blocking shortages are now resolved, re-trigger the Production Agent
    (or mark for manual scheduling if agent is disabled).

    This is the event loop that was previously missing: blocked production never
    resumed automatically when stock arrived.
    """
    if not created:
        return

    try:
        from spout.models import Production_Plan

        inv_item = instance.inv_item
        inv_item_id_str = str(inv_item.pk)

        # Load all unscheduled plans blocked on procurement
        blocked_plans = Production_Plan.objects.filter(
            is_scheduled=False,
            scheduling_metadata__blocked_on='procurement',
        )

        # Filter in Python (JSONField contains-list query is not portable across DB engines)
        blocked_for_item = [
            p for p in blocked_plans
            if inv_item_id_str in (p.scheduling_metadata or {}).get('blocked_items', [])
        ]

        if not blocked_for_item:
            return

        logger.info(
            f"[stock_receive_signal] Stock arrived: {inv_item.item_name}. "
            f"Re-evaluating {len(blocked_for_item)} blocked plan(s)."
        )

        for plan in blocked_for_item:
            _retry_blocked_plan(plan, inv_item)

    except Exception as e:
        logger.error(f"[check_blocked_production_on_stock_receive] Error: {e}", exc_info=True)


def _retry_blocked_plan(plan, arrived_item):
    """
    Re-check material availability. If all items are now in stock, re-run scheduling.
    """
    try:
        from flow.models import Orders
        from core.models import AgentSettings
        from flow.material_checker import MaterialAvailabilityChecker

        metadata = plan.scheduling_metadata or {}
        order_id = metadata.get('order_id')
        if not order_id:
            return

        try:
            order = Orders.objects.select_related('inv_item').get(pk=order_id)
        except Orders.DoesNotExist:
            logger.warning(f"[_retry_blocked_plan] Order {order_id} not found for plan={plan.pk}")
            return

        user = plan.user
        if not order.inv_item:
            return

        # Re-check full material availability
        checker = MaterialAvailabilityChecker(user)
        avail_result = checker.check_material_availability_for_product(
            order.inv_item, order.order_quantity
        )

        still_short = False
        if isinstance(avail_result, dict):
            materials = avail_result.get('materials', avail_result.get('items', []))
            for mat in materials:
                available = float(mat.get('available_qty', mat.get('available', 0)))
                required = float(mat.get('required_qty', mat.get('required', 0)))
                if available < required:
                    still_short = True
                    break

        if still_short:
            logger.info(
                f"[_retry_blocked_plan] plan={plan.pk} order={order.order_code}: "
                f"still waiting on other materials."
            )
            return

        logger.info(
            f"[_retry_blocked_plan] plan={plan.pk} order={order.order_code}: "
            f"all materials in stock — re-triggering scheduling."
        )

        # Delete the old blocked plan and re-run the deterministic scheduler.
        plan.delete()

        from spout.advanced_scheduler import schedule_order_for_production
        result = schedule_order_for_production(order, user)

        logger.info(
            f"[_retry_blocked_plan] Re-trigger for order={order.order_code}: "
            f"success={result.get('success')} plan_id={result.get('production_plan_id')}"
        )

    except Exception as e:
        logger.error(f"[_retry_blocked_plan] plan={plan.pk} error={e}", exc_info=True)