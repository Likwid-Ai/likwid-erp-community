"""
Advanced Production Scheduling Engine - Step 4: Complete Order Scheduler
File: Spout/advanced_scheduler.py
"""

from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from datetime import datetime, timedelta
from decimal import Decimal
from .models import (
    Production_Plan, Planning_WF, Machinery_Product_Mapping,
    Assign_Resources, Production_WF, Dist_plan
)
from flow.models import Orders, Product_Master, Inv_Item
from flow.material_checker import MaterialAvailabilityChecker
from flow.semi_finished_planner import SemiFinishedPlanner
from flow.indent_service import ProductionIndentService  # ✅ NEW
from .multi_machine_scheduler import MultiMachineScheduler
from .stage_scheduler import SequentialStageScheduler  # ✅ NEW
from .functions import (
    plan_semi_finished_dependencies_for_manual_inputs,
    ensure_manual_production_plan_stages_and_machinery,
)
from .multi_machine_scheduler import _machinery_mappings_for_product
import logging

logger = logging.getLogger(__name__)


def _item_filter(obj, field='prod_master'):
    """Return ORM filter kwargs preferring inv_item, falling back to prod_master."""
    inv_item = getattr(obj, 'inv_item', None)
    if inv_item:
        return {'inv_item': inv_item}
    return {field: getattr(obj, field, None)}


def _item_name(obj):
    """Return display name preferring inv_item.item_name, falling back to prod_master."""
    if getattr(obj, 'inv_item', None):
        return obj.inv_item.item_name
    pm = getattr(obj, 'prod_master', None)
    return pm.prod_master_name if pm else 'N/A'


def resolve_product_master_for_inv_item(user, inv_item):
    """
    Map Inv_Item → Product_Master by name (case-insensitive, whitespace-tolerant).
    Tries scheduling user first, then inv_item.user (parent vs employee / multi-owner edge cases).
    """
    if not inv_item:
        return None
    raw = inv_item.item_name or ''
    name = raw.strip()
    if not name:
        return None

    owners = []
    if user:
        owners.append(user)
    item_owner = getattr(inv_item, 'user', None)
    if item_owner and item_owner not in owners:
        owners.append(item_owner)

    for account in owners:
        pm = Product_Master.objects.filter(
            user=account,
            prod_master_name__iexact=name,
        ).first()
        if pm:
            return pm

    # Trim mismatch in DB (e.g. "lam 2 " vs "lam 2")
    prefix = name[:80] if len(name) > 80 else name
    for account in owners:
        candidates = Product_Master.objects.filter(
            user=account,
            prod_master_name__icontains=prefix,
        )[:25]
        for pm in candidates:
            if (pm.prod_master_name or '').strip().lower() == name.lower():
                return pm
    return None


def ensure_production_wf_from_flow_workflow(user, order_like):
    """
    Populate Spout Production_WF when missing: Flow Workflow on inv_item, then on
    name-matched Product_Master, then clone legacy Spout rows that only had prod_master.

    Manual jobs often only have Inv_Item; masters/workflows may still live on Product_Master.
    """
    from flow.models import Workflow

    inv_item = getattr(order_like, 'inv_item', None)
    prod_master = getattr(order_like, 'prod_master', None)
    if not inv_item and not prod_master:
        return 0

    def has_inv_item_stages():
        if not inv_item:
            return True
        return Production_WF.objects.filter(user=user, inv_item=inv_item).exists()

    def create_from_flow_rows(wfs, inv, pm_row):
        n = 0
        for wf in wfs:
            Production_WF.objects.create(
                user=user,
                inv_item=inv,
                prod_master=pm_row,
                pwf_step=wf.wf_step,
                pwf_step_number=wf.wf_step_number,
                production_actions='Pending',
                tat=wf.tat,
                tat_choice=wf.tat_choice or 'Days',
            )
            n += 1
        return n

    def flow_rows_for_inv_item():
        """Workflow rows for this stock item: prefer scheduling user, then item owner."""
        qs = Workflow.objects.filter(inv_item=inv_item).order_by('wf_step_number')
        by_sched_user = qs.filter(user=user)
        if by_sched_user.exists():
            return by_sched_user
        item_owner = getattr(inv_item, 'user', None)
        if item_owner and item_owner.id != getattr(user, 'id', None):
            by_owner = qs.filter(user=item_owner)
            if by_owner.exists():
                return by_owner
        return qs.none()

    def flow_rows_for_prod_master(pm_obj):
        if not pm_obj:
            return Workflow.objects.none()
        qs = Workflow.objects.filter(prod_master=pm_obj).order_by('wf_step_number')
        by_sched = qs.filter(user=user)
        if by_sched.exists():
            return by_sched
        pm_owner = getattr(pm_obj, 'user', None)
        if pm_owner:
            by_pm = qs.filter(user=pm_owner)
            if by_pm.exists():
                return by_pm
        item_owner = getattr(inv_item, 'user', None) if inv_item else None
        if item_owner:
            by_io = qs.filter(user=item_owner)
            if by_io.exists():
                return by_io
        return Workflow.objects.none()

    created = 0

    if inv_item and not has_inv_item_stages():
        wfs = flow_rows_for_inv_item()
        created += create_from_flow_rows(wfs, inv_item, None)

    if inv_item and not has_inv_item_stages():
        pm = prod_master or resolve_product_master_for_inv_item(user, inv_item)
        if pm:
            wfs = flow_rows_for_prod_master(pm)
            created += create_from_flow_rows(wfs, inv_item, pm)

    if inv_item and not has_inv_item_stages():
        # Clone Spout master stages onto this Inv_Item. Older code only copied rows with
        # inv_item NULL; in production, "Define product master" usually sets BOTH
        # prod_master and inv_item on each Production_WF, so nothing was copied and
        # manual jobs always failed validation.
        pm = prod_master or resolve_product_master_for_inv_item(user, inv_item)
        if pm:
            def production_wf_templates_for_pm():
                qs = Production_WF.objects.filter(prod_master=pm).order_by('pwf_step_number')
                for account in (user, getattr(pm, 'user', None), getattr(inv_item, 'user', None)):
                    if not account:
                        continue
                    sub = qs.filter(user=account)
                    if sub.exists():
                        return sub
                return Production_WF.objects.none()

            for pw in production_wf_templates_for_pm():
                if pw.inv_item_id == inv_item.id and pw.user_id == user.id:
                    continue
                if Production_WF.objects.filter(
                    user=user,
                    inv_item=inv_item,
                    pwf_step_number=pw.pwf_step_number,
                ).exists():
                    continue
                Production_WF.objects.create(
                    user=user,
                    inv_item=inv_item,
                    prod_master=pm,
                    pwf_step=pw.pwf_step,
                    pwf_step_number=pw.pwf_step_number,
                    production_actions='Pending',
                    tat=pw.tat,
                    tat_choice=pw.tat_choice or 'Days',
                )
                created += 1

    if not inv_item and prod_master:
        if not Production_WF.objects.filter(user=user, prod_master=prod_master).exists():
            wfs = Workflow.objects.filter(user=user, prod_master=prod_master).order_by(
                'wf_step_number'
            )
            created += create_from_flow_rows(wfs, None, prod_master)

    if created:
        logger.info(
            'Synced %s Production_WF stage(s) for %s',
            created,
            _item_name(order_like),
        )
    return created


