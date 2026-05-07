from .models import Bill_of_materials, Additional_cost, Dist_plan, prod_output
from flow.models import Master_requirements, Requirements, Inv_Item, Product_Master, Orders, Master_order_requirements, Inv_item_batches, BatchWithdrawalRecord
import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity
from .models import (
    Production_Plan,
    Planning_WF,
    Assign_Resources,
    Quality_prod_param,
    Quality_Master,
    Quality_parameter,
    Production_WF,
    Machinery_Product_Mapping,
)
from django.db import IntegrityError, transaction
from django.core.exceptions import ObjectDoesNotExist
from django.contrib import messages
from django.utils import timezone
from django.db.models import Sum, F, FloatField, ExpressionWrapper, Avg, Prefetch
from collections import defaultdict
from decimal import Decimal, InvalidOperation

import logging
logger = logging.getLogger(__name__)

def create_bill_of_materials(job):
    if job.inv_item:
        item_filter = {'parent_item': job.inv_item}
    else:
        item_filter = {'prod_master': job.prod_master}
    master_requirements = Master_requirements.objects.filter(user=job.user, **item_filter)
    aggregated_bom = {}
    for req in master_requirements:
        matched_item = req.component_item or req.inv_item
        if not matched_item:
            continue
        if job.bom_cal == 'Capacity':  
            adjusted_quantity = job.capacity / req.rule_capacity * req.req_quantity
        else:
            if req.standard_output > 0:
                adjusted_quantity = job.capacity * (req.req_quantity / req.standard_output)
            else:
                adjusted_quantity = job.capacity * req.req_quantity
        try:
            bom_item_code = req.code_name.code_name
        except AttributeError:
            bom_item_code = req.req_name
        key = matched_item.id
        if key not in aggregated_bom:
            aggregated_bom[key] = {
                'item': matched_item,
                'item_code': bom_item_code,
                'req_quantity': Decimal('0')
            }
        aggregated_bom[key]['req_quantity'] += Decimal(str(adjusted_quantity))

    for row in aggregated_bom.values():
        existing_bom = Bill_of_materials.objects.filter(
            user=job.user,
            prod_plan=job,
            inv_item=row['item']
        ).first()
        if existing_bom:
            existing_bom.item_code = row['item_code']
            existing_bom.req_quantity = row['req_quantity']
            existing_bom.action = 'Pending'
            existing_bom.save(update_fields=['item_code', 'req_quantity', 'action'])
        else:
            Bill_of_materials.objects.create(
                user=job.user,
                prod_plan=job,  
                inv_item=row['item'],
                item_code=row['item_code'],
                req_quantity=row['req_quantity'],
                action='Pending'
            )



def create_custom_bom(assign):
    custom_requirements = Requirements.objects.filter(order=assign.order)
    
    for req in custom_requirements:
        matched_item, similarity_score = match_inventory_master_item(req, assign.order.user)
        if similarity_score >= 0.9:  
            Bill_of_materials.objects.create(
                user=assign.order.user,
                prod_plan= assign.prod_plan,  
                inv_item=matched_item,
                req_quantity=req.req_quantity,
                action='Pending' 
            )


