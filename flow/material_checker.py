"""
Advanced Production Scheduling Engine - Step 1: Material Availability Checker
File: Flow/material_checker.py
"""

from django.db.models import Sum, Q
from django.utils import timezone
from decimal import Decimal
from .models import Inv_Item, Inv_item_batches, Master_requirements
from spout.models import Production_Plan, Planning_WF
import logging

logger = logging.getLogger(__name__)


class MaterialAvailabilityChecker:
    """
    Checks material availability for production planning
    Handles both raw materials and semi-finished goods
    """
    
    def __init__(self, user):
        self.user = user
        self.scheduled_plans_in_session = []  # ← ADD THIS LINE
    
    def add_scheduled_plan(self, inv_item, quantity):
        """
        Add a plan to the session tracking
        
        Args:
            inv_item: Inv_Item that was scheduled
            quantity: Quantity scheduled
        """
        self.scheduled_plans_in_session.append({
            'inv_item': inv_item,
            'quantity': quantity
        })
        logger.info(f"Added {inv_item.item_name} (qty={quantity}) to session tracking")
    
    def get_total_available_stock(self, inv_item):
        """
        Calculate total available stock (opening stock + batch stock)
        
        Args:
            inv_item: Inv_Item object
        
        Returns:
            Decimal: Total available quantity
        """
        try:
            # Get opening stock
            opening_stock = inv_item.current_stock or Decimal('0')
            
            # Get batch stock
            batch_stock = Inv_item_batches.objects.filter(
                inv_item=inv_item
            ).aggregate(
                total_batch_stock=Sum('quantity')
            )['total_batch_stock'] or Decimal('0')
            
            total_stock = opening_stock + batch_stock
            
            logger.debug(
                f"Stock for {inv_item.item_name}: "
                f"Opening={opening_stock}, Batch={batch_stock}, Total={total_stock}"
            )
            
            return total_stock
        
        except Exception as e:
            logger.error(f"Error calculating stock for {inv_item.item_name}: {str(e)}")
            return Decimal('0')
    
    # File: Flow/material_checker.py (UPDATE existing method)

    def get_committed_stock(self, inv_item):
        """
        Calculate stock committed to other pending/in-progress orders.
        NOW USES Stock_Commitment table for accurate tracking.
        
        Args:
            inv_item: Inv_Item object
        
        Returns:
            Decimal: Total committed quantity
        """
        try:
            from .models import Stock_Commitment  # Import here to avoid circular dependency
            
            # Get all active commitments for this item
            total_committed = Stock_Commitment.objects.filter(
                inv_item=inv_item,
                status='Active'  # Only count active commitments
            ).aggregate(
                total=Sum('committed_quantity')
            )['total'] or Decimal('0')
            
            logger.info(
                f"Committed stock for {inv_item.item_name}: {total_committed} "
                f"(from Stock_Commitment table)"
            )
            
            return total_committed
        
        except Exception as e:
            logger.error(f"Error getting committed stock: {str(e)}", exc_info=True)
            return Decimal('0')
    
    def get_in_production_quantity(self, inv_item):
        """
        Calculate quantity of semi-finished goods currently in production
        Uses the semi_finished_prod_master mapping (NO name matching!)
        Includes plans scheduled in this session
        
        Args:
            inv_item: Inv_Item object (should be semi-finished good)
        
        Returns:
            Decimal: Quantity in production
        """
        try:
            if inv_item.item_type != 'Semi-Finished Goods':
                return Decimal('0')
            
            # Semi-finished inventory item itself is the producible parent.
            planned_item = inv_item
            
            # Get all pending/in-progress production plans from DATABASE
            in_production_db = Production_Plan.objects.filter(
                user=self.user,
                inv_item=planned_item,
                action__in=['Pending', 'In Progress']
            ).aggregate(
                total_capacity=Sum('capacity')
            )['total_capacity'] or Decimal('0')
            
            # Add quantities from plans scheduled in THIS SESSION
            session_quantity = Decimal('0')
            for plan in self.scheduled_plans_in_session:
                if plan['inv_item'].id == planned_item.id:
                    session_quantity += plan['quantity']
                    logger.debug(f"Found session plan for {inv_item.item_name}: +{plan['quantity']}")
            
            total_in_production = in_production_db + session_quantity
            
            logger.info(
                f"In-production for {inv_item.item_name}: "
                f"DB={in_production_db}, Session={session_quantity}, Total={total_in_production}"
            )
            
            return total_in_production
        
        except Exception as e:
            logger.error(f"Error calculating in-production quantity: {str(e)}", exc_info=True)
            return Decimal('0')
    

    def deduplicate_materials(self, materials_list):
        """
        Remove duplicate materials from the list
        If a material appears multiple times (e.g., mapped in BOM and as semi_finished_prod_master),
        sum the quantities to avoid double production
        
        Args:
            materials_list: List of material info dicts
        
        Returns:
            List of deduplicated materials with summed quantities
        """
        try:
            deduplicated = {}
            
            for material in materials_list:
                # Use inventory item ID as the unique key
                material_id = material['material'].id
                
                if material_id in deduplicated:
                    # Material already exists - sum the quantities
                    logger.info(
                        f"Deduplicating {material['material_name']}: "
                        f"Adding {material['required_qty']} to existing {deduplicated[material_id]['required_qty']}"
                    )
                    
                    deduplicated[material_id]['required_qty'] += material['required_qty']
                    deduplicated[material_id]['shortage_qty'] += material['shortage_qty']
                    
                    # Recalculate if sufficient after combining
                    deduplicated[material_id]['is_sufficient'] = (
                        deduplicated[material_id]['total_usable_qty'] >= deduplicated[material_id]['required_qty']
                    )
                    
                    logger.info(
                        f"  Combined: Required={deduplicated[material_id]['required_qty']}, "
                        f"Shortage={deduplicated[material_id]['shortage_qty']}"
                    )
                else:
                    # First occurrence of this material
                    deduplicated[material_id] = material.copy()
            
            deduplicated_list = list(deduplicated.values())
            
            logger.info(
                f"Deduplication: {len(materials_list)} materials → {len(deduplicated_list)} unique materials"
            )
            
            return deduplicated_list
        
        except Exception as e:
            logger.error(f"Error deduplicating materials: {str(e)}", exc_info=True)
            # Return original list if deduplication fails
            return materials_list


    def check_material_availability_for_stage(self, prod_wf_stage, required_output_quantity, include_global=False):
        """
        Check if all materials required for a specific production stage are available
        
        Args:
            prod_wf_stage: Production_WF object (stage)
            required_output_quantity: Required output quantity for the finished product
        
        Returns:
            dict: Material availability details
        """
        try:
            result = {
                'all_available': True,
                'materials': [],
                'missing_materials': [],
                'insufficient_materials': []
            }
            
            # Item-first lookup: stage-specific requirements by inv_item parent.
            stage_requirements = Master_requirements.objects.filter(
                user=self.user,
                production_stage=prod_wf_stage,
                is_active=True
            ).filter(
                Q(parent_item=prod_wf_stage.inv_item) |
                Q(prod_master=prod_wf_stage.prod_master)
            ).select_related('inv_item')

            # Include global (non-stage) requirements once at product level (typically for setup/common inputs).
            if include_global:
                global_requirements = Master_requirements.objects.filter(
                    user=self.user,
                    production_stage__isnull=True,
                    is_active=True
                ).filter(
                    Q(parent_item=prod_wf_stage.inv_item) |
                    Q(prod_master=prod_wf_stage.prod_master)
                ).select_related('inv_item')
                stage_requirements = (stage_requirements | global_requirements).distinct()

            # Fallback: if stage-specific requirements are missing, use item-level/global requirements.
            # This keeps item-first workflows working when BOM rows are not stage-tagged yet.
            if not stage_requirements.exists():
                stage_requirements = Master_requirements.objects.filter(
                    user=self.user,
                    production_stage__isnull=True,
                    is_active=True
                ).filter(
                    Q(parent_item=prod_wf_stage.inv_item) |
                    Q(prod_master=prod_wf_stage.prod_master)
                ).select_related('inv_item')
            
            if not stage_requirements.exists():
                logger.warning(
                    f"No material requirements defined for stage {prod_wf_stage.pwf_step}"
                )
                return result
            
            for req in stage_requirements:
                if not req.inv_item:
                    logger.warning(f"Requirement {req.req_name} has no inventory item mapped")
                    result['missing_materials'].append({
                        'requirement_name': req.req_name,
                        'reason': 'No inventory item mapped'
                    })
                    result['all_available'] = False
                    continue
                
                inv_item = req.inv_item
                
                # Keep BOM scaling aligned with production/order logic.
                if req.standard_output and req.standard_output > 0:
                    required_qty = (required_output_quantity / req.standard_output) * req.req_quantity
                elif req.consumption_type == 'FIXED':
                    required_qty = req.req_quantity
                elif req.rule_capacity and req.rule_capacity > 0:
                    required_qty = (req.req_quantity / req.rule_capacity) * required_output_quantity
                else:
                    required_qty = req.req_quantity * required_output_quantity
                
                # Get available stock
                available_stock = self.get_total_available_stock(inv_item)
                
                # Get committed stock
                committed_stock = self.get_committed_stock(inv_item)
                
                # Calculate free stock
                free_stock = available_stock - committed_stock
                
                # ========== CRITICAL FIX #3: Do NOT count in_production_qty as usable ==========
                # The in_production_qty represents production ALREADY COMMITTED to other orders
                # We should only count actual FREE stock, not production that's already spoken for
                
                # For semi-finished goods, track in-production for visibility
                in_production_qty = Decimal('0')
                if inv_item.item_type == 'Semi-Finished Goods':
                    in_production_qty = self.get_in_production_quantity(inv_item)
                
                # Total usable quantity = ONLY free stock (not in_production)
                # in_production is just for logging/visibility
                total_usable = free_stock
                
                # Check if sufficient based on FREE stock only
                is_sufficient = total_usable >= required_qty
                shortage = max(Decimal('0'), required_qty - total_usable)
                
                # Log semi-finished in-production status
                if in_production_qty > 0:
                    logger.info(
                        f"  {inv_item.item_name}: {in_production_qty} in production "
                        f"(committed to other orders, not counted as available)"
                    )
                
                material_info = {
                    'material': inv_item,
                    'material_name': inv_item.item_name,
                    'material_type': inv_item.item_type,
                    'required_qty': required_qty,
                    'available_stock': available_stock,
                    'committed_stock': committed_stock,
                    'free_stock': free_stock,
                    'in_production_qty': in_production_qty,
                    'total_usable_qty': total_usable,
                    'is_sufficient': is_sufficient,
                    'shortage_qty': shortage,
                    'unit': req.unit,
                    'consumption_type': req.consumption_type
                }
                
                result['materials'].append(material_info)
                
                if not is_sufficient:
                    result['all_available'] = False
                    result['insufficient_materials'].append(material_info)
                    
                    logger.warning(
                        f"Insufficient material: {inv_item.item_name}. "
                        f"Required: {required_qty}, Available: {total_usable}, "
                        f"Shortage: {shortage}"
                    )
            
            logger.info(
                f"Material check for stage {prod_wf_stage.pwf_step}: "
                f"All available = {result['all_available']}"
            )
            
            return result
        
        except Exception as e:
            logger.error(f"Error checking material availability: {str(e)}", exc_info=True)
            return {
                'all_available': False,
                'materials': [],
                'missing_materials': [],
                'insufficient_materials': [],
                'error': str(e)
            }
    
    def check_material_availability_for_product(self, inv_item, required_quantity):
        """
        Check material availability for all stages of a product
        NOW WITH DEDUPLICATION to handle materials appearing in multiple stages
        
        Args:
            inv_item: Inv_Item object
            required_quantity: Required output quantity
        
        Returns:
            dict: Aggregated material availability across all stages
        """
        try:
            from spout.models import Production_WF
            
            # Get all workflow stages for this product
            stages = Production_WF.objects.filter(
                user=self.user,
                inv_item=inv_item
            ).order_by('pwf_step_number')
            
            overall_result = {
                'all_stages_ready': True,
                'stages': [],
                'all_materials': [],
                'insufficient_materials': []
            }
            
            for idx, stage in enumerate(stages):
                stage_result = self.check_material_availability_for_stage(
                    stage, 
                    required_quantity,
                    include_global=(idx == 0)
                )
                
                stage_info = {
                    'stage': stage,
                    'stage_name': stage.pwf_step,
                    'stage_number': stage.pwf_step_number,
                    'all_available': stage_result['all_available'],
                    'materials': stage_result['materials'],
                    'insufficient_materials': stage_result['insufficient_materials']
                }
                
                overall_result['stages'].append(stage_info)
                overall_result['all_materials'].extend(stage_result['materials'])
                overall_result['insufficient_materials'].extend(stage_result['insufficient_materials'])
                
                if not stage_result['all_available']:
                    overall_result['all_stages_ready'] = False
            
            # CRITICAL: Deduplicate materials before returning
            # This prevents double-counting when the same material appears in multiple stages
            # or is referenced both in BOM and as semi_finished_prod_master
            logger.info(f"Deduplicating materials for {inv_item.item_name}")
            
            overall_result['all_materials'] = self.deduplicate_materials(
                overall_result['all_materials']
            )
            
            overall_result['insufficient_materials'] = self.deduplicate_materials(
                overall_result['insufficient_materials']
            )
            
            # Re-check if all stages are ready after deduplication
            # (some shortages might have been resolved by combining quantities)
            overall_result['all_stages_ready'] = all(
                m['is_sufficient'] for m in overall_result['all_materials']
            )
            
            logger.info(
                f"Final result for {inv_item.item_name}: "
                f"{len(overall_result['all_materials'])} unique materials, "
                f"{len(overall_result['insufficient_materials'])} insufficient, "
                f"All ready: {overall_result['all_stages_ready']}"
            )
            
            return overall_result
        
        except Exception as e:
            logger.error(f"Error checking product material availability: {str(e)}", exc_info=True)
            return {
                'all_stages_ready': False,
                'stages': [],
                'all_materials': [],
                'insufficient_materials': [],
                'error': str(e)
            }