class AdvancedProductionScheduler:
    """
    Complete production scheduling orchestrator
    Handles end-to-end scheduling from order to delivery date
    """
    
    def __init__(self, user):
        self.user = user
        self.material_checker = MaterialAvailabilityChecker(user)
        self.semi_finished_planner = SemiFinishedPlanner(user)
        self.indent_service = ProductionIndentService(user)  # ✅ NEW
        self.multi_machine_scheduler = MultiMachineScheduler(user)
        self.stage_scheduler = SequentialStageScheduler(user)  # ✅ NEW
    
    def validate_order_for_scheduling(self, order):
        """
        Validate that order can be scheduled
        
        Args:
            order: Orders object
        
        Returns:
            dict: Validation result
        """
        try:
            if not order.prod_master and not order.inv_item:
                return {
                    'valid': False,
                    'error': 'Order has no product master mapped',
                    'action_required': 'Map product master to order'
                }

            # Item-first: Flow Workflow may exist without Spout Production_WF — mirror before checks.
            ensure_production_wf_from_flow_workflow(self.user, order)

            # Check if workflow exists
            workflow_stages = Production_WF.objects.filter(
                user=self.user,
                **_item_filter(order)
            )

            if not workflow_stages.exists():
                return {
                    'valid': False,
                    'error': f'No workflow defined for {_item_name(order)}',
                    'action_required': 'Create production workflow (Product_WF)'
                }

            # Machinery: inv_item mappings OR legacy rows on name-matched Product_Master
            inv = getattr(order, 'inv_item', None)
            pm = getattr(order, 'prod_master', None)
            if inv and not pm:
                pm = resolve_product_master_for_inv_item(self.user, inv)
            if inv:
                map_q = Q(inv_item=inv)
                if pm:
                    map_q |= Q(prod_master=pm)
                machinery_mappings = Machinery_Product_Mapping.objects.filter(
                    user=self.user,
                    is_active=True,
                ).filter(map_q)
            else:
                machinery_mappings = Machinery_Product_Mapping.objects.filter(
                    user=self.user,
                    **_item_filter(order),
                    is_active=True,
                )

            if not machinery_mappings.exists():
                return {
                    'valid': False,
                    'error': f'No machinery mapped for {_item_name(order)}',
                    'action_required': 'Create machinery mappings'
                }
            
            # Check order quantity when present (manual-plan shims may omit it until capacity is known)
            oq = getattr(order, 'order_quantity', None)
            if oq is not None and oq <= 0:
                return {
                    'valid': False,
                    'error': 'Order quantity must be greater than 0',
                    'action_required': 'Set valid order quantity'
                }
            
            return {
                'valid': True,
                'message': 'Order is ready for scheduling'
            }
        
        except Exception as e:
            logger.error(f"Error validating order: {str(e)}", exc_info=True)
            return {
                'valid': False,
                'error': f'Validation error: {str(e)}'
            }
        
    
    
    def check_existing_production_plan(self, order):
        """
        Check if production plan already exists for this order
        
        Args:
            order: Orders object
        
        Returns:
            dict: Existing plan info or None
        """
        try:
            existing_plan = Production_Plan.objects.filter(
                user=self.user,
                **_item_filter(order),
                capacity=order.order_quantity,
                action__in=['Pending', 'In Progress']
            ).first()
            
            if existing_plan:
                logger.info(f"Found existing production plan: {existing_plan.plan_id}")
                return {
                    'exists': True,
                    'plan': existing_plan,
                    'plan_id': existing_plan.plan_id,
                    'plan_name': existing_plan.plan_name,
                    'status': existing_plan.action,
                    'scheduled_date': existing_plan.date
                }
            
            return {
                'exists': False
            }
        
        except Exception as e:
            logger.error(f"Error checking existing plans: {str(e)}", exc_info=True)
            return {
                'exists': False,
                'error': str(e)
            }
    
    def _auto_assign_machines_to_stages(self, production_plan, machine):
        """
        Auto-assign a machine to all Planning_WF stages of a production plan
        Only assigns to stages where the machine is capable (via Machinery_Product_Mapping)
        
        Args:
            production_plan: Production_Plan object
            machine: Machinery object to assign
        
        Returns:
            dict: Assignment results
        """
        try:
            # Get all Planning_WF stages for this production plan
            planning_stages = Planning_WF.objects.filter(
                user=self.user,
                prod_plan=production_plan
            ).order_by('pwf_step_number')
            
            if not planning_stages.exists():
                logger.warning(
                    f"No Planning_WF stages found for production plan {production_plan.plan_id}. "
                    f"Stages should be auto-created by Production_Plan.save() method."
                )
                return {
                    'success': False,
                    'error': 'No Planning_WF stages exist',
                    'stages_assigned': 0
                }
            
            stages_assigned = 0
            stages_skipped = 0
            
            product_anchor = production_plan.inv_item or production_plan.prod_master
            for stage in planning_stages:
                # Check if this machine can perform this stage (inv_item + legacy PM mappings)
                can_perform = False
                if product_anchor:
                    can_perform = _machinery_mappings_for_product(
                        self.user, product_anchor
                    ).filter(
                        machinery=machine,
                        prod_wf__pwf_step=stage.pwf_step,
                        is_active=True,
                    ).exists()
                
                if not can_perform:
                    logger.debug(
                        f"Machine '{machine.asset_name}' cannot perform stage '{stage.pwf_step}' - "
                        f"no Machinery_Product_Mapping found"
                    )
                    stages_skipped += 1
                    continue
                
                # Try to find existing Assign_Resources for this stage
                existing_assignment = Assign_Resources.objects.filter(
                    user=self.user,
                    prod_plan=production_plan,
                    plan_step=stage
                ).first()
                
                if existing_assignment:
                    # Update existing assignment
                    if machine not in existing_assignment.mach.all():
                        existing_assignment.mach.add(machine)
                        logger.debug(f"Added machine '{machine.asset_name}' to existing assignment for stage '{stage.pwf_step}'")
                    stages_assigned += 1
                else:
                    # Align with get_or_create elsewhere — avoids duplicate rows / bad PK interaction with force_insert
                    try:
                        new_assignment, _ = Assign_Resources.objects.get_or_create(
                            user=self.user,
                            prod_plan=production_plan,
                            plan_step=stage,
                            defaults={'prod_cost': 0},
                        )
                        if machine not in new_assignment.mach.all():
                            new_assignment.mach.add(machine)
                        stages_assigned += 1
                        logger.debug(
                            f"Ensured assignment for '{stage.pwf_step}' + machine '{machine.asset_name}'"
                        )
                    except Exception as create_error:
                        logger.error(f"Failed to create assignment for stage '{stage.pwf_step}': {str(create_error)}")
                        stages_skipped += 1
            
            if stages_assigned > 0:
                logger.info(
                    f"✅ Auto-assigned machine '{machine.asset_name}' to {stages_assigned}/{planning_stages.count()} stages "
                    f"for production plan {production_plan.plan_id}"
                )
            else:
                logger.warning(
                    f"⚠️ Could not assign machine '{machine.asset_name}' to any stages. "
                    f"Check Machinery_Product_Mapping configuration."
                )
            
            return {
                'success': stages_assigned > 0,
                'stages_assigned': stages_assigned,
                'stages_skipped': stages_skipped,
                'total_stages': planning_stages.count()
            }
        
        except Exception as e:
            logger.error(f"Error auto-assigning machines: {str(e)}", exc_info=True)
            return {
                'success': False,
                'error': str(e),
                'stages_assigned': 0
            }
    
    def _assign_all_stages_machinery_from_master(self, production_plan):
        """
        Assign machinery to EVERY stage from Product Master's Machinery_Product_Mapping.
        Use when product has multiple stages with different machines per stage so that
        stage 2, 3, etc. get their mapped machinery (not just the single allocated machine).
        
        Args:
            production_plan: Production_Plan object
        
        Returns:
            dict with stages_assigned count
        """
        try:
            planning_stages = Planning_WF.objects.filter(
                user=self.user,
                prod_plan=production_plan
            ).order_by('pwf_step_number')
            
            if not planning_stages.exists():
                return {'stages_assigned': 0}
            
            stages_assigned = 0

            for plan_stage in planning_stages:
                # Find Production_WF (master stage) by item ref and step name
                master_stage = Production_WF.objects.filter(
                    user=self.user,
                    **_item_filter(production_plan),
                    pwf_step=plan_stage.pwf_step
                ).first()

                if not master_stage:
                    continue

                # Get all machinery mapped to this stage (inv_item + legacy PM)
                product_anchor = production_plan.inv_item or production_plan.prod_master
                if not product_anchor:
                    continue
                mappings = _machinery_mappings_for_product(self.user, product_anchor).filter(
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
                        current.add(mach)
                        stages_assigned += 1
            
            if stages_assigned > 0:
                logger.info(
                    f"✅ Assigned machinery from product master to all stages for plan {production_plan.plan_id}"
                )
            return {'stages_assigned': stages_assigned}
        
        except Exception as e:
            logger.error(f"Error assigning machinery from master: {str(e)}", exc_info=True)
            return {'stages_assigned': 0}
    
    @transaction.atomic
    def schedule_complete_order(self, order, buffer_days=2, enable_parallel_production=True):
        """
        Complete end-to-end scheduling for an order
        NOW WITH TRANSACTION SAFETY for concurrent orders
        
        Steps:
        1. Validate order
        2. Check material availability
        3. Plan semi-finished goods production if needed
        4. Optimize finished goods production (single/multi-machine)
        5. Create production plan(s)
        6. Calculate realistic delivery date
        
        Args:
            order: Orders object
            buffer_days: Days to add after production for delivery prep (default: 2)
            enable_parallel_production: Enable multi-machine scheduling (default: True)
        
        Returns:
            dict: Complete scheduling result with delivery date
        """
        try:
            logger.info(f"=" * 80)
            logger.info(f"🔒 STARTING TRANSACTIONAL SCHEDULING FOR: {order.order_name}")
            logger.info(f"Product: {_item_name(order)}")
            logger.info(f"Quantity: {order.order_quantity}")

            # Check pool availability summary for this product
            try:
                capable_machines = self.multi_machine_scheduler.get_all_capable_machines(
                    order.inv_item or order.prod_master
                )
                pools = [m for m in capable_machines if m.machinery.is_pool]

                if pools:
                    logger.info(f"Found {len(pools)} capable pool(s):")
                    for mapping in pools:
                        pool = mapping.machinery
                        validation = self.multi_machine_scheduler.validate_pool_allocation_request(
                            machinery_pool=pool,
                            quantity=order.order_quantity,
                            prod_master=order.inv_item or order.prod_master
                        )
                        
                        logger.info(
                            f"  • {pool.asset_name}: "
                            f"{validation['available_machines']}/{validation['total_machines']} machines available, "
                            f"Needs {validation['machines_needed']}, "
                            f"Status: {'✅ CAN ALLOCATE' if validation['can_allocate'] else '❌ INSUFFICIENT'}"
                        )
            except Exception as pool_check_error:
                logger.warning(f"Could not perform pool pre-check: {str(pool_check_error)}")
            
            logger.info(f"=" * 80)
            
            # Step 1: Validate order
            validation = self.validate_order_for_scheduling(order)
            if not validation['valid']:
                logger.error(f"Validation failed: {validation['error']}")
                return {
                    'success': False,
                    'stage': 'validation',
                    'error': validation['error'],
                    'action_required': validation.get('action_required')
                }
            
           
            
            # Step 2: Check material availability
            logger.info("Step 1: Checking material availability...")
            material_check = self.material_checker.check_material_availability_for_product(
                order.inv_item or order.prod_master,
                order.order_quantity
            )

            logger.info(f"Material check result: All ready = {material_check['all_stages_ready']}")
            
            # Step 3: Handle insufficient materials
            semi_finished_plans = []
            production_start_date = timezone.now().date()
            
            if not material_check['all_stages_ready']:
                logger.info("Step 2: Materials insufficient, checking semi-finished goods...")
                
                insufficient = material_check['insufficient_materials']
                logger.info(f"Found {len(insufficient)} insufficient materials")
                
                # Separate raw materials from semi-finished goods
                raw_materials = []
                semi_finished = []
                
                for m in insufficient:
                    material_type = (m.get('material_type') or '').strip().lower()
                    if 'semi' in material_type:
                        semi_finished.append(m)
                        logger.info(f"  - Semi-Finished: {m['material_name']} (shortage: {m['shortage_qty']})")
                    else:
                        raw_materials.append(m)
                        logger.info(f"  - Raw Material: {m['material_name']} (shortage: {m['shortage_qty']})")
                
                logger.info(f"Categorized: {len(raw_materials)} raw materials, {len(semi_finished)} semi-finished goods")
                
                # NEW: Handle raw material shortages with procurement
                procurement_items = []
                if raw_materials:
                    logger.warning(f"Raw material shortage detected: {len(raw_materials)} items")
                    
                    # Create procurement tracking for each missing raw material
                    for rm in raw_materials:
                        procurement_items.append({
                            'material_name': rm['material_name'],
                            'material': rm['material'],
                            'shortage_qty': rm['shortage_qty'],
                            'unit': rm['unit'],
                            'required_by': production_start_date - timedelta(days=2),  # 2 days before production
                            'status': 'Procurement Needed'
                        })
                        
                        logger.warning(
                            f"  Procurement needed: {rm['material_name']} - "
                            f"{rm['shortage_qty']} {rm['unit']} by {production_start_date - timedelta(days=2)}"
                        )
                    
                    # DON'T FAIL - Continue with production scheduling
                    # Production will be marked as "Pending Materials"
                    logger.info("Continuing with production scheduling despite raw material shortages...")
                    
                    # ACTUALLY CREATE THE PROCUREMENT REQUIREMENTS
                    try:
                        created_procurement = self.create_procurement_requirements(procurement_items, order)
                        logger.info(f"✅ Created {len(created_procurement)} procurement requirements")
                    except Exception as proc_error:
                        logger.error(f"❌ Failed to create procurement requirements: {str(proc_error)}")
                        created_procurement = []
                else:
                    created_procurement = []

                    
                # Plan semi-finished goods production
                if semi_finished:
                    from flow.sfg_validation import validate_semi_finished_mapping_before_planning

                    block = validate_semi_finished_mapping_before_planning(
                        order,
                        self.user,
                        self.indent_service,
                        semi_finished,
                    )
                    if block:
                        return block

                    logger.info(f"Planning production for {len(semi_finished)} semi-finished goods...")
                    
                    semi_result = self.semi_finished_planner.plan_all_insufficient_semi_finished_goods(
                        semi_finished,
                        production_start_date,
                        order=order  # ✅ Pass the order through
                    )
                    
                    if not semi_result['success']:
                        logger.error("Failed to plan semi-finished goods")
                        
                        # Collect error details for logging
                        error_details = []
                        if semi_result.get('failed_plans'):
                            for failed in semi_result['failed_plans']:
                                material_name = failed.get('material_name', 'Unknown')
                                error = failed.get('error', 'Unknown error')
                                error_details.append(f"{material_name}: {error}")
                        
                        detailed_error = '; '.join(error_details) if error_details else semi_result.get('error', 'Unknown error')
                        
                        logger.warning(
                            f"⚠️ Semi-finished planning had issues: {detailed_error}"
                        )
                        
                        # DON'T FAIL - Continue with main production planning
                        # Mark that there are semi-finished issues
                        semi_finished_plans = []
                        has_semi_finished_issues = True
                    else:
                        semi_finished_plans = semi_result['semi_finished_plans']
                        has_semi_finished_issues = False
                        
                        # ========== CRITICAL FIX: Better tracking of stock vs production ==========
                        # Analyze which plans were from stock vs actual production
                        stock_fulfilled_count = 0
                        production_scheduled_count = 0
                        
                        for plan in semi_finished_plans:
                            if plan.get('fulfilled_from_stock', False):
                                stock_fulfilled_count += 1
                            else:
                                production_scheduled_count += 1
                        
                        logger.info(
                            f"✅ Semi-finished goods handled: "
                            f"{stock_fulfilled_count} from stock, "
                            f"{production_scheduled_count} production scheduled"
                        )
                        
                        # Update production start date to after semi-finished completion
                        # Only if actual production was scheduled (not just stock fulfillment)
                        if production_scheduled_count > 0:
                            production_start_date = semi_result['latest_completion_date']
                            logger.info(
                                f"📅 Production start date updated to {production_start_date} "
                                f"(after semi-finished production completion)"
                            )
                        else:
                            logger.info(
                                f"📅 Production start date unchanged (all semi-finished from stock)"
                            )
                        
                        logger.info(
                            f"✅ Semi-finished goods planned: {len(semi_finished_plans)} total. "
                            f"Latest completion: {production_start_date}"
                        )
                else:
                    semi_finished_plans = []
                    has_semi_finished_issues = False
            
            # ========== CRITICAL FIX: CREATE PRODUCTION INDENT ==========
            # Step 3.5: Create production indent and handle stock commitment
            logger.info("Step 3: Creating production indent for main order...")
            
            indent_result = self.indent_service.create_indent_for_order(order, use_buffer_stock=True)
            
            if not indent_result['success']:
                logger.error(f"Failed to create indent: {indent_result['error']}")
                return {
                    'success': False,
                    'stage': 'indent_creation',
                    'error': indent_result['error'],
                    'semi_finished_plans': semi_finished_plans
                }
            
            # Check if order is completely fulfilled from stock
            if indent_result.get('fulfilled_from_stock'):
                logger.info("✅ Order FULLY fulfilled from existing stock. No production needed.")
                
                return {
                    'success': True,
                    'fulfilled_from_stock': True,
                    'indent': indent_result['indent'],
                    'stock_commitment': indent_result.get('commitment'),
                    'message': f'Order {order.order_name} fulfilled from existing stock',
                    'delivery_date': timezone.now().date() + timedelta(days=buffer_days),
                    'semi_finished_plans': semi_finished_plans,
                    'production_plans': [],
                    'requires_production': False
                }
            
            # Get production quantity from indent (order_qty - stock_used)
            production_quantity = float(indent_result['indent'].indent_quantity)
            stock_used = float(order.order_quantity) - production_quantity
            
            logger.info(
                f"✅ Production indent created: {indent_result['indent'].indent_code}"
            )
            logger.info(
                f"   Stock used: {stock_used} | Production needed: {production_quantity}"
            )
            
            # If partial stock was used, log the commitment
            if indent_result.get('commitment'):
                logger.info(
                    f"   Stock commitment created: {indent_result['commitment'].committed_quantity} units reserved"
                )
            
            # Step 4: Optimize finished goods production schedule
            logger.info("Step 4: Optimizing finished goods production schedule...")

            optimal_schedule = self.multi_machine_scheduler.optimize_production_schedule(
                order.prod_master,
                production_quantity,  # ✅ Use indent quantity, not order quantity
                production_start_date,
                enable_parallel=enable_parallel_production
            )
            
            if not optimal_schedule['success']:
                logger.error(f"Failed to create production schedule: {optimal_schedule.get('error')}")
                return {
                    'success': False,
                    'stage': 'production_scheduling',
                    'error': optimal_schedule.get('error'),
                    'semi_finished_plans': semi_finished_plans
                }
            
            logger.info(
                f"✅ Optimal schedule created: {optimal_schedule['strategy']} strategy, "
                f"completes on {optimal_schedule['total_completion_date']}"
            )
            
            # Step 5: Create production plan(s)
            logger.info("Step 4: Creating production plan(s)...")
            
            created_plans = self._create_production_plans_from_schedule(
                order,
                optimal_schedule
            )
            
            if not created_plans['success']:
                return {
                    'success': False,
                    'stage': 'plan_creation',
                    'error': created_plans.get('error'),
                    'semi_finished_plans': semi_finished_plans
                }
            
            # ========== NEW: LINK PRODUCTION PLAN TO INDENT ==========
            # Step 5.5: Link the production plan to the indent
            if created_plans['plans']:
                main_production_plan = created_plans['plans'][0]  # Get first production plan
                
                try:
                    link_result = self.indent_service.link_production_plan_to_indent(
                        indent=indent_result['indent'],
                        production_plan=main_production_plan
                    )
                    
                    if link_result['success']:
                        logger.info("✅ Production plan linked to indent successfully")
                    else:
                        logger.warning(f"Failed to link production plan to indent: {link_result.get('error')}")
                        
                except Exception as link_error:
                    logger.error(f"Error linking production plan to indent: {str(link_error)}")
            
            # Step 7: Calculate delivery date
            production_completion_date = optimal_schedule['total_completion_date']
            delivery_date = production_completion_date + timedelta(days=buffer_days)
            
            logger.info(f"✅ Delivery date calculated: {delivery_date} (buffer: {buffer_days} days)")
            
            # Step 8: Update order delivery date (optional)
            try:
                order.delivery_date = delivery_date
                order.save(update_fields=['delivery_date'])
                logger.info(f"✅ Order delivery date updated to {delivery_date}")
            except Exception as e:
                logger.warning(f"Could not update order delivery date: {str(e)}")
            
            # Prepare final result
            result = {
                'success': True,
                'message': f'Order scheduled successfully. Delivery date: {delivery_date}',
                'order_id': order.id,
                'order_name': order.order_name,
                
                # Indent & Stock tracking
                'indent': indent_result['indent'],
                'indent_code': indent_result['indent'].indent_code,
                'indent_quantity': production_quantity,
                'stock_used': stock_used,
                'stock_commitment': indent_result.get('commitment'),
                'fulfilled_from_stock': False,
                'requires_production': True,
                
                # Material planning
                'materials_ready': material_check['all_stages_ready'],
                'semi_finished_plans': semi_finished_plans,
                'num_semi_finished_plans': len(semi_finished_plans),
                'has_semi_finished_issues': has_semi_finished_issues if 'has_semi_finished_issues' in locals() else False,
                
                # Procurement tracking
                'raw_material_procurement': created_procurement if 'created_procurement' in locals() else [],
                'num_procurement_items': len(created_procurement) if 'created_procurement' in locals() else 0,
                'has_material_shortage': len(created_procurement) > 0 if 'created_procurement' in locals() else False,
                
                # Production schedule
                'production_strategy': optimal_schedule['strategy'],
                'production_plans': created_plans['plans'],
                'num_production_plans': len(created_plans['plans']),
                
                # Dates
                'production_start_date': production_start_date,
                'production_completion_date': production_completion_date,
                'delivery_date': delivery_date,
                'buffer_days': buffer_days,
                
                # Machine allocation
                'machine_allocations': optimal_schedule['machines'],
                
                # Comparison (if multi-machine was evaluated)
                'schedule_comparison': optimal_schedule.get('comparison'),
                
                # Timeline summary
                'timeline': {
                    'today': timezone.now().date(),
                    'semi_finished_completion': semi_result['latest_completion_date'] if semi_finished_plans else None,
                    'production_start': production_start_date,
                    'production_completion': production_completion_date,
                    'delivery': delivery_date,
                    'total_lead_time_days': (delivery_date - timezone.now().date()).days
                }
            }
            
            logger.info(f"=" * 80)
            logger.info(f"✅ ORDER SCHEDULING COMPLETE")
            logger.info(f"Order: {order.order_name}")
            logger.info(f"Strategy: {optimal_schedule['strategy']}")
            logger.info(f"Semi-finished plans: {len(semi_finished_plans)}")
            logger.info(f"Production plans: {len(created_plans['plans'])}")
            logger.info(f"Delivery date: {delivery_date}")
            logger.info(f"Total lead time: {result['timeline']['total_lead_time_days']} days")
            logger.info(f"=" * 80)
            
            return result
        
        except Exception as e:
            logger.error(f"Error in complete order scheduling: {str(e)}", exc_info=True)
            return {
                'success': False,
                'stage': 'unknown',
                'error': f'Scheduling failed: {str(e)}'
            }
    
    def create_procurement_requirements(self, procurement_items, order):
        """
        Create procurement requirements for missing raw materials
        
        Args:
            procurement_items: List of materials needing procurement
            order: Order object for reference
        
        Returns:
            List of created procurement records
        """
        try:
            from flow.models import Requirements  # Your existing procurement model
            
            created_requirements = []
            
            for item in procurement_items:
                try:
                    required_by = item.get('required_by') or (timezone.now().date() + timedelta(days=2))

                    # Create procurement requirement
                    requirement = Requirements.objects.create(
                        user=self.user,
                        order=order,
                        inv_item=item['material'],
                        req_name=f"Auto-Generated: {item['material_name']} for {order.order_name}",
                        req_number=1,
                        inv_cat=item['material'].inv_cat if hasattr(item['material'], 'inv_cat') else None,
                        req_quantity=item['shortage_qty'],
                        unit=item['unit'],
                        req_type='Dynamic',
                        action='To Be Ordered'
                    )
                    
                    created_requirements.append({
                        'requirement': requirement,
                        'material_name': item['material_name'],
                        'quantity': item['shortage_qty'],
                        'required_by': required_by
                    })
                    
                    logger.info(
                        f"✅ Created procurement requirement for {item['material_name']}: "
                        f"{item['shortage_qty']} {item['unit']}"
                    )
                
                except Exception as e:
                    logger.error(f"Failed to create procurement for {item['material_name']}: {str(e)}")
            
            return created_requirements
        
        except Exception as e:
            logger.error(f"Error creating procurement requirements: {str(e)}", exc_info=True)
            return []
    
    # File: Spout/advanced_scheduler.py (UPDATE the _create_production_plans_from_schedule method)

    @transaction.atomic
    def _create_production_plans_from_schedule(self, order, optimal_schedule, production_quantity=None):
        """
        Create production plan(s) from optimized schedule.
        NOW SUPPORTS INDENT-BASED PRODUCTION QUANTITY with correct key mapping
        
        Args:
            order: Orders object
            optimal_schedule: dict from optimize_production_schedule()
            production_quantity: Override quantity (for indent-based production). If None, uses order.order_quantity
        
        Returns:
            dict: Creation results
        """
        try:
            # Use production_quantity if provided (indent-based), otherwise use full order quantity
            quantity_to_produce = production_quantity if production_quantity is not None else order.order_quantity
            
            logger.info(f"Creating production plans for {quantity_to_produce} units")
            
            created_plans = []
            strategy = optimal_schedule.get('strategy', 'unknown')
            
            # Get machine data - try both 'machines' and 'machine_allocations' keys
            machines_data = optimal_schedule.get('machines') or optimal_schedule.get('machine_allocations', [])
            
            if not machines_data:
                logger.error("No machines data found in optimal_schedule")
                logger.debug(f"Available keys: {optimal_schedule.keys()}")
                return {
                    'success': False,
                    'error': 'No machine data found in schedule'
                }
            
            logger.info(f"Found {len(machines_data)} machine(s) in schedule")
            
            if strategy == 'single_machine':
                # Single machine handles entire production
                machine_data = machines_data[0]
                
                # Convert the machine_data to machine_allocation format
                machine_allocation = {
                    'machine': machine_data.get('machine'),
                    'allocated_quantity': quantity_to_produce,
                    'start_date': machine_data.get('start_date'),
                    'completion_date': machine_data.get('completion_date'),
                    'duration_info': {
                        'total_days': machine_data.get('duration_days', 0),
                        'total_hours': machine_data.get('duration_days', 0) * 8  # Rough estimate
                    },
                    'is_pool': machine_data.get('is_pool', False),
                    'machines_allocated': machine_data.get('machines_allocated', 1),
                    'schedule': machine_data.get('schedule', None)
                }
                
                plan = self._create_single_production_plan(
                    order=order,
                    machine_allocation=machine_allocation,
                    quantity=quantity_to_produce,
                    start_date=machine_allocation['start_date']
                )
                
                if plan:
                    created_plans.append(plan)
                    logger.info(f"✅ Single machine plan created: {plan.plan_id}")
            
            elif strategy == 'parallel_production':
                # Multiple machines work in parallel
                for idx, machine_data in enumerate(machines_data, 1):
                    machine_allocation = {
                        'machine': machine_data.get('machine'),
                        'allocated_quantity': machine_data.get('quantity', quantity_to_produce / len(machines_data)),
                        'start_date': machine_data.get('start_date'),
                        'completion_date': machine_data.get('completion_date'),
                        'duration_info': {
                            'total_days': machine_data.get('duration_days', 0)
                        },
                        'is_pool': machine_data.get('is_pool', False),
                        'machines_allocated': machine_data.get('machines_allocated', 1),
                        'schedule': machine_data.get('schedule', None)
                    }
                    
                    plan = self._create_single_production_plan(
                        order=order,
                        machine_allocation=machine_allocation,
                        quantity=machine_allocation['allocated_quantity'],
                        start_date=machine_allocation['start_date'],
                        batch_number=idx
                    )
                    
                    if plan:
                        created_plans.append(plan)
                        logger.info(f"✅ Parallel plan {idx} created: {plan.plan_id}")
            
            elif strategy == 'pool_allocation':
                # Machine pool handles production
                machine_data = machines_data[0]
                
                pool_allocation = {
                    'pool': machine_data.get('machine'),
                    'machines_allocated': machine_data.get('machines_allocated', 1),
                    'start_date': machine_data.get('start_date'),
                    'completion_date': machine_data.get('completion_date'),
                    'duration_info': {
                        'total_days': machine_data.get('duration_days', 0)
                    },
                    'schedule': machine_data.get('schedule', None)
                }
                
                plan = self._create_pool_production_plan(
                    order=order,
                    pool_allocation=pool_allocation,
                    quantity=quantity_to_produce,
                    start_date=pool_allocation['start_date']
                )
                
                if plan:
                    created_plans.append(plan)
                    logger.info(f"✅ Pool allocation plan created: {plan.plan_id}")
            
            else:
                logger.error(f"Unknown production strategy: {strategy}")
                return {
                    'success': False,
                    'error': f'Unknown strategy: {strategy}'
                }
            
            if not created_plans:
                logger.error("No production plans were created")
                return {
                    'success': False,
                    'error': 'Failed to create any production plans'
                }
            
            logger.info(f"✅ Successfully created {len(created_plans)} production plan(s)")
            
            return {
                'success': True,
                'production_plans': created_plans,
                'num_plans': len(created_plans),
                'strategy': strategy
            }
        
        except Exception as e:
            logger.error(f"Error creating production plans: {str(e)}", exc_info=True)
            return {
                'success': False,
                'error': str(e)
            }

    def _create_single_production_plan(self, order, machine_allocation, quantity, start_date, batch_number=None):
        """
        Create a single production plan for a machine.
        NOW ACCEPTS CUSTOM QUANTITY (from indent) with better null checking
        
        Args:
            order: Orders object
            machine_allocation: dict with machine and scheduling info
            quantity: Quantity to produce (from indent, not order)
            start_date: Production start date
            batch_number: Optional batch number for parallel production
        
        Returns:
            Production_Plan object or None
        """
        try:
            machine = machine_allocation.get('machine')
            
            # Validate machine exists
            if not machine:
                logger.error("No machine found in machine_allocation")
                logger.debug(f"machine_allocation content: {machine_allocation}")
                
                # Try to find a capable machine as fallback
                from spout.models import Machinery_Product_Mapping
                
                mapping = Machinery_Product_Mapping.objects.filter(
                    user=self.user,
                    **_item_filter(order),
                    is_active=True
                ).first()

                if mapping:
                    machine = mapping.machinery
                    logger.warning(f"Using fallback machine from mapping: {machine.asset_name}")
                else:
                    logger.error(f"No machinery mapping found for {_item_name(order)}")
                    return None

            is_pool = machine_allocation.get('is_pool', False) or (hasattr(machine, 'is_pool') and machine.is_pool)
            machines_allocated = machine_allocation.get('machines_allocated', 1)

            # Generate plan name
            plan_name = f"{_item_name(order)} - {start_date.strftime('%Y-%m-%d')}"
            if batch_number:
                plan_name += f" - Batch {batch_number}"
            
            # Get completion date
            completion_date = machine_allocation.get('completion_date')
            if not completion_date:
                # Calculate rough completion date if not provided
                duration_days = machine_allocation.get('duration_info', {}).get('total_days', 7)
                completion_date = start_date + timedelta(days=int(duration_days))
            
            # Create production plan
            production_plan = Production_Plan.objects.create(
                user=self.user,
                prod_master=order.prod_master,
                inv_item=order.inv_item,
                plan_name=plan_name,
                capacity=quantity,
                unit=order.prod_master.unit if (order.prod_master and hasattr(order.prod_master, 'unit')) else 'No',
                date=start_date,
                action='Pending',
                prod_type='Made-to-Order',

                # Pool allocation fields
                allocated_machinery=machine,
                machines_allocated_from_pool=machines_allocated if is_pool else 0,
                is_pool_allocation=is_pool,
                pool_allocation_schedule=machine_allocation.get('schedule', None),
                
                # Scheduling metadata
                estimated_completion_date=completion_date,
                estimated_duration_days=machine_allocation.get('duration_info', {}).get('total_days', 0),
                is_scheduled=True,
                total_machines_assigned=machines_allocated if is_pool else 1,
                scheduling_metadata={
                    'scheduled_machine': machine.asset_name,
                    'machine_id': machine.id,
                    'is_pool': is_pool,
                    'machines_allocated': machines_allocated,
                    'start_date': str(start_date),
                    'completion_date': str(completion_date),
                    'duration_days': float(machine_allocation.get('duration_info', {}).get('total_days', 0)),
                    'scheduled_by': 'AdvancedProductionScheduler',
                    'scheduled_at': str(timezone.now()),
                    'order_code': order.order_code,
                    'indent_based': True,
                    'production_quantity': float(quantity)
                }
            )
            
            logger.info(
                f"Created production plan {production_plan.plan_id}: "
                f"{quantity} units on {machine.asset_name}"
            )
            
            # Create Dist_plan to link order to production
            try:
                dist_plan = Dist_plan.objects.create(
                    user=self.user,
                    prod_plan=production_plan,
                    order=order,
                    qty=quantity,
                    unit=production_plan.unit,
                    status='Pending' 
                )
                logger.info(f"Created Dist_plan linking order {order.order_code} to plan {production_plan.plan_id}")

                try:
                    from spout.functions import create_bom_for_dist_plan
                    bom_result = create_bom_for_dist_plan(dist_plan)
                    if bom_result['success']:
                        logger.info(f"✅ BOM created: {bom_result['message']}")
                    else:
                        logger.warning(f"⚠️ BOM not created: {bom_result['message']}")
                except Exception as bom_error:
                    logger.error(f"BOM creation failed: {str(bom_error)}")

            except Exception as dist_error:
                logger.error(f"Failed to create Dist_plan: {str(dist_error)}")
            
            # ========== NEW: CREATE SEQUENTIAL PLANNING STAGES ==========
            try:
                existing_stages = Planning_WF.objects.filter(prod_plan=production_plan)
    
                if existing_stages.exists():
                    logger.info(
                        f"Planning_WF stages already exist ({existing_stages.count()}), skipping duplicate creation"
                    )
                    stage_result = {
                        'success': True,
                        'stages_created': 0,
                        'production_completion_date': production_plan.estimated_completion_date,
                        'total_days': 0
                    }
                else:
                    logger.info(f"Creating Planning_WF stages for plan {production_plan.plan_id}")
                    stage_result = self.stage_scheduler.create_sequential_planning_stages(
                        production_plan=production_plan,
                        production_start_date=start_date
                        )
                
                if stage_result['success']:
                    logger.info(
                        f"✅ Created {stage_result['stages_created']} sequential stages. "
                        f"Production completes: {stage_result['production_completion_date']}"
                    )
                    
                    # Update production plan with actual completion date from stages
                    production_plan.estimated_completion_date = stage_result['production_completion_date']
                    production_plan.estimated_duration_days = stage_result['total_days']
                    production_plan.save(update_fields=['estimated_completion_date', 'estimated_duration_days'])
                    
                else:
                    logger.warning(f"Failed to create sequential stages: {stage_result.get('error')}")
                    
            except Exception as stage_error:
                logger.error(f"Error creating sequential stages: {str(stage_error)}", exc_info=True)
            
            # Auto-assign machine to stages
            try:
                assignment_result = self._auto_assign_machines_to_stages(production_plan, machine)
                if assignment_result['success']:
                    logger.info(f"Auto-assigned machine to {assignment_result['stages_assigned']} stages")
            except Exception as assign_error:
                logger.error(f"Failed to auto-assign machines: {str(assign_error)}")
            
            # Assign machinery for ALL stages from product master (fixes stage 2+ not showing in resources)
            try:
                self._assign_all_stages_machinery_from_master(production_plan)
            except Exception as master_assign_error:
                logger.error(f"Failed to assign machinery from master: {str(master_assign_error)}")
            
            return production_plan
        
        except Exception as e:
            logger.error(f"Error creating single production plan: {str(e)}", exc_info=True)
            return None

    
    def _create_pool_production_plan(self, order, pool_allocation, quantity, start_date):
        """
        Create a production plan for pool allocation.
        NOW ACCEPTS CUSTOM QUANTITY (from indent)
        
        Args:
            order: Orders object
            pool_allocation: dict with pool and scheduling info
            quantity: Quantity to produce (from indent)
            start_date: Production start date
        
        Returns:
            Production_Plan object or None
        """
        try:
            pool = pool_allocation['pool']
            machines_allocated = pool_allocation['machines_allocated']
            
            # Create production plan
            production_plan = Production_Plan.objects.create(
                user=self.user,
                prod_master=order.prod_master,
                inv_item=order.inv_item,
                plan_name=f"{order.order_name} - Pool Production",
                capacity=quantity,  # Use indent quantity
                unit=order.prod_master.unit if (order.prod_master and hasattr(order.prod_master, 'unit')) else 'No',
                date=start_date,
                action='Pending',
                prod_type='Made-to-Order',
                
                # Pool allocation fields
                allocated_machinery=pool,
                machines_allocated_from_pool=machines_allocated,
                is_pool_allocation=True,
                pool_allocation_schedule=pool_allocation.get('schedule', None),
                
                # Scheduling metadata
                estimated_completion_date=pool_allocation.get('completion_date'),
                estimated_duration_days=pool_allocation.get('duration_info', {}).get('total_days', 0),
                is_scheduled=True,
                total_machines_assigned=machines_allocated,
                scheduling_metadata={
                    'scheduled_pool': pool.asset_name,
                    'pool_id': pool.id,
                    'is_pool': True,
                    'machines_allocated': machines_allocated,
                    'start_date': str(start_date),
                    'completion_date': str(pool_allocation.get('completion_date', start_date)),
                    'duration_days': float(pool_allocation.get('duration_info', {}).get('total_days', 0)),
                    'scheduled_by': 'AdvancedProductionScheduler',
                    'scheduled_at': str(timezone.now()),
                    'order_code': order.order_code,
                    'indent_based': True,  # NEW FLAG
                    'production_quantity': float(quantity)  # NEW: Track actual production quantity
                }
            )
            
            logger.info(
                f"Created pool production plan {production_plan.plan_id}: "
                f"{quantity} units using {machines_allocated} machines from pool {pool.asset_name}"
            )
            
            # Create Dist_plan
            try:
                dist_plan = Dist_plan.objects.create(
                    user=self.user,
                    prod_plan=production_plan,
                    order=order,
                    qty=quantity,  # Use indent quantity
                    unit=production_plan.unit,
                    status='Pending' 
                )
                logger.info(f"Created Dist_plan for pool allocation")

                try:
                    from spout.functions import create_bom_for_dist_plan
                    bom_result = create_bom_for_dist_plan(dist_plan)
                    if bom_result['success']:
                        logger.info(f"✅ BOM created: {bom_result['message']}")
                    else:
                        logger.warning(f"⚠️ BOM not created: {bom_result['message']}")
                except Exception as bom_error:
                    logger.error(f"BOM creation failed: {str(bom_error)}")
                    
            except Exception as dist_error:
                logger.error(f"Failed to create Dist_plan: {str(dist_error)}")
            
            # ========== NEW: CREATE SEQUENTIAL PLANNING STAGES ==========
            try:
                stage_result = self.stage_scheduler.create_sequential_planning_stages(
                    production_plan=production_plan,
                    production_start_date=start_date
                )
                
                if stage_result['success']:
                    logger.info(
                        f"✅ Created {stage_result['stages_created']} sequential stages. "
                        f"Production completes: {stage_result['production_completion_date']}"
                    )
                    
                    # Update production plan with actual completion date from stages
                    production_plan.estimated_completion_date = stage_result['production_completion_date']
                    production_plan.estimated_duration_days = stage_result['total_days']
                    production_plan.save(update_fields=['estimated_completion_date', 'estimated_duration_days'])
                    
                else:
                    logger.warning(f"Failed to create sequential stages: {stage_result.get('error')}")
                    
            except Exception as stage_error:
                logger.error(f"Error creating sequential stages: {str(stage_error)}", exc_info=True)
            
            # Auto-assign pool to stages
            try:
                assignment_result = self._auto_assign_machines_to_stages(production_plan, pool)
                if assignment_result['success']:
                    logger.info(f"Auto-assigned pool to {assignment_result['stages_assigned']} stages")
            except Exception as assign_error:
                logger.error(f"Failed to auto-assign pool: {str(assign_error)}")
            
            # Assign machinery for ALL stages from product master (fixes stage 2+ not showing in resources)
            try:
                self._assign_all_stages_machinery_from_master(production_plan)
            except Exception as master_assign_error:
                logger.error(f"Failed to assign machinery from master: {str(master_assign_error)}")
            
            return production_plan
        
        except Exception as e:
            logger.error(f"Error creating pool production plan: {str(e)}", exc_info=True)
            return None


    
    def get_order_scheduling_summary(self, order):
        """
        Get a summary of order's current scheduling status
        
        Args:
            order: Orders object
        
        Returns:
            dict: Scheduling summary
        """
        try:
            # Check validation
            validation = self.validate_order_for_scheduling(order)
            
            if not validation['valid']:
                return {
                    'can_schedule': False,
                    'reason': validation['error'],
                    'action_required': validation.get('action_required')
                }
            
            # Check existing plans
            existing = self.check_existing_production_plan(order)
            
            if existing['exists']:
                return {
                    'can_schedule': False,
                    'reason': 'Production plan already exists',
                    'existing_plan': existing
                }
            
            # Check materials
            material_check = self.material_checker.check_material_availability_for_product(
                order.inv_item or order.prod_master,
                order.order_quantity
            )

            # Estimate lead time
            test_schedule = self.multi_machine_scheduler.optimize_production_schedule(
                order.inv_item or order.prod_master,
                order.order_quantity,
                timezone.now().date(),
                enable_parallel=True
            )

            if test_schedule['success']:
                estimated_delivery = test_schedule['total_completion_date'] + timedelta(days=2)
                lead_time = (estimated_delivery - timezone.now().date()).days
            else:
                estimated_delivery = None
                lead_time = None

            return {
                'can_schedule': True,
                'materials_ready': material_check['all_stages_ready'],
                'insufficient_materials': material_check['insufficient_materials'],
                'num_workflow_stages': Production_WF.objects.filter(
                    user=self.user,
                    **_item_filter(order)
                ).count(),
                'num_capable_machines': Machinery_Product_Mapping.objects.filter(
                    user=self.user,
                    **_item_filter(order),
                    is_active=True
                ).count(),
                'estimated_delivery_date': estimated_delivery,
                'estimated_lead_time_days': lead_time
            }
        
        except Exception as e:
            logger.error(f"Error getting scheduling summary: {str(e)}", exc_info=True)
            return {
                'can_schedule': False,
                'error': str(e)
            }


# Convenience function for easy access
# File: Spout/advanced_scheduler.py
# Find this function (around line 1000-1020) and REPLACE IT COMPLETELY:

def schedule_order_for_production(order, user, buffer_days=2, enable_parallel=True, use_buffer_stock=True):
    """
    Complete order-to-production automation with indent creation.
    THIS IS THE MAIN ENTRY POINT - DO NOT call schedule_complete_order!

    When AgentSettings.production_agent_enabled=True the Production Agent runs first.
    On any agent failure the function falls through to the original hardcoded logic below.

    Args:
        order: Orders object
        user: User object
        buffer_days: Days to add after production for delivery (default: 2)
        enable_parallel: Enable multi-machine scheduling (default: True)
        use_buffer_stock: Respect min_stock as buffer (default: True)

    Returns:
        dict: Complete scheduling result
    """
    try:
        logger.info("=" * 100)
        logger.info(f"🚀 STARTING INDENT-BASED ORDER SCHEDULING")
        logger.info(f"Order: {order.order_code} - {order.order_name}")
        logger.info(f"Product: {_item_name(order)}")
        logger.info(f"Quantity: {order.order_quantity}")
        logger.info("=" * 100)

        # STEP 1: CREATE PRODUCTION INDENT
        logger.info("📋 STEP 1: Creating Production Indent...")

        from flow.indent_service import ProductionIndentService
        
        indent_service = ProductionIndentService(user)
        indent_result = indent_service.create_indent_for_order(
            order=order,
            use_buffer_stock=use_buffer_stock
        )
        
        if not indent_result['success']:
            logger.error(f"❌ Indent creation failed: {indent_result.get('error')}")
            return {
                'success': False,
                'stage': 'indent_creation',
                'error': indent_result.get('error'),
                'order_id': order.id
            }
        
        indent = indent_result['indent']
        logger.info(f"✅ Indent created: {indent.indent_code}")
        logger.info(f"   Order Qty: {indent.order_quantity} {indent.unit}")
        logger.info(f"   Indent Qty: {indent.indent_quantity} {indent.unit}")
        logger.info(f"   Free Stock: {indent.free_stock} {indent.unit}")
        
        # STEP 2: CHECK IF CAN FULFILL FROM STOCK
        if indent_result.get('fulfilled_from_stock'):
            logger.info("🎉 Order fulfilled from stock! NO PRODUCTION NEEDED!")
            
            try:
                order.del_status = 'Ready'
                order.delivery_date = timezone.now().date() + timedelta(days=1)
                order.save(update_fields=['del_status', 'delivery_date'])
                
                indent_service.create_stock_commitment(indent, production_plan=None)
                
                logger.info(f"✅ Order {order.order_code} marked Ready - NO PRODUCTION PLAN CREATED")
                
            except Exception as e:
                logger.error(f"Error updating order: {str(e)}")
            
            return {
                'success': True,
                'fulfilled_from_stock': True,
                'indent': indent,
                'indent_code': indent.indent_code,
                'message': 'Order fulfilled from stock. NO production required.',
                'delivery_date': order.delivery_date,
                'order_id': order.id
            }
        
        # STEP 3: PRODUCTION REQUIRED
        logger.info(f"🏭 Production required for {indent.indent_quantity} {indent.unit}")
        
        scheduler = AdvancedProductionScheduler(user)
        production_quantity = indent.indent_quantity
        
        # Validate
        validation = scheduler.validate_order_for_scheduling(order)
        if not validation['valid']:
            return {
                'success': False,
                'error': validation['error'],
                'indent': indent
            }
        
        # Check materials
        material_check = scheduler.material_checker.check_material_availability_for_product(
            order.inv_item or order.prod_master,
            production_quantity
        )

        # Handle material shortages
        semi_finished_plans = []
        production_start_date = timezone.now().date()
        created_procurement = []

        if not material_check['all_stages_ready']:
            insufficient = material_check['insufficient_materials']
            raw_materials = [m for m in insufficient if m['material_type'] != 'Semi-Finished Goods']
            semi_finished = [m for m in insufficient if m['material_type'] == 'Semi-Finished Goods']

            if raw_materials:
                try:
                    created_procurement = scheduler.create_procurement_requirements(raw_materials, order)
                except:
                    pass

            if semi_finished:
                from flow.sfg_validation import validate_semi_finished_mapping_before_planning

                block = validate_semi_finished_mapping_before_planning(
                    order, user, indent_service, semi_finished
                )
                if block:
                    block["indent"] = indent
                    return block

                semi_result = scheduler.semi_finished_planner.plan_all_insufficient_semi_finished_goods(
                    semi_finished,
                    production_start_date,
                    order=order
                )

                if semi_result['success']:
                    semi_finished_plans = semi_result['semi_finished_plans']
                    production_start_date = semi_result['latest_completion_date']

        # Optimize schedule
        optimal_schedule = scheduler.multi_machine_scheduler.optimize_production_schedule(
            order.inv_item or order.prod_master,
            production_quantity,
            production_start_date,
            enable_parallel=enable_parallel
        )
        
        if not optimal_schedule['success']:
            return {
                'success': False,
                'error': optimal_schedule.get('error'),
                'indent': indent
            }
        
        # Create production plans
        created_plans = scheduler._create_production_plans_from_schedule(
            order,
            optimal_schedule,
            production_quantity=production_quantity
        )
        
        if not created_plans['success']:
            return {
                'success': False,
                'error': created_plans.get('error'),
                'indent': indent
            }
        
        production_plans = created_plans['production_plans']
        main_plan = production_plans[0] if production_plans else None
        
        # Link indent to plan
        if main_plan:
            indent.mark_production_scheduled(main_plan)
            if indent.free_stock > 0:
                indent_service.create_stock_commitment(indent, main_plan)
        
        # Calculate delivery
        production_completion_date = optimal_schedule['total_completion_date']
        delivery_date = production_completion_date + timedelta(days=buffer_days)
        
        order.delivery_date = delivery_date
        order.save(update_fields=['delivery_date'])
        
        logger.info("=" * 100)
        logger.info(f"🎉 SCHEDULING COMPLETE - Production plan created for {production_quantity} units")
        logger.info("=" * 100)
        
        return {
            'success': True,
            'message': f'Order scheduled. Delivery: {delivery_date}',
            'indent': indent,
            'indent_code': indent.indent_code,
            'production_plans': production_plans,
            'num_production_plans': len(production_plans),
            'semi_finished_plans': semi_finished_plans,
            'num_semi_finished_plans': len(semi_finished_plans),
            'delivery_date': delivery_date,
            'fulfilled_from_stock': False,
            'requires_production': True
        }
    
    except Exception as e:
        logger.error(f"❌ CRITICAL ERROR: {str(e)}", exc_info=True)
        return {
            'success': False,
            'error': str(e)
        }


def apply_manual_production_plan_schedule(plan, user, enable_parallel=False):
    """
    Run the same material + semi-finished + machine optimization path as order scheduling,
    then update an existing manual Production_Plan in place (no customer order / indent).

    This is used by "Add Production Job" when the user selects an Inv_Item and capacity.
    """
    from types import SimpleNamespace

    if not plan or not plan.inv_item:
        return {'success': False, 'error': 'Select an inventory item'}

    try:
        scheduler = AdvancedProductionScheduler(user)
        item = plan.inv_item

        qty = plan.capacity
        if qty is None or float(qty) <= 0:
            return {'success': False, 'error': 'Capacity must be greater than 0'}

        shim = SimpleNamespace(
            inv_item=item,
            prod_master=getattr(plan, 'prod_master', None),
            order_code='MANUAL-PLAN',
            order_name=getattr(item, 'item_name', 'Manual plan'),
            order_quantity=qty,
        )

        validation = scheduler.validate_order_for_scheduling(shim)
        if not validation.get('valid'):
            return {'success': False, 'error': validation.get('error', 'Validation failed')}

        ensure_res = ensure_manual_production_plan_stages_and_machinery(plan, strict=False)
        if not ensure_res.get('success'):
            return {
                'success': False,
                'error': ensure_res.get('error', 'Could not create planning stages for this item'),
            }

        start_date = plan.date or timezone.now().date()
        production_start_date = start_date

        try:
            sf_dep = plan_semi_finished_dependencies_for_manual_inputs(
                user,
                item,
                qty,
                production_start_date,
                order=None,
            )
            if sf_dep.get('success') and sf_dep.get('latest_completion_date'):
                production_start_date = sf_dep['latest_completion_date']
            elif not sf_dep.get('success'):
                # Align with order scheduling: continue even if semi planning fails; log for ops.
                logger.warning(
                    'Manual plan semi-finished dependency planning: %s',
                    sf_dep.get('error', 'unknown'),
                )
        except Exception as semi_error:
            logger.warning(
                f"Manual plan semi-finished planning: {str(semi_error)}",
                exc_info=True,
            )

        optimal = scheduler.multi_machine_scheduler.optimize_production_schedule(
            item,
            qty,
            production_start_date,
            enable_parallel=enable_parallel,
        )
        if not optimal.get('success'):
            return {'success': False, 'error': optimal.get('error', 'Scheduling failed')}

        strategy = optimal.get('strategy', 'single_machine')
        machines_data = optimal.get('machines') or []
        if not machines_data:
            return {'success': False, 'error': 'No machine allocation in schedule'}

        if len(machines_data) > 1:
            machines_data = [machines_data[0]]
            strategy = 'single_machine'

        md = machines_data[0]
        machine = md.get('machine')
        if not machine:
            return {'success': False, 'error': 'No machine in optimized schedule'}

        is_pool = bool(
            md.get('is_pool', False)
            or (getattr(machine, 'is_pool', False))
        )
        machines_allocated = int(md.get('machines_allocated', 1) or 1)
        completion = md.get('completion_date')
        duration = md.get('duration_days', 0) or 0
        sched_start = md.get('start_date', production_start_date)
        pool_sched = md.get('schedule')

        plan.allocated_machinery = machine
        plan.machines_allocated_from_pool = machines_allocated if is_pool else 0
        plan.is_pool_allocation = is_pool
        plan.pool_allocation_schedule = pool_sched if is_pool else None
        plan.date = sched_start
        plan.estimated_completion_date = completion
        plan.estimated_duration_days = duration
        plan.is_scheduled = True
        prior_meta = dict(plan.scheduling_metadata or {})
        plan.scheduling_metadata = {
            **prior_meta,
            'scheduled_machine': machine.asset_name,
            'machine_id': machine.id,
            'is_pool': is_pool,
            'machines_allocated': machines_allocated,
            'start_date': str(sched_start),
            'completion_date': str(completion) if completion else '',
            'duration_days': float(duration or 0),
            'scheduled_by': 'ManualProductionJob',
            'scheduled_at': str(timezone.now()),
            'strategy': strategy,
            'source': 'manual_production_job',
            'manual_inv_item_stage_ensure': {
                'stages_created': ensure_res.get('stages_created'),
                'stages_total': ensure_res.get('stages_total'),
                'machines_assigned': ensure_res.get('machines_assigned'),
                'missing_mapping_stages': ensure_res.get('missing_mapping_stages') or [],
            },
        }
        plan.save()

        try:
            scheduler._auto_assign_machines_to_stages(plan, machine)
        except Exception as assign_error:
            logger.warning(f"Manual plan stage auto-assign: {str(assign_error)}")

        try:
            scheduler._assign_all_stages_machinery_from_master(plan)
        except Exception as master_error:
            logger.warning(f"Manual plan master machinery assign: {str(master_error)}")

        try:
            plan.update_machine_count()
        except Exception:
            pass

        return {
            'success': True,
            'strategy': strategy,
            'message': 'Production plan scheduled',
        }
    except Exception as e:
        logger.error(f"apply_manual_production_plan_schedule: {str(e)}", exc_info=True)
        return {'success': False, 'error': str(e)}