def create_bom_for_dist_plan(dist_plan):
    """
    Safely create BOM for Dist_plan - handles both MTS and MTO scenarios
    
    Args:
        dist_plan: Dist_plan object (can have order=None for MTS)
    
    Returns:
        dict with success status and message
    """
    try:
        # Scenario 1: MTO (Make-to-Order) - Has an order with custom requirements
        if dist_plan.order is not None:
            # Use only explicit custom material rows.
            # Exclude procurement/helper rows (e.g. "To Be Ordered") from production BOM.
            custom_requirements = Requirements.objects.filter(
                order=dist_plan.order,
                inv_item__isnull=False
            ).exclude(action='To Be Ordered')
            
            if custom_requirements.exists():
                # Use custom requirements from the order
                aggregated_custom_bom = {}
                for req in custom_requirements:
                    try:
                        matched_item, similarity_score = match_inventory_master_item(req, dist_plan.user)
                        
                        if similarity_score >= 0.9:
                            key = matched_item.id
                            if key not in aggregated_custom_bom:
                                aggregated_custom_bom[key] = Decimal('0')
                            aggregated_custom_bom[key] += Decimal(str(req.req_quantity))
                    except Exception as req_error:
                        logger.error(f"Error creating BOM for requirement {req.ord_req_name}: {str(req_error)}")
                        continue

                for item_id, req_qty in aggregated_custom_bom.items():
                    item_obj = Inv_Item.objects.filter(id=item_id, user=dist_plan.user).first()
                    if not item_obj:
                        continue
                    existing_bom = Bill_of_materials.objects.filter(
                        user=dist_plan.user,
                        prod_plan=dist_plan.prod_plan,
                        inv_item=item_obj
                    ).first()
                    if existing_bom:
                        existing_bom.req_quantity = req_qty
                        existing_bom.action = 'Pending'
                        existing_bom.save(update_fields=['req_quantity', 'action'])
                    else:
                        Bill_of_materials.objects.create(
                            user=dist_plan.user,
                            prod_plan=dist_plan.prod_plan,
                            inv_item=item_obj,
                            req_quantity=req_qty,
                            action='Pending'
                        )
                
                # If explicit custom rows exist, they are treated as order-specific BOM override.
                return {
                    'success': True,
                    'message': f'Created BOM from custom requirements for order {dist_plan.order.order_name}'
                }
            
            # If order exists but no custom requirements, fall through to master requirements
        
        # Scenario 2: MTS (Make-to-Stock) OR MTO without custom requirements
        # Use master requirements from product master
        prod_plan = dist_plan.prod_plan
        if prod_plan and (prod_plan.inv_item or prod_plan.prod_master):
            if prod_plan.inv_item:
                _f = {'parent_item': prod_plan.inv_item}
            else:
                _f = {'prod_master': prod_plan.prod_master}
            master_requirements = Master_requirements.objects.filter(user=dist_plan.user, **_f)
            
            if master_requirements.exists():
                aggregated_master_bom = {}
                for req in master_requirements:
                    try:
                        matched_item = req.component_item or req.inv_item
                        if matched_item:
                            # Calculate adjusted quantity based on dist_plan qty
                            if dist_plan.prod_plan.bom_cal == 'Capacity':
                                adjusted_quantity = (dist_plan.qty / req.rule_capacity) * req.req_quantity
                            else:
                                if req.standard_output > 0:
                                    adjusted_quantity = dist_plan.qty * (req.req_quantity / req.standard_output)
                                else:
                                    adjusted_quantity = dist_plan.qty * req.req_quantity
                            
                            try:
                                bom_item_code = req.code_name.code_name
                            except AttributeError:
                                bom_item_code = req.req_name

                            key = matched_item.id
                            if key not in aggregated_master_bom:
                                aggregated_master_bom[key] = {
                                    'item': matched_item,
                                    'item_code': bom_item_code,
                                    'req_quantity': Decimal('0')
                                }
                            aggregated_master_bom[key]['req_quantity'] += Decimal(str(adjusted_quantity))
                    except Exception as req_error:
                        logger.error(f"Error creating BOM for master requirement {req.req_name}: {str(req_error)}")
                        continue

                for row in aggregated_master_bom.values():
                    existing_bom = Bill_of_materials.objects.filter(
                        user=dist_plan.user,
                        prod_plan=dist_plan.prod_plan,
                        inv_item=row['item']
                    ).first()
                    if existing_bom:
                        existing_bom.item_code = row['item_code']
                        existing_bom.req_quantity = row['req_quantity']
                        existing_bom.action = 'Pending'
                        existing_bom.save(update_fields=['item_code', 'req_quantity', 'action'])
                    else:
                        Bill_of_materials.objects.create(
                            user=dist_plan.user,
                            prod_plan=dist_plan.prod_plan,
                            inv_item=row['item'],
                            item_code=row['item_code'],
                            req_quantity=row['req_quantity'],
                            action='Pending'
                        )
                
                return {
                    'success': True,
                    'message': f'Created BOM from master requirements for {prod_plan.inv_item.item_name if prod_plan.inv_item else prod_plan.prod_master.prod_master_name}'
                }
            else:
                return {
                    'success': False,
                    'message': 'No master requirements found for product'
                }
        
        return {
            'success': False,
            'message': 'No valid requirements found to create BOM'
        }
    
    except Exception as e:
        logger.error(f"Error in create_bom_for_dist_plan: {str(e)}", exc_info=True)
        return {
            'success': False,
            'message': f'BOM creation error: {str(e)}'
        }



def match_inventory_master_item(req, user):
    inv_items = Inv_Item.objects.filter(user=user)
    inv_names = [item.item_name for item in inv_items]
    
    if not inv_items.exists():
        return None, 0
    req_name = getattr(req, 'ord_req_name', None) or getattr(req, 'req_name', None)
    if not req_name:
        return None, 0
    vectorizer = TfidfVectorizer().fit_transform([req.req_name] + inv_names)
    vectors = vectorizer.toarray()
    cosine_sim = cosine_similarity(vectors[0:1], vectors[1:])
    similarity_scores = cosine_sim.flatten()
    most_similar_idx = int(similarity_scores.argmax())
    most_similar_item = inv_items[most_similar_idx]

    return most_similar_item, similarity_scores[most_similar_idx]

def match_master_req_item(item, user):
    inv_items = Inv_Item.objects.filter(user=user)
    inv_names = [inv.item_name for inv in inv_items]

    if not inv_items.exists():
        return None, 0

    vectorizer = TfidfVectorizer().fit_transform([item.ord_req_name] + inv_names)
    vectors = vectorizer.toarray()
    cosine_sim = cosine_similarity(vectors[0:1], vectors[1:])
    similarity_scores = cosine_sim.flatten()
    most_similar_idx = int(similarity_scores.argmax())
    most_similar_item = inv_items[most_similar_idx]

    return most_similar_item, similarity_scores[most_similar_idx]


def fetch_previous_plan_resources(request, prod_plan):  # Pass request
    try:
        _f = {'inv_item': prod_plan.inv_item} if prod_plan.inv_item else {'prod_master': prod_plan.prod_master}
        last_plan = Production_Plan.objects.filter(**_f).exclude(plan_id=prod_plan.plan_id).order_by('-created').first()
        if not last_plan:
            messages.warning(request, "No previous data available.")  # Pass request
            return {"warning": "No previous data available."}
        last_assignments = Assign_Resources.objects.filter(prod_plan=last_plan)
        if not last_assignments.exists():
            print("❌ Previous plan has no assignments to copy.")
            messages.warning(request, "No historic data available to fetch.")  # Pass request
            return {"warning": "No historic data available to fetch."}

        # Start transaction
        with transaction.atomic():
            for last_assignment in last_assignments:
                # Get the corresponding step in the new plan
                try:
                    new_step = Planning_WF.objects.get(
                        pwf_step=last_assignment.plan_step.pwf_step,
                        prod_plan=prod_plan
                    )
                except ObjectDoesNotExist:
                    
                    continue

               

                # Check if an assignment already exists
                new_assignment, created = Assign_Resources.objects.filter(
                    user=prod_plan.user,
                    prod_plan=prod_plan,
                    plan_step=new_step
                ).first(), False

                if not new_assignment:
                    new_assignment = Assign_Resources(
                        user=prod_plan.user,
                        prod_plan=prod_plan,
                        plan_step=new_step
                    )
                    created = True

                if created:
                    new_assignment.save()
                    new_assignment.mach.set(last_assignment.mach.all())
                    new_assignment.emp.set(last_assignment.emp.all())

                    new_assignment.save()
                    
                    
                    
                else:
                    print(f"⚠️ Assignment already exists for step {new_step.pwf_step}. Skipping.")

        messages.success(request, "Auto assignments created in just 10 seconds. 15 minutes saved.")  # Pass request
        return {"success": f"Copied {last_assignments.count()} assignments from last plan."}

    except Exception as e:
        print(f"❌ ERROR: {str(e)}")  # DEBUG LOG
        messages.error(request, f"Failed to copy assignments: {str(e)}")  # Pass request
        return {"error": f"Failed to copy assignments: {str(e)}"}
    

def check_production_ready(order):
    master_items = Master_order_requirements.objects.filter(order=order)
    for item in master_items:
        matched_item, similarity_score = match_master_req_item(item, order.user)
        if similarity_score < 0.8:
            return False  # No match found
        required_qty = item.ord_req_quantity
        batch_qty = Inv_item_batches.objects.filter(inv_item=matched_item).aggregate(
            total_batch_stock=Sum('quantity')
        )['total_batch_stock'] or 0
        available_qty = matched_item.current_stock + batch_qty
        if required_qty > available_qty:
            return False  # Not enough stock
    custom_requirements = Requirements.objects.filter(order=order)
    for req in custom_requirements:
        matched_item, similarity_score = match_inventory_master_item(req, order.user)
        if similarity_score < 0.8:
            return False  
        required_qty = req.req_quantity
        batch_qty = Inv_item_batches.objects.filter(inv_item=matched_item).aggregate(
            total_batch_stock=Sum('quantity')
        )['total_batch_stock'] or 0
        available_qty = matched_item.current_stock + batch_qty
        if required_qty > available_qty:
            return False  

    return True


def calculate_production_unit_cost(prod_plan, user):
    withdrawal_records = BatchWithdrawalRecord.objects.filter(
        stock_usage__prod_plan=prod_plan
    )
    bom_cost = withdrawal_records.aggregate(Sum('cost'))['cost__sum'] or 0
    stages = Planning_WF.objects.filter(prod_plan=prod_plan).order_by('pwf_step_number')
    resources = Assign_Resources.objects.filter(prod_plan=prod_plan)
    total_actual_resource_cost = 0 

    for stage in stages:
        stage_resources = resources.filter(plan_step=stage)
        actual_cost = 0
        stage_cost = stage_resources.aggregate(Sum('prod_cost'))['prod_cost__sum'] or 0
        stage.resource_cost = stage_cost
        if stage.actual_tat:
            for resource in stage_resources:
                for employee in resource.emp.all():
                    actual_cost += stage.actual_tat * employee.hourly_rate
        stage.actual_cost = actual_cost
        total_actual_resource_cost += actual_cost
    target_resource_cost = resources.aggregate(Sum('prod_cost'))['prod_cost__sum'] or 0

    other_costs = Additional_cost.objects.filter(prod_plan=prod_plan).order_by('-id')
    total_other_costs = other_costs.aggregate(Sum('total_value'))['total_value__sum'] or 0

    target_output = Dist_plan.objects.filter(prod_plan=prod_plan)
    total_target_output = target_output.aggregate(Sum('qty'))['qty__sum'] or 0

    actual_output = prod_output.objects.filter(dist_plan__prod_plan=prod_plan)
    total_actual_output = actual_output.aggregate(Sum('output_qty'))['output_qty__sum'] or 0

    total_target_cost = bom_cost + target_resource_cost + total_other_costs

    if total_target_output > 0:
        target_cost = total_target_cost/total_target_output
        target_cost = round(target_cost,2)
    else:
        target_cost = 0
    total_actual_cost = bom_cost + total_actual_resource_cost + total_other_costs
    if total_actual_output > 0:
        actual_cost_unit = total_actual_cost/total_actual_output
        actual_cost_unit = round(actual_cost_unit,2)
    else:
        actual_cost_unit = 0

    return withdrawal_records, bom_cost, stages, resources, total_actual_resource_cost, target_resource_cost, other_costs, total_other_costs, target_output, total_target_output, actual_output, total_actual_output, total_target_cost, target_cost, total_actual_cost, actual_cost_unit


def output_unit_cost(prod_plan, user):
    withdrawal_records = BatchWithdrawalRecord.objects.filter(
        stock_usage__prod_plan=prod_plan
    )
    bom_cost = withdrawal_records.aggregate(Sum('cost'))['cost__sum'] or 0
    stages = Planning_WF.objects.filter(prod_plan=prod_plan).order_by('pwf_step_number')
    resources = Assign_Resources.objects.filter(prod_plan=prod_plan)
    total_actual_resource_cost = 0 

    for stage in stages:
        stage_resources = resources.filter(plan_step=stage)
        actual_cost = 0
        stage_cost = stage_resources.aggregate(Sum('prod_cost'))['prod_cost__sum'] or 0
        stage.resource_cost = stage_cost
        if stage.actual_tat:
            for resource in stage_resources:
                for employee in resource.emp.all():
                    actual_cost += stage.actual_tat * employee.hourly_rate
        stage.actual_cost = actual_cost
        total_actual_resource_cost += actual_cost
    target_resource_cost = resources.aggregate(Sum('prod_cost'))['prod_cost__sum'] or 0

    other_costs = Additional_cost.objects.filter(prod_plan=prod_plan).order_by('-id')
    total_other_costs = other_costs.aggregate(Sum('total_value'))['total_value__sum'] or 0

    target_output = Dist_plan.objects.filter(prod_plan=prod_plan)
    total_target_output = target_output.aggregate(Sum('qty'))['qty__sum'] or 0

    actual_output = prod_output.objects.filter(dist_plan__prod_plan=prod_plan)
    total_actual_output = actual_output.aggregate(Sum('output_qty'))['output_qty__sum'] or 0

    total_target_cost = bom_cost + target_resource_cost + total_other_costs

    if total_target_output > 0:
        target_cost = total_target_cost/total_target_output
        target_cost = round(target_cost,2)
    else:
        target_cost = 0
    total_actual_cost = bom_cost + total_actual_resource_cost + total_other_costs
    if total_actual_output > 0:
        actual_cost_unit = Decimal(total_actual_cost) / Decimal(total_actual_output)
        actual_cost_unit = Decimal(round(actual_cost_unit, 2))
    else:
        actual_cost_unit = Decimal('0.00')

    print(f"Unit cost calculated: {actual_cost_unit} (type: {type(actual_cost_unit)})")
    return actual_cost_unit


def update_all_related_batch_prices(prod_plan, unit_cost):
    try:
        batches = Inv_item_batches.objects.filter(prod_plan=prod_plan)
        updated_count = 0
        for batch in batches:
            old_price = batch.new_price
            batch.new_price = float(unit_cost)
            batch.save()
            updated_count += 1
            print(f"Updated batch {batch.id} price from {old_price} to {unit_cost}")
        
        print(f"Updated {updated_count} batches with new unit cost: {unit_cost}")
        return updated_count
    except Exception as e:
        print(f"Error updating batch prices: {e}")
        return 0


def update_production_and_order_statuses(prod_plan):
    try:
        dist_plans = Dist_plan.objects.filter(prod_plan=prod_plan)
        total_plans = dist_plans.count()
        
        if total_plans == 0:
            print(f"No distribution plans found for production plan {prod_plan.plan_id}")
            return False
        
        completed_plans = dist_plans.filter(status='Completed').count()
        
        print(f"Distribution plans: {completed_plans} completed out of {total_plans}")
        
        if completed_plans == total_plans:
            prod_plan.action = 'Completed'
            prod_plan.save()
            print(f"Marked production plan {prod_plan.plan_id} as Completed")
            
            orders_updated = 0
            for dist_plan in dist_plans:
                if dist_plan.order:
                    # Ready = production/output complete; user can create a Delivery Order (DO).
                    # Delivered is set when the DO is posted (see create_delivery_order in Flow.views).
                    dist_plan.order.del_status = 'Ready'
                    dist_plan.order.save(update_fields=['del_status'])
                    orders_updated += 1
            
            print(f"Updated {orders_updated} orders to 'Ready' (Create DO)")
            return True
        
        return False
    
    except Exception as e:
        import traceback
        print(f"Error updating production plan status: {e}")
        print(traceback.format_exc())
        return False
    

def get_unissued_items(plan):
    unissued_items = []
    bom_items = Bill_of_materials.objects.filter(prod_plan=plan, action ='Pending')
    unissued_items = bom_items.count()
    return unissued_items


def get_status_color(status):
    status_colors = {
        'Passed': 'success',
        'Failed': 'danger',
        'Pending': 'warning'
    }
    return status_colors.get(status, 'secondary')
    

