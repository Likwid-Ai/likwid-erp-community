"""
Advanced Production Scheduling Engine - Step 2: Semi-Finished Goods Planner
WITH INDENT INTEGRATION
File: Flow/semi_finished_planner.py
"""

from django.db import transaction, IntegrityError
from django.utils import timezone
from datetime import datetime, timedelta
from decimal import Decimal
from spout.models import (
    Production_Plan, Planning_WF, Machinery_Product_Mapping, 
    Production_WF, Dist_plan
)
from flow.models import Product_Master, Inv_Item, Master_requirements
from flow.material_checker import MaterialAvailabilityChecker
from spout.stage_scheduler import SequentialStageScheduler  # ✅ NEW
import logging

logger = logging.getLogger(__name__)


class SemiFinishedPlanner:
    """
    Plans production for semi-finished goods (Made-to-Stock)
    Creates production plans when semi-finished goods are insufficient
    NOW WITH INDENT INTEGRATION for stock tracking
    """
    
    def __init__(self, user):
        self.user = user
        self.material_checker = MaterialAvailabilityChecker(user)
        self.stage_scheduler = SequentialStageScheduler(user)  # ✅ NEW

    @staticmethod
    def _is_semi_finished_type(item_type):
        """Robust semi-finished detection across legacy naming variants."""
        return 'semi' in (item_type or '').strip().lower()

    def _resolve_legacy_prod_master_for_item(self, inv_item, fallback_master=None):
        """
        Production_Indent requires prod_master in current schema.
        Use provided fallback, then name-match, then create a compatibility Product_Master.
        """
        if fallback_master:
            return fallback_master
        if not inv_item:
            return None

        existing = Product_Master.objects.filter(
            user=self.user,
            prod_master_name__iexact=inv_item.item_name
        ).first()
        if existing:
            return existing

        try:
            return Product_Master.objects.create(
                user=self.user,
                prod_master_name=inv_item.item_name
            )
        except IntegrityError:
            return Product_Master.objects.filter(
                user=self.user,
                prod_master_name__iexact=inv_item.item_name
            ).first()
    
    def find_product_master_for_semi_finished(self, material_requirement):
        """
        Find the Product_Master linked to a semi-finished material requirement
        Uses the direct mapping field instead of name matching
        
        Args:
            material_requirement: Master_requirements object OR material_info dict
        
        Returns:
            Product_Master object or None
        """
        try:
            # If material_requirement is a dict (from material_checker)
            if isinstance(material_requirement, dict):
                inv_item = material_requirement['material']

                # Raw materials should never require semi-finished legacy master mapping.
                if not self._is_semi_finished_type(getattr(inv_item, 'item_type', None)):
                    return None
                
                # Find the Master_requirements entry for this inv_item
                requirement = Master_requirements.objects.filter(
                    user=self.user,
                    parent_item=inv_item,
                    is_active=True
                ).first()
                
                if not requirement:
                    logger.warning(f"No Master_requirements found for {inv_item.item_name}")
                    return None
                
                material_requirement = requirement
            
            # Now we have the actual Master_requirements object
            if material_requirement.semi_finished_prod_master:
                logger.info(
                    f"Found direct product master mapping for {material_requirement.req_name}: "
                    f"{material_requirement.semi_finished_prod_master.prod_master_name}"
                )
                return material_requirement.semi_finished_prod_master
            
            # No mapping found
            inv_item = material_requirement.inv_item
            # Item-first flow works without Product_Master; keep this as info only.
            logger.info(
                f"No legacy Product_Master mapping for semi-finished item: {inv_item.item_name}. "
                f"Continuing with inv_item-based planning."
            )
            return None
        
        except Exception as e:
            logger.error(f"Error finding product master: {str(e)}", exc_info=True)
            return None
    
    def calculate_production_duration(self, inv_item, quantity, machinery):
        """
        Calculate how long production will take on a specific machine
        
        Args:
            inv_item: Inv_Item object
            quantity: Required production quantity
            machinery: Machinery object
        
        Returns:
            dict with duration info or None
        """
        try:
            # Get machinery mapping
            mapping = Machinery_Product_Mapping.objects.filter(
                user=self.user,
                inv_item=inv_item,
                machinery=machinery,
                is_active=True
            ).first()
            
            if not mapping:
                logger.error(f"No machinery mapping found for {inv_item.item_name} on {machinery.asset_name}")
                return None
            
            # Calculate based on output_per_day
            if not mapping.output_per_day or mapping.output_per_day <= 0:
                logger.error(
                    f"No daily output rate defined for {inv_item.item_name} on {machinery.asset_name}"
                )
                return None

            # Use the calculate_production_days method
            production_calc = mapping.calculate_production_days(quantity)

            if 'error' in production_calc:
                logger.error(f"Error calculating production duration: {production_calc['error']}")
                return None

            # Get calculated values
            total_days = production_calc['total_days']
            working_hours = production_calc['working_hours_per_day']

            # Calculate hours (for backward compatibility)
            production_hours = production_calc['efficiency_adjusted_days'] * working_hours
            setup_hours = production_calc['setup_days'] * working_hours
            total_hours = production_hours + setup_hours

            result = {
                'total_days': total_days,
                'total_hours': total_hours,
                'setup_hours': setup_hours,
                'production_hours': production_hours,
                'setup_days': production_calc['setup_days'],
                'efficiency_adjusted_days': production_calc['efficiency_adjusted_days'],
                'daily_output': production_calc['daily_output'],
                'working_hours_per_day': working_hours,
                'mapping': mapping
            }
            
            logger.debug(
                f"Duration for {quantity} units of {inv_item.item_name}: "
                f"{total_days} days ({total_hours} hours)"
            )
            
            return result
        
        except Exception as e:
            logger.error(f"Error calculating duration: {str(e)}", exc_info=True)
            return None
    
    def find_best_machine(self, prod_master, required_by_date):
        """
        Find the best machine/pool for semi-finished production
        
        Args:
            prod_master: Product_Master for semi-finished good
            required_by_date: Date by which production must complete
        
        Returns:
            dict with machine info or None
        """
        try:
            from spout.multi_machine_scheduler import MultiMachineScheduler
            
            scheduler = MultiMachineScheduler(self.user)
            
            # Get all capable machines
            capable_machines = scheduler.get_all_capable_machines(prod_master)
            
            if not capable_machines:
                logger.error(f"No capable machines found for {prod_master.prod_master_name}")
                return None
            
            # For now, pick first available machine
            # TODO: Enhance with actual availability checking
            selected_mapping = capable_machines[0]
            machine = selected_mapping.machinery
            
            logger.info(
                f"Selected machine for {prod_master.prod_master_name}: {machine.asset_name}"
            )
            
            return {
                'machine': machine,
                'mapping': selected_mapping,
                'is_pool': bool(machine.is_pool) if machine.is_pool is not None else False
            }
        
        except Exception as e:
            logger.error(f"Error finding machine: {str(e)}", exc_info=True)
            return None
    
    def get_all_capable_machines_for_master(self, item_ref):
        """Return all capable machines/pools for this item reference (inv_item first, master fallback)."""
        try:
            from spout.multi_machine_scheduler import MultiMachineScheduler
            scheduler = MultiMachineScheduler(self.user)
            return list(scheduler.get_all_capable_machines(item_ref))
        except Exception as e:
            logger.error(f"Error getting capable machines: {str(e)}", exc_info=True)
            return []
    
    def _auto_assign_machine_to_stages(self, production_plan, machine, recursion_depth=0):
        """
        Auto-assign a machine to all Planning_WF stages
        
        Args:
            production_plan: Production_Plan object
            machine: Machinery object
            recursion_depth: Current recursion level for logging
        
        Returns:
            dict: Assignment results
        """
        try:
            from spout.models import Assign_Resources, Machinery_Product_Mapping
            
            planning_stages = Planning_WF.objects.filter(
                user=self.user,
                prod_plan=production_plan
            ).order_by('pwf_step_number')
            
            if not planning_stages.exists():
                return {'success': False, 'stages_assigned': 0}
            
            stages_assigned = 0
            
            for stage in planning_stages:
                # Check if machine can perform this stage
                can_perform = Machinery_Product_Mapping.objects.filter(
                    user=self.user,
                    machinery=machine,
                    inv_item=production_plan.inv_item,
                    prod_wf__pwf_step=stage.pwf_step,
                    is_active=True
                ).exists()
                
                if not can_perform:
                    continue
                
                # Check for existing assignment
                existing = Assign_Resources.objects.filter(
                    user=self.user,
                    prod_plan=production_plan,
                    plan_step=stage
                ).first()
                
                if existing:
                    if machine not in existing.mach.all():
                        existing.mach.add(machine)
                    stages_assigned += 1
                else:
                    try:
                        new_assignment = Assign_Resources(
                            user=self.user,
                            prod_plan=production_plan,
                            plan_step=stage,
                            prod_cost=0
                        )
                        new_assignment.save()
                        new_assignment.mach.add(machine)
                        stages_assigned += 1
                    except Exception as e:
                        logger.error(f"{'  ' * recursion_depth}Failed to assign: {str(e)}")
            
            if stages_assigned > 0:
                logger.info(f"{'  ' * recursion_depth}✅ Assigned machine to {stages_assigned} stages")
            
            return {
                'success': stages_assigned > 0,
                'stages_assigned': stages_assigned
            }
        
        except Exception as e:
            logger.error(f"{'  ' * recursion_depth}Error auto-assigning: {str(e)}", exc_info=True)
            return {'success': False, 'stages_assigned': 0}
    
    def _assign_all_stages_machinery_from_master(self, production_plan, recursion_depth=0):
        """
        Assign machinery to every stage from Product Master's Machinery_Product_Mapping
        so that stage 2, 3, etc. show in Resource Allocation (same fix as Bug 2 in scheduler).
        """
        try:
            from spout.models import Assign_Resources
            planning_stages = Planning_WF.objects.filter(
                user=self.user,
                prod_plan=production_plan
            ).order_by('pwf_step_number')
            if not planning_stages.exists():
                return
            inv_item = production_plan.inv_item
            for plan_stage in planning_stages:
                master_stage = Production_WF.objects.filter(
                    user=self.user,
                    inv_item=inv_item,
                    pwf_step=plan_stage.pwf_step
                ).first()
                if not master_stage:
                    continue
                mappings = Machinery_Product_Mapping.objects.filter(
                    user=self.user,
                    inv_item=inv_item,
                    prod_wf=master_stage,
                    is_active=True
                ).select_related('machinery')
                if not mappings.exists():
                    continue
                assign_resource, _ = Assign_Resources.objects.get_or_create(
                    user=self.user,
                    prod_plan=production_plan,
                    plan_step=plan_stage,
                    defaults={'prod_cost': 0}
                )
                machines_to_assign = [m.machinery for m in mappings]
                current = set(assign_resource.mach.all())
                for mach in machines_to_assign:
                    if mach not in current:
                        assign_resource.mach.add(mach)
        except Exception as e:
            logger.error(f"{'  ' * recursion_depth}Error assigning machinery from master: {str(e)}", exc_info=True)
    
    def _create_procurement_for_raw_materials(self, raw_materials, prod_master, recursion_depth=0):
        """
        Create procurement requirements for raw materials
        
        Args:
            raw_materials: List of raw material shortage dicts
            prod_master: Product_Master that needs these materials
            recursion_depth: Current recursion level
        
        Returns:
            list: Created procurement requirements
        """
        try:
            from flow.models import Requirements
            
            created = []
            
            for raw_mat in raw_materials:
                try:
                    req = Requirements.objects.create(
                        user=self.user,
                        inv_item=raw_mat['material'],
                        req_name=raw_mat['material_name'],
                        req_quantity=raw_mat['shortage_qty'],
                        unit=raw_mat['unit'],
                        action='To Be Ordered',
                        tat=7,  # Default 7 days
                        tat_choice='Days'
                    )
                    created.append(req)
                    
                    logger.info(
                        f"{'  ' * recursion_depth}Created procurement req for {raw_mat['material_name']}: "
                        f"{raw_mat['shortage_qty']} {raw_mat['unit']}"
                    )
                
                except Exception as req_error:
                    logger.error(
                        f"{'  ' * recursion_depth}Failed to create procurement for "
                        f"{raw_mat['material_name']}: {str(req_error)}"
                    )
            
            return created
        
        except Exception as e:
            logger.error(f"{'  ' * recursion_depth}Error creating procurement: {str(e)}", exc_info=True)
            return []
    
    @transaction.atomic
    def create_semi_finished_production_plan(self, material_info, required_by_date, order=None, recursion_depth=0):
        """
        Create a production plan for semi-finished goods
        SUPPORTS RECURSIVE PLANNING for nested semi-finished goods
        NOW WITH ORDER LINKAGE - semi-finished ARE tied to the customer order
        
        Args:
            material_info: Material info from MaterialAvailabilityChecker
            required_by_date: Date by which the semi-finished goods are needed
            order: Orders object (the customer order that needs this semi-finished)
            recursion_depth: Current recursion level (default: 0)
        
        Returns:
            dict: Production plan details
        """
        try:
            # Prevent infinite recursion
            MAX_RECURSION_DEPTH = 5
            if recursion_depth >= MAX_RECURSION_DEPTH:
                return {
                    'success': False,
                    'error': f'Maximum recursion depth ({MAX_RECURSION_DEPTH}) reached',
                    'material_name': material_info.get('material_name', 'Unknown')
                }
            
            inv_item = material_info['material']
            # material_info may come from material checker with both required_qty and shortage_qty.
            # For indent/commitment we must use full demand; for production we use shortage.
            total_required_quantity = material_info.get('required_qty', material_info.get('shortage_qty', Decimal('0')))
            required_quantity = material_info.get('shortage_qty', total_required_quantity)
            
            logger.info(
                f"{'  ' * recursion_depth}🔧 Creating semi-finished plan for {inv_item.item_name}, "
                f"required={total_required_quantity}, shortage={required_quantity}, "
                f"depth={recursion_depth}, order={order.order_code if order else 'None'}"
            )
            
            # Legacy compatibility: keep a Product_Master link when available, but don't require it.
            legacy_prod_master = self.find_product_master_for_semi_finished(material_info)
            legacy_prod_master = self._resolve_legacy_prod_master_for_item(
                inv_item,
                fallback_master=legacy_prod_master
            )
            scheduler_item_ref = inv_item
            if legacy_prod_master:
                logger.info(f"{'  ' * recursion_depth}   Legacy Product Master found: {legacy_prod_master.prod_master_name}")
            
            # ========== CREATE SEMI-FINISHED INDENT WITH ORDER ==========
            semi_indent = None
            actual_production_needed = required_quantity
            stock_used = Decimal('0')
            
            try:
                from flow.models import Production_Indent, Stock_Commitment
                from flow.indent_service import ProductionIndentService
                
                indent_service = ProductionIndentService(self.user)
                
                # Calculate stock breakdown
                stock_data = indent_service._calculate_stock_breakdown(
                    inv_item=inv_item,
                    order_quantity=total_required_quantity,
                    use_buffer_stock=False  # Semi-finished don't use buffer stock
                )
                
                logger.info(
                    f"{'  ' * recursion_depth}   Stock check: Available={stock_data['total_available_stock']}, "
                    f"Committed={stock_data['committed_stock']}, Free={stock_data['free_stock']}"
                )
                
                # Check if can fully fulfill from stock
                if stock_data['can_fulfill_from_stock'] and stock_data['indent_quantity'] == 0:
                    logger.info(
                        f"{'  ' * recursion_depth}✅ Semi-finished {inv_item.item_name} FULLY fulfilled from stock!"
                    )
                    
                    # Create indent WITH order
                    semi_indent = Production_Indent.objects.create(
                        user=self.user,
                        order=order,  # ✅ FIX: Now passing the order
                        prod_master=legacy_prod_master,
                        inv_item=inv_item,
                        order_quantity=total_required_quantity,
                        opening_stock=stock_data['opening_stock'],
                        batch_stock=stock_data['batch_stock'],
                        total_available_stock=stock_data['total_available_stock'],
                        committed_stock=stock_data['committed_stock'],
                        buffer_stock=Decimal('0'),
                        free_stock=stock_data['free_stock'],
                        indent_quantity=Decimal('0'),
                        unit=inv_item.unit or 'No',
                        status='Fulfilled from Stock',
                        decision_log=stock_data['decision_log'],
                        created_by=self.user,
                        notes=f"Semi-finished for order {order.order_code if order else 'N/A'} - fulfilled from stock"
                    )
                    
                    # Create stock commitment
                    Stock_Commitment.objects.create(
                        user=self.user,
                        inv_item=inv_item,
                        order=order,
                        production_indent=semi_indent,
                        committed_quantity=total_required_quantity,
                        status='Active',
                        notes=f"Semi-finished stock committed. Indent: {semi_indent.indent_code}"
                    )
                    
                    return {
                        'success': True,
                        'fulfilled_from_stock': True,
                        'indent': semi_indent,
                        'material_name': inv_item.item_name,
                        'quantity': total_required_quantity,
                        'stock_used': float(total_required_quantity),
                        'message': f'✅ {inv_item.item_name} fulfilled from stock',
                        'recursion_depth': recursion_depth
                    }
                
                # Partial or no stock - create indent for production
                actual_production_needed = stock_data['indent_quantity']
                stock_used = max(Decimal('0'), total_required_quantity - actual_production_needed)
                
                semi_indent = Production_Indent.objects.create(
                    user=self.user,
                    order=order,  # ✅ FIX: Now passing the order
                        prod_master=legacy_prod_master,
                    inv_item=inv_item,
                    order_quantity=total_required_quantity,
                    opening_stock=stock_data['opening_stock'],
                    batch_stock=stock_data['batch_stock'],
                    total_available_stock=stock_data['total_available_stock'],
                    committed_stock=stock_data['committed_stock'],
                    buffer_stock=Decimal('0'),
                    free_stock=stock_data['free_stock'],
                    indent_quantity=actual_production_needed,
                    unit=inv_item.unit or 'No',
                    status='Pending',
                    decision_log=stock_data['decision_log'],
                    created_by=self.user,
                    notes=f"Semi-finished for order {order.order_code if order else 'N/A'}. Recursion: {recursion_depth}"
                )
                
                logger.info(
                    f"{'  ' * recursion_depth}📋 Indent {semi_indent.indent_code} created. "
                    f"Production needed: {actual_production_needed}"
                )
                
                # Commit partial stock if any
                if stock_used > 0:
                    Stock_Commitment.objects.create(
                        user=self.user,
                        inv_item=inv_item,
                        order=order,
                        production_indent=semi_indent,
                        committed_quantity=stock_used,
                        status='Active',
                        notes=f"Partial stock commitment. Indent: {semi_indent.indent_code}"
                    )
            
            except Exception as indent_error:
                logger.warning(
                    f"{'  ' * recursion_depth}⚠️ Indent creation failed: {str(indent_error)}. Continuing..."
                )
            
            # Update quantity to actual production needed
            required_quantity = actual_production_needed

            # If no production is needed after stock/commitment reconciliation, stop here.
            if required_quantity <= 0:
                return {
                    'success': True,
                    'fulfilled_from_stock': True,
                    'indent': semi_indent,
                    'material_name': inv_item.item_name,
                    'quantity': total_required_quantity,
                    'stock_used': float(stock_used),
                    'message': f'✅ {inv_item.item_name} allocated from stock (no new production needed)',
                    'recursion_depth': recursion_depth
                }
            
            # Check materials for this production
            material_check = self.material_checker.check_material_availability_for_product(
                inv_item,
                required_quantity
            )
            
            logger.info(
                f"{'  ' * recursion_depth}   Material check: all_ready={material_check['all_stages_ready']}"
            )
            
            # Handle nested material shortages
            procurement_created = []
            
            if not material_check['all_stages_ready']:
                insufficient = material_check['insufficient_materials']
                raw_materials = [m for m in insufficient if not self._is_semi_finished_type(m.get('material_type'))]
                nested_semi_finished = [m for m in insufficient if self._is_semi_finished_type(m.get('material_type'))]
                
                logger.info(
                    f"{'  ' * recursion_depth}   Shortages: {len(raw_materials)} raw, "
                    f"{len(nested_semi_finished)} nested semi-finished"
                )
                
                # Create procurement for raw materials
                if raw_materials:
                    logger.warning(
                        f"{'  ' * recursion_depth}⚠️ Raw material shortage: {len(raw_materials)} items"
                    )
                    try:
                        procurement_created = self._create_procurement_for_raw_materials(
                            raw_materials,
                            legacy_prod_master,
                            recursion_depth
                        )
                        logger.info(
                            f"{'  ' * recursion_depth}✅ Created {len(procurement_created)} procurement reqs"
                        )
                    except Exception as proc_error:
                        logger.error(
                            f"{'  ' * recursion_depth}❌ Procurement failed: {str(proc_error)}"
                        )
                
                # RECURSIVELY plan nested semi-finished
                if nested_semi_finished:
                    logger.info(
                        f"{'  ' * recursion_depth}Planning {len(nested_semi_finished)} nested semi-finished..."
                    )
                    
                    for nested_material in nested_semi_finished:
                        logger.info(
                            f"{'  ' * recursion_depth}  → Nested: {nested_material['material_name']}"
                        )
                        
                        nested_result = self.create_semi_finished_production_plan(
                            nested_material,
                            required_by_date,
                            order=order,  # ✅ Pass order through
                            recursion_depth=recursion_depth + 1
                        )
                        
                        if nested_result['success']:
                            logger.info(
                                f"{'  ' * recursion_depth}  ✓ Nested plan created for "
                                f"{nested_material['material_name']}"
                            )
                        else:
                            logger.error(
                                f"{'  ' * recursion_depth}  ✗ Nested plan failed: "
                                f"{nested_result.get('error')}"
                            )
            
            # Find a machine that can handle this quantity: try each capable machine (fallback if pool fails)
            from spout.multi_machine_scheduler import MultiMachineScheduler
            scheduler = MultiMachineScheduler(self.user)
            capable_mappings = self.get_all_capable_machines_for_master(scheduler_item_ref)
            
            if not capable_mappings:
                return {
                    'success': False,
                    'error': 'No capable machine found',
                    'material_name': inv_item.item_name
                }
            
            machine_option = None
            machine = None
            machines_allocated = 1
            is_pool = False
            
            for mapping in capable_mappings:
                machine = mapping.machinery
                is_pool = bool(machine.is_pool) if getattr(machine, 'is_pool', None) is not None else False
                start_date = timezone.now().date()
                
                if is_pool:
                    # Always try allocation: allocate_pool_with_lock uses multi-batch when
                    # pool has fewer machines than needed (spreads production over more days).
                    allocation_result = scheduler.allocate_pool_with_lock(
                        machinery_pool=machine,
                        prod_master=scheduler_item_ref,
                        quantity=required_quantity,
                        start_date=start_date
                    )
                    if not allocation_result['success']:
                        logger.warning(
                            f"{'  ' * recursion_depth}Pool {machine.asset_name} allocation failed: "
                            f"{allocation_result.get('error', 'Unknown')}, trying next option."
                        )
                        continue
                    machines_allocated = allocation_result.get('machines_allocated', 1)
                    machine_option = {
                        'machine': machine,
                        'start_date': allocation_result['start_date'],
                        'completion_date': allocation_result['completion_date'],
                        'duration_info': {'total_days': allocation_result.get('duration_days', 0)},
                        'schedule': allocation_result.get('schedule')
                    }
                    break
                else:
                    duration = self.calculate_production_duration(scheduler_item_ref, required_quantity, machine)
                    if not duration:
                        logger.warning(
                            f"{'  ' * recursion_depth}Single machine {machine.asset_name} could not meet schedule, trying next."
                        )
                        continue
                    completion_date = start_date + timedelta(days=int(duration['total_days']))
                    machine_option = {
                        'machine': machine,
                        'start_date': start_date,
                        'completion_date': completion_date,
                        'duration_info': duration,
                        'schedule': None
                    }
                    break
            
            if not machine_option or not machine:
                logger.warning(
                    f"{'  ' * recursion_depth}No capable machine could handle quantity {required_quantity} for {inv_item.item_name}. "
                    f"Consider adding pool capacity or reducing order quantity."
                )
                return {
                    'success': False,
                    'error': 'No machine could be allocated (pool capacity or schedule)',
                    'material_name': inv_item.item_name
                }
            
            # Calculate duration and schedule (machine_option already set above)
            start_date = machine_option['start_date']
            
            # Create production plan
            production_plan = Production_Plan.objects.create(
                user=self.user,
                prod_master=legacy_prod_master,
                inv_item=inv_item,
                plan_name=f"{inv_item.item_name} - Semi-Finished Production",
                capacity=required_quantity,
                unit=inv_item.unit or 'No',
                date=machine_option['start_date'],
                action='Pending',
                prod_type='Made-to-Stock',
                allocated_machinery=machine,
                machines_allocated_from_pool=machines_allocated if is_pool else 0,
                is_pool_allocation=bool(is_pool) if is_pool is not None else False,  # Explicit False for safety
                pool_allocation_schedule=machine_option.get('schedule'),
                estimated_completion_date=machine_option.get('completion_date'),
                estimated_duration_days=machine_option.get('duration_info', {}).get('total_days', 0),
                is_scheduled=True,
                scheduling_metadata={
                    'scheduled_machine': machine.asset_name,
                    'machine_id': machine.id,
                    'is_pool': is_pool,
                    'machines_allocated': machines_allocated,
                    'start_date': str(machine_option['start_date']),
                    'completion_date': str(machine_option.get('completion_date')),
                    'duration_days': float(machine_option.get('duration_info', {}).get('total_days', 0)),
                    'semi_finished_item': inv_item.item_name,
                    'inv_item_id': inv_item.id,
                    'scheduled_by': 'SemiFinishedPlanner',
                    'scheduled_at': str(timezone.now()),
                    'recursion_depth': recursion_depth,
                    'stock_used': float(stock_used)
                }
            )
            
            logger.info(
                f"{'  ' * recursion_depth}✅ Production plan {production_plan.plan_id} created"
            )
            
            # Create Dist_plan (MTS - links to inv_item, not order)
            dist_plan = None
            bom_created = False
            
            try:
                from spout.functions import create_bom_for_dist_plan
                
                dist_plan = Dist_plan.objects.create(
                    user=self.user,
                    prod_plan=production_plan,
                    order=order if order else None,
                    inv_item=inv_item,
                    qty=required_quantity,
                    unit=inv_item.unit,
                    status='Pending'
                )
                
                logger.info(
                    f"{'  ' * recursion_depth}✅ Dist_plan created for MTS"
                )
                
                # Create BOM
                try:
                    bom_result = create_bom_for_dist_plan(dist_plan)
                    if bom_result['success']:
                        bom_created = True
                        logger.info(
                            f"{'  ' * recursion_depth}✅ BOM created"
                        )
                except Exception as bom_error:
                    logger.error(
                        f"{'  ' * recursion_depth}⚠️ BOM creation failed: {str(bom_error)}"
                    )
            
            except Exception as dist_error:
                logger.error(
                    f"{'  ' * recursion_depth}❌ Dist_plan creation failed: {str(dist_error)}"
                )
            
            # ========== NEW: CREATE SEQUENTIAL PLANNING STAGES FOR SEMI-FINISHED ==========
            try:
                existing_stages = Planning_WF.objects.filter(prod_plan=production_plan)
    
                if existing_stages.exists():
                    logger.warning(
                        f"{'  ' * recursion_depth}⚠️ Planning_WF stages already exist ({existing_stages.count()}), skipping creation"
                    )
                    stage_result = {
                        'success': True,
                        'stages_created': 0,
                        'production_completion_date': production_plan.estimated_completion_date or machine_option['start_date'],
                        'total_days': 0
                    }
                else:
                    stage_result = self.stage_scheduler.create_sequential_planning_stages(
                        production_plan=production_plan,
                        production_start_date=machine_option['start_date']
                    )
                
                if stage_result['success']:
                    logger.info(
                        f"{'  ' * recursion_depth}✅ Created {stage_result['stages_created']} sequential stages. "
                        f"Completion: {stage_result['production_completion_date']}"
                    )
                    
                    # Update production plan with actual completion date from stages
                    production_plan.estimated_completion_date = stage_result['production_completion_date']
                    production_plan.estimated_duration_days = stage_result['total_days']
                    production_plan.save(update_fields=['estimated_completion_date', 'estimated_duration_days'])
                    
                    # Update machine_option with real completion date for return value
                    machine_option['completion_date'] = stage_result['production_completion_date']
                    
                else:
                    logger.warning(
                        f"{'  ' * recursion_depth}Failed to create sequential stages: {stage_result.get('error')}"
                    )
                    
            except Exception as stage_error:
                logger.error(
                    f"{'  ' * recursion_depth}Error creating sequential stages: {str(stage_error)}",
                    exc_info=True
                )
            
            # Auto-assign machine to stages
            try:
                assignment_result = self._auto_assign_machine_to_stages(
                    production_plan,
                    machine,
                    recursion_depth
                )
                
                if assignment_result['success']:
                    production_plan.total_machines_assigned = machines_allocated if is_pool else 1
                    production_plan.is_scheduled = True
                    production_plan.save(update_fields=['total_machines_assigned', 'is_scheduled'])
            
            except Exception as assign_error:
                logger.error(
                    f"{'  ' * recursion_depth}❌ Assignment failed: {str(assign_error)}"
                )
            
            # Assign machinery for ALL stages from product master (fixes stage 2+ not showing in resources)
            try:
                self._assign_all_stages_machinery_from_master(production_plan, recursion_depth)
            except Exception as master_assign_error:
                logger.error(
                    f"{'  ' * recursion_depth}❌ Assign from master failed: {str(master_assign_error)}"
                )

            # Recalculate machine count from actual stage assignments to avoid stale 0 in job lists.
            try:
                production_plan.update_machine_count()
            except Exception as count_error:
                logger.error(
                    f"{'  ' * recursion_depth}❌ Failed to refresh machine count: {str(count_error)}"
                )
            
            # Register with material checker
            self.material_checker.add_scheduled_plan(inv_item, required_quantity)
            
            return {
                'success': True,
                'production_plan': production_plan,
                'prod_master': legacy_prod_master,
                'material_name': inv_item.item_name,
                'inv_item': inv_item,
                'quantity': required_quantity,
                'stock_used': float(stock_used),
                'machine': machine_option['machine'],
                'start_date': machine_option['start_date'],
                'completion_date': machine_option['completion_date'],
                'duration_days': machine_option['duration_info']['total_days'],
                'message': f'✅ Production plan created for {inv_item.item_name}',
                'recursion_depth': recursion_depth,
                'dist_plan_created': dist_plan is not None,
                'bom_created': bom_created,
                'has_material_shortage': len(procurement_created) > 0,
                'procurement_requirements': procurement_created,
                'material_status': 'Pending Procurement' if len(procurement_created) > 0 else 'Ready'
            }
        
        except Exception as e:
            logger.error(
                f"{'  ' * recursion_depth}Error creating semi-finished plan: {str(e)}",
                exc_info=True
            )
            return {
                'success': False,
                'error': f'Failed to create production plan: {str(e)}',
                'material_name': material_info.get('material_name', 'Unknown')
            }
    
    def plan_all_insufficient_semi_finished_goods(self, semi_finished_materials, required_by_date, order=None):
        """
        Plan production for all insufficient semi-finished goods
        
        Args:
            semi_finished_materials: List of material shortage dicts
            required_by_date: Date by which all must be ready
            order: Orders object (customer order)
        
        Returns:
            dict: Planning results
        """
        try:
            logger.info(f"Planning production for {len(semi_finished_materials)} semi-finished goods")
            
            successful_plans = []
            failed_plans = []
            latest_completion_date = timezone.now().date()
            
            for material_info in semi_finished_materials:
                logger.info(f"Processing: {material_info['material_name']}")
                
                result = self.create_semi_finished_production_plan(
                    material_info,
                    required_by_date,
                    order=order,  # ✅ Pass order through
                    recursion_depth=0
                )
                
                if result['success']:
                    successful_plans.append(result)
                    
                    # ========== CRITICAL FIX: Handle both stock fulfillment and production plans ==========
                    # Update latest completion date ONLY if production was scheduled (not stock-fulfilled)
                    if result.get('fulfilled_from_stock', False):
                        # Stock fulfillment - no production time needed
                        logger.info(
                            f"✅ {material_info['material_name']} fulfilled from stock - "
                            f"no production time added"
                        )
                    elif 'completion_date' in result and result['completion_date']:
                        # Production scheduled - update completion date
                        if result['completion_date'] > latest_completion_date:
                            latest_completion_date = result['completion_date']
                        logger.info(
                            f"✅ Production plan created for {material_info['material_name']} - "
                            f"completion: {result['completion_date']}"
                        )
                    else:
                        # Production plan created but no completion date (shouldn't happen)
                        logger.warning(
                            f"⚠️ Plan created for {material_info['material_name']} but no completion date found"
                        )
                else:
                    failed_plans.append({
                        'material_name': material_info['material_name'],
                        'error': result.get('error', 'Unknown error')
                    })
                    logger.warning(
                        f"Semi-finished plan could not be created for {material_info['material_name']}: "
                        f"{result.get('error', 'Unknown error')}"
                    )
            
            success = len(successful_plans) > 0
            
            return {
                'success': success,
                'semi_finished_plans': successful_plans,
                'failed_plans': failed_plans,
                'total_planned': len(successful_plans),
                'total_failed': len(failed_plans),
                'latest_completion_date': latest_completion_date,
                'message': f'Planned {len(successful_plans)}/{len(semi_finished_materials)} semi-finished goods'
            }
        
        except Exception as e:
            logger.error(f"Error planning semi-finished goods: {str(e)}", exc_info=True)
            return {
                'success': False,
                'error': str(e),
                'semi_finished_plans': [],
                'failed_plans': []
            }