def determine_parameter_status(quality_param):
    # Validate input
    if quality_param.final_value is None:
        return 'Pending'
    
    try:
        # Convert values to Decimal for precise comparison
        final_value = Decimal(str(quality_param.final_value))
        floor = Decimal(str(quality_param.floor)) if quality_param.floor is not None else None
        ceiling = Decimal(str(quality_param.ciel)) if quality_param.ciel is not None else None
        
        # Status determination based on rule
        if quality_param.rule == 'Less Than':
            # Value should be strictly less than floor
            return 'Passed' if final_value < ceiling else 'Failed'
        
        elif quality_param.rule == 'Between':
            # Value should be between floor and ceiling (inclusive)
            return 'Passed' if floor <= final_value <= ceiling else 'Failed'
        
        elif quality_param.rule == 'Greater Than':
            # Value should be strictly greater than ceiling
            return 'Passed' if final_value > floor else 'Failed'
        
        elif quality_param.rule == 'Equals':
            # Value should exactly match floor
            return 'Passed' if final_value == ceiling else 'Failed'
        
        # Fallback if no rule matches
        return 'Pending'
    
    except (InvalidOperation, TypeError, ValueError) as e:
        # Log the error for debugging
        print(f"Error determining status for {quality_param.p_name}: {e}")
        return 'Pending'


def _is_semi_finished_shortage(material_row):
    """Match Flow material_checker output and legacy labels used on order scheduling."""
    mt = material_row.get('material_type') or ''
    if mt == 'Semi-Finished Goods':
        return True
    return 'semi' in mt.lower()


def plan_semi_finished_dependencies_for_manual_inputs(
    user,
    inv_item,
    required_quantity,
    required_by_date,
    order=None,
):
    """
    Semi-finished dependency planning for manual MTS/MTO-style plans using Inv_Item (not product master).
    Mirrors order scheduling intent: shortage detection → plan dependent semi-finished production with order=None
    when there is no customer order on the work order.
    """
    try:
        from flow.material_checker import MaterialAvailabilityChecker
        from flow.semi_finished_planner import SemiFinishedPlanner

        if not inv_item:
            return {'success': False, 'planned': 0, 'error': 'Missing inventory item'}

        if required_by_date is None:
            required_by_date = timezone.now().date()

        checker = MaterialAvailabilityChecker(user)
        material_check = checker.check_material_availability_for_product(
            inv_item,
            required_quantity,
        )

        if material_check.get('all_stages_ready'):
            return {'success': True, 'planned': 0, 'semi_finished_plans': []}

        insufficient = material_check.get('insufficient_materials', [])
        semi_finished = [
            m
            for m in insufficient
            if _is_semi_finished_shortage(m)
            and Decimal(str(m.get('shortage_qty', 0))) > 0
        ]
        if not semi_finished:
            return {'success': True, 'planned': 0, 'semi_finished_plans': []}

        planner = SemiFinishedPlanner(user)
        semi_result = planner.plan_all_insufficient_semi_finished_goods(
            semi_finished,
            required_by_date,
            order=order,
        )

        if semi_result.get('success'):
            return {
                'success': True,
                'planned': semi_result.get('total_planned', 0),
                'semi_finished_plans': semi_result.get('semi_finished_plans', []),
                'latest_completion_date': semi_result.get('latest_completion_date'),
            }

        return {
            'success': False,
            'planned': 0,
            'error': semi_result.get('error', 'Semi-finished planning failed'),
            'failed_plans': semi_result.get('failed_plans', []),
        }
    except Exception as e:
        logger.error(
            'Error planning manual semi-finished dependencies from inputs',
            exc_info=True,
        )
        return {'success': False, 'planned': 0, 'error': str(e)}


def plan_semi_finished_dependencies_for_manual_plan(prod_plan):
    """
    Same as plan_semi_finished_dependencies_for_manual_inputs but reads inv_item + qty + date from a saved plan.
    """
    try:
        inv_item = getattr(prod_plan, 'inv_item', None)
        if not prod_plan or not inv_item:
            return {
                'success': False,
                'planned': 0,
                'error': 'Missing production plan or inventory item',
            }

        return plan_semi_finished_dependencies_for_manual_inputs(
            user=prod_plan.user,
            inv_item=inv_item,
            required_quantity=prod_plan.capacity,
            required_by_date=prod_plan.date or timezone.now().date(),
            order=None,
        )
    except Exception as e:
        logger.error(
            'Error planning manual semi-finished dependencies for plan %s: %s',
            getattr(prod_plan, 'plan_id', 'N/A'),
            str(e),
            exc_info=True,
        )
        return {'success': False, 'planned': 0, 'error': str(e)}


def _normalize_pwf_step_name(name):
    if not name:
        return ''
    return str(name).strip().lower()


def assign_machinery_to_plan_stages_for_inv_item(prod_plan):
    """
    Wire Machinery_Product_Mapping to Assign_Resources for each Planning_WF stage.
    Uses inv_item-first resolution (with legacy Product_Master fallback via
    multi_machine_scheduler._machinery_mappings_for_product).
    """
    from spout.multi_machine_scheduler import _machinery_mappings_for_product

    user = prod_plan.user
    inv_item = prod_plan.inv_item
    pm = prod_plan.prod_master
    if not inv_item and not pm:
        return {'machines_assigned': 0, 'missing_mapping_stages': []}

    product_anchor = inv_item or pm

    master_stages_qs = Production_WF.objects.filter(
        user=user,
        **({'inv_item': inv_item} if inv_item else {'prod_master': pm}),
    ).order_by('pwf_step_number')
    if not master_stages_qs.exists() and inv_item:
        pm_match = Product_Master.objects.filter(
            user=user,
            prod_master_name__iexact=inv_item.item_name,
        ).first()
        if pm_match:
            master_stages_qs = Production_WF.objects.filter(
                user=user,
                prod_master=pm_match,
            ).order_by('pwf_step_number')

    plan_stages = Planning_WF.objects.filter(prod_plan=prod_plan).order_by('pwf_step_number')
    if not plan_stages.exists():
        return {'machines_assigned': 0, 'missing_mapping_stages': []}

    master_by_num = {s.pwf_step_number: s for s in master_stages_qs}
    master_by_name = {_normalize_pwf_step_name(s.pwf_step): s for s in master_stages_qs}

    base_mappings_qs = _machinery_mappings_for_product(user, product_anchor)
    product_level = base_mappings_qs.filter(prod_wf__isnull=True).select_related('machinery')

    missing_mapping_stages = []
    machines_assigned = 0

    for plan_stage in plan_stages:
        master_stage = master_by_num.get(plan_stage.pwf_step_number) or master_by_name.get(
            _normalize_pwf_step_name(plan_stage.pwf_step)
        )

        if master_stage:
            stage_mappings = base_mappings_qs.filter(
                prod_wf=master_stage,
                is_active=True,
            ).select_related('machinery')
        else:
            stage_mappings = Machinery_Product_Mapping.objects.none()

        if not stage_mappings.exists():
            stage_mappings = product_level

        if not stage_mappings.exists():
            missing_mapping_stages.append(plan_stage.pwf_step)
            continue

        try:
            assignment, _ = Assign_Resources.objects.get_or_create(
                user=user,
                prod_plan=prod_plan,
                plan_step=plan_stage,
                defaults={'prod_cost': 0},
            )
        except IntegrityError:
            assignment = Assign_Resources.objects.filter(
                user=user,
                prod_plan=prod_plan,
                plan_step=plan_stage,
            ).order_by('-id').first()
            if not assignment:
                raise

        current_machine_ids = set(assignment.mach.values_list('id', flat=True))
        for mapping in stage_mappings:
            if mapping.machinery_id and mapping.machinery_id not in current_machine_ids:
                assignment.mach.add(mapping.machinery_id)
                current_machine_ids.add(mapping.machinery_id)
                machines_assigned += 1

    return {
        'machines_assigned': machines_assigned,
        'missing_mapping_stages': missing_mapping_stages,
    }


def ensure_manual_production_plan_stages_and_machinery(prod_plan, strict=False):
    """
    Manual "+ Production Job" (inv_item–first): ensure Spout workflow exists, sequential
    Planning_WF when missing, machinery on stages, and MTS Dist_plan for the UI tab.
    Does not alter order-driven scheduling or non-manual prod_master flows.
    """
    from types import SimpleNamespace

    if not prod_plan or not getattr(prod_plan, 'inv_item', None):
        if strict:
            raise ValueError('Manual production plan requires an inventory item.')
        return {
            'success': False,
            'stages_created': 0,
            'stages_total': 0,
            'machines_assigned': 0,
            'error': 'inv_item required',
        }

    user = prod_plan.user
    inv_item = prod_plan.inv_item

    try:
        from spout.advanced_scheduler import (
            ensure_production_wf_from_flow_workflow,
            resolve_product_master_for_inv_item,
        )
        from spout.stage_scheduler import SequentialStageScheduler

        pm = prod_plan.prod_master or resolve_product_master_for_inv_item(user, inv_item)
        ensure_production_wf_from_flow_workflow(
            user,
            SimpleNamespace(inv_item=inv_item, prod_master=prod_plan.prod_master),
        )

        master_exists = Production_WF.objects.filter(user=user, inv_item=inv_item).exists()
        if not master_exists and pm:
            master_exists = Production_WF.objects.filter(user=user, prod_master=pm).exists()

        if not master_exists:
            msg = (
                f'No workflow stages for "{inv_item.item_name}". '
                'Define Flow Workflow or Spout Production_WF for this item (or matching product master).'
            )
            if strict:
                raise ValueError(msg)
            return {
                'success': False,
                'stages_created': 0,
                'stages_total': 0,
                'machines_assigned': 0,
                'error': msg,
            }

        plan_stages = Planning_WF.objects.filter(prod_plan=prod_plan).order_by('pwf_step_number')
        created_stages = 0
        if not plan_stages.exists():
            sched = SequentialStageScheduler(user)
            start = prod_plan.date or timezone.now().date()
            stage_result = sched.create_sequential_planning_stages(prod_plan, start)
            if not stage_result.get('success'):
                err = stage_result.get('error', 'Failed to create planning stages')
                if strict:
                    raise ValueError(err)
                return {
                    'success': False,
                    'stages_created': 0,
                    'stages_total': 0,
                    'machines_assigned': 0,
                    'error': err,
                }
            created_stages = int(stage_result.get('stages_created') or 0)
            plan_stages = Planning_WF.objects.filter(prod_plan=prod_plan).order_by('pwf_step_number')

        assign_result = assign_machinery_to_plan_stages_for_inv_item(prod_plan)
        if strict and assign_result['missing_mapping_stages']:
            missing = ', '.join(dict.fromkeys(assign_result['missing_mapping_stages']))
            raise ValueError(
                f'Missing active machine mapping for workflow stages: {missing}.'
            )

        if prod_plan.prod_type == 'Made-to-Stock' and prod_plan.capacity:
            if not Dist_plan.objects.filter(prod_plan=prod_plan).exists():
                dp = Dist_plan.objects.create(
                    user=user,
                    prod_plan=prod_plan,
                    order=None,
                    inv_item=inv_item,
                    qty=prod_plan.capacity,
                    unit=prod_plan.unit or 'No',
                    status='Pending',
                )
                try:
                    bom_result = create_bom_for_dist_plan(dp)
                    if not bom_result.get('success'):
                        logger.warning(
                            'Dist_plan BOM for manual MTS plan %s: %s',
                            prod_plan.plan_id,
                            bom_result.get('message'),
                        )
                except Exception as bom_exc:
                    logger.warning(
                        'create_bom_for_dist_plan failed for manual plan %s: %s',
                        prod_plan.plan_id,
                        bom_exc,
                    )

        return {
            'success': True,
            'stages_created': created_stages,
            'stages_total': plan_stages.count(),
            'machines_assigned': assign_result['machines_assigned'],
            'missing_mapping_stages': assign_result['missing_mapping_stages'],
        }
    except Exception as e:
        logger.error(
            'ensure_manual_production_plan_stages_and_machinery failed for %s: %s',
            getattr(prod_plan, 'plan_id', 'N/A'),
            e,
            exc_info=True,
        )
        if strict:
            raise
        return {
            'success': False,
            'stages_created': 0,
            'stages_total': 0,
            'machines_assigned': 0,
            'error': str(e),
        }