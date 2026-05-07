from collections import defaultdict
from datetime import date, timedelta
from django.db.models import Sum, F, Q
from decimal import Decimal
from .models import Requirements, Master_order_requirements,Inv_item_batches, Inv_Item



def get_procurement_data(user, include_low_stock=True, time_period=None):
    """
    Main function to gather all procurement requirements including low stock items.
    
    Args:
        user: The user object for filtering data
        include_low_stock: Boolean to include items below minimum stock
        time_period: Filter requirements by date range ('week', 'month', 'quarter', or None for all)
    
    Returns:
        dict: Contains indents_data, sku_not_created_items, statistics, and capital_timeline
    """
    
    # Calculate date filters based on time period
    today = date.today()
    date_filter = None
    
    if time_period == 'week':
        date_filter = today - timedelta(days=7)
    elif time_period == 'month':
        date_filter = today - timedelta(days=30)
    elif time_period == 'quarter':
        date_filter = today - timedelta(days=90)
    
    # Get requirements with optional date filtering
    requirements_query = Requirements.objects.filter(
        user=user,
        action__in=['Pending', 'To Be Ordered']
    )
    
    master_requirements_query = Master_order_requirements.objects.filter(
        user=user,
        action__in=['Pending', 'To Be Ordered']
    )
    
    if date_filter:
        requirements_query = requirements_query.filter(created__gte=date_filter)
        master_requirements_query = master_requirements_query.filter(created__gte=date_filter)
    
    requirements = requirements_query.order_by('-created')
    master_requirements = master_requirements_query.order_by('-created')
    
    # Process requirements
    indent_groups, sku_not_created_items = process_requirements(
        user, requirements, master_requirements
    )
    
    # Include low stock items if requested
    if include_low_stock:
        low_stock_items = get_low_stock_items(user)
        indent_groups = merge_low_stock_with_indents(indent_groups, low_stock_items)
    
    # Calculate capital requirements
    capital_data = calculate_capital_requirements(indent_groups)
    
    # Generate timeline data for graphs
    capital_timeline = generate_capital_timeline(user)
    
    # Prepare final indents data
    indents_data = prepare_indents_data(indent_groups)
    
    # Calculate statistics
    statistics = {
        'total_requirements': requirements.count() + master_requirements.count(),
        'total_indent_items': len(indents_data),
        'sku_not_created': len(sku_not_created_items),
        'total_capital_required': capital_data['total_required'],
        'total_capital_deployed': capital_data['total_deployed'],
        'urgent_items': sum(1 for item in indents_data if item['is_urgent']),
        'low_stock_items': sum(1 for item in indents_data if item['is_low_stock'])
    }
    
    return {
        'indents_data': indents_data,
        'sku_not_created_items': sku_not_created_items,
        'statistics': statistics,
        'capital_timeline': capital_timeline,
        'capital_data': capital_data
    }


def process_requirements(user, requirements, master_requirements):
    """
    Process both regular and master requirements to create indent groups.
    """
    indent_groups = defaultdict(lambda: {
        'order_quantity': 0,
        'current_stock': 0,
        'indent_quantity': 0,
        'similarity_score': 0,
        'most_similar_item_name': '',
        'most_similar_item': None,
        'capital_required': Decimal('0'),
        'capital_deployed': Decimal('0'),
        'min_stock_level': 0,
        'is_low_stock': False,
        'is_urgent': False,
        'expected_delivery_date': None,
        'requirements': [],  # Track individual requirements
        'unit_price': Decimal('0'),
        'supplier_info': None
    })
    
    sku_not_created_items = []
    
    # Process regular requirements
    for requirement in requirements:
        most_similar_item, similarity_score = requirement.match_inventory_item(user)
        
        if similarity_score < 0.55:
            sku_not_created_items.append({
                'requirement': requirement,
                'required_quantity': requirement.req_quantity,
                'req_name': requirement.req_name,
                'unit': requirement.unit,
                'suggested_item': "Not Found",
                'similarity_score': round(similarity_score, 2),
                'created_date': requirement.created,
                'priority': getattr(requirement, 'priority', 'Normal')
            })
            continue
        
        item_key = most_similar_item.item_name
        indent_groups[item_key]['order_quantity'] += requirement.req_quantity
        indent_groups[item_key]['requirements'].append({
            'type': 'regular',
            'object': requirement,
            'quantity': requirement.req_quantity
        })
        
        # Set stock and item info only once per item
        if indent_groups[item_key]['current_stock'] == 0:
            batch_stock = Inv_item_batches.objects.filter(
                inv_item=most_similar_item
            ).aggregate(total_batch_stock=Sum('quantity'))['total_batch_stock'] or 0
            
            current_stock = most_similar_item.current_stock + batch_stock if similarity_score >= 0.6 else 0
            indent_groups[item_key]['current_stock'] = current_stock
            indent_groups[item_key]['min_stock_level'] = getattr(most_similar_item, 'min_stock_level', 0)
            indent_groups[item_key]['unit_price'] = getattr(most_similar_item, 'unit_price', Decimal('0'))
            
            # Get supplier info if available
            if hasattr(most_similar_item, 'preferred_supplier'):
                indent_groups[item_key]['supplier_info'] = {
                    'name': most_similar_item.preferred_supplier.name,
                    'lead_time': getattr(most_similar_item.preferred_supplier, 'lead_time_days', 7)
                }
        
        if indent_groups[item_key]['most_similar_item'] is None:
            indent_groups[item_key]['similarity_score'] = similarity_score
            indent_groups[item_key]['most_similar_item_name'] = most_similar_item.item_name
            indent_groups[item_key]['most_similar_item'] = most_similar_item
    
    # Process master requirements
    for master_req in master_requirements:
        most_similar_item, similarity_score = master_req.match_inventory_master_item(user)
        
        if similarity_score < 0.55:
            sku_not_created_items.append({
                'requirement': master_req,
                'required_quantity': master_req.ord_req_quantity,
                'suggested_item': "Not Found",
                'req_name': master_req.ord_req_name,
                'unit': master_req.unit,
                'similarity_score': round(similarity_score, 2),
                'created_date': master_req.created,
                'priority': getattr(master_req, 'priority', 'Normal')
            })
            continue
        
        item_key = most_similar_item.item_name
        indent_groups[item_key]['order_quantity'] += master_req.ord_req_quantity
        indent_groups[item_key]['requirements'].append({
            'type': 'master',
            'object': master_req,
            'quantity': master_req.ord_req_quantity
        })
        
        # Set stock and item info only once per item
        if indent_groups[item_key]['current_stock'] == 0:
            batch_stock = Inv_item_batches.objects.filter(
                inv_item=most_similar_item
            ).aggregate(total_batch_stock=Sum('quantity'))['total_batch_stock'] or 0
            
            current_stock = most_similar_item.current_stock + batch_stock if similarity_score >= 0.6 else 0
            indent_groups[item_key]['current_stock'] = current_stock
            indent_groups[item_key]['min_stock_level'] = getattr(most_similar_item, 'min_stock_level', 0)
            indent_groups[item_key]['unit_price'] = getattr(most_similar_item, 'unit_price', Decimal('0'))
            
            # Get supplier info if available
            if hasattr(most_similar_item, 'preferred_supplier'):
                indent_groups[item_key]['supplier_info'] = {
                    'name': most_similar_item.preferred_supplier.name,
                    'lead_time': getattr(most_similar_item.preferred_supplier, 'lead_time_days', 7)
                }
        
        if indent_groups[item_key]['most_similar_item'] is None:
            indent_groups[item_key]['similarity_score'] = similarity_score
            indent_groups[item_key]['most_similar_item_name'] = most_similar_item.item_name
            indent_groups[item_key]['most_similar_item'] = most_similar_item
    
    return indent_groups, sku_not_created_items


def get_low_stock_items(user):
    """
    Get all inventory items that are below their minimum stock level.
    """
    low_stock_items = []
    
    # Assuming you have a model like Inventory_items with min_stock_level field
    inventory_items = Inv_Item.objects.filter(
        user=user,
        current_stock__lt=F('min_stock_level')
    ).select_related('preferred_supplier')
    
    for item in inventory_items:
        batch_stock = Inv_item_batches.objects.filter(
            inv_item=item
        ).aggregate(total_batch_stock=Sum('quantity'))['total_batch_stock'] or 0
        
        total_stock = item.current_stock + batch_stock
        
        if total_stock < item.min_stock:
            shortage_quantity = item.min_stock - total_stock
            
            # Calculate reorder quantity (could be based on EOQ or reorder level)
            reorder_quantity = max(
                shortage_quantity,
                getattr(item, 'reorder_quantity', shortage_quantity * 1.5)
            )
            
            low_stock_items.append({
                'item': item,
                'current_stock': total_stock,
                'min_stock_level': item.min_stock,
                'shortage_quantity': shortage_quantity,
                'reorder_quantity': reorder_quantity,
                'unit_price': getattr(item, 'unit_price', Decimal('0')),
                'supplier_info': {
                    'name': item.preferred_supplier.name if hasattr(item, 'preferred_supplier') else None,
                    'lead_time': getattr(item.preferred_supplier, 'lead_time_days', 7) if hasattr(item, 'preferred_supplier') else 7
                }
            })
    
    return low_stock_items


def merge_low_stock_with_indents(indent_groups, low_stock_items):
    """
    Merge low stock items with existing indent groups.
    """
    for low_stock in low_stock_items:
        item = low_stock['item']
        item_key = item.item_name
        
        if item_key not in indent_groups:
            # Create new indent group for low stock item
            indent_groups[item_key] = {
                'order_quantity': low_stock['reorder_quantity'],
                'current_stock': low_stock['current_stock'],
                'indent_quantity': low_stock['reorder_quantity'],
                'similarity_score': 1.0,  # Perfect match since it's from inventory
                'most_similar_item_name': item.item_name,
                'most_similar_item': item,
                'capital_required': Decimal('0'),
                'capital_deployed': Decimal('0'),
                'min_stock_level': low_stock['min_stock_level'],
                'is_low_stock': True,
                'is_urgent': True,
                'expected_delivery_date': None,
                'requirements': [],
                'unit_price': low_stock['unit_price'],
                'supplier_info': low_stock['supplier_info']
            }
        else:
            # Update existing indent group
            indent_groups[item_key]['is_low_stock'] = True
            indent_groups[item_key]['is_urgent'] = True
            # Adjust order quantity if needed to meet minimum stock
            min_required = low_stock['min_stock_level'] - low_stock['current_stock']
            if indent_groups[item_key]['order_quantity'] < min_required:
                indent_groups[item_key]['order_quantity'] = min_required
    
    return indent_groups


def calculate_capital_requirements(indent_groups):
    """
    Calculate capital requirements for all indent groups.
    """
    total_capital_required = Decimal('0')
    total_capital_deployed = Decimal('0')
    
    for item_key, group in indent_groups.items():
        indent_quantity = max(group['order_quantity'] - group['current_stock'], 0)
        group['indent_quantity'] = indent_quantity
        
        # Calculate capital required
        unit_price = group['unit_price']
        group['capital_required'] = Decimal(str(indent_quantity)) * unit_price
        
        # Calculate expected delivery date based on supplier lead time
        if group['supplier_info'] and group['supplier_info']['lead_time']:
            group['expected_delivery_date'] = date.today() + timedelta(
                days=group['supplier_info']['lead_time']
            )
        
        # Mark as urgent if low stock or high priority requirements
        if group['is_low_stock'] or group['current_stock'] < group['order_quantity'] * 0.2:
            group['is_urgent'] = True
        
        total_capital_required += group['capital_required']
        
        # Capital deployed could be based on existing orders or partial payments
        # This is a placeholder - adjust based on your business logic
        if hasattr(group['most_similar_item'], 'orders_in_progress'):
            group['capital_deployed'] = Decimal('0')  # Calculate from actual orders
            total_capital_deployed += group['capital_deployed']
    
    return {
        'total_required': total_capital_required,
        'total_deployed': total_capital_deployed,
        'total_pending': total_capital_required - total_capital_deployed
    }


def generate_capital_timeline(user):
    """
    Generate capital requirement timeline for graphs (1 week, 30 days, 90 days).
    """
    timeline_data = {
        'week': {'labels': [], 'capital_required': [], 'capital_deployed': []},
        'month': {'labels': [], 'capital_required': [], 'capital_deployed': []},
        'quarter': {'labels': [], 'capital_required': [], 'capital_deployed': []}
    }
    
    today = date.today()
    
    # Weekly timeline (7 days)
    for i in range(7):
        day = today + timedelta(days=i)
        timeline_data['week']['labels'].append(day.strftime('%b %d'))
        
        # Calculate capital for this day
        day_capital = calculate_capital_for_date(user, day)
        timeline_data['week']['capital_required'].append(float(day_capital['required']))
        timeline_data['week']['capital_deployed'].append(float(day_capital['deployed']))
    
    # Monthly timeline (30 days, weekly intervals)
    for week in range(5):
        week_start = today + timedelta(weeks=week)
        timeline_data['month']['labels'].append(f'Week {week + 1}')
        
        # Calculate capital for this week
        week_capital = calculate_capital_for_period(
            user, 
            week_start, 
            week_start + timedelta(days=6)
        )
        timeline_data['month']['capital_required'].append(float(week_capital['required']))
        timeline_data['month']['capital_deployed'].append(float(week_capital['deployed']))
    
    # Quarterly timeline (90 days, monthly intervals)
    for month in range(3):
        month_start = today + timedelta(days=month * 30)
        timeline_data['quarter']['labels'].append(f'Month {month + 1}')
        
        # Calculate capital for this month
        month_capital = calculate_capital_for_period(
            user,
            month_start,
            month_start + timedelta(days=29)
        )
        timeline_data['quarter']['capital_required'].append(float(month_capital['required']))
        timeline_data['quarter']['capital_deployed'].append(float(month_capital['deployed']))
    
    return timeline_data


def calculate_capital_for_date(user, target_date):
    """
    Calculate capital requirements for a specific date.
    """
    # This is a simplified calculation - adjust based on your actual data model
    requirements = Requirements.objects.filter(
        user=user,
        action__in=['Pending', 'To Be Ordered'],
        expected_date=target_date  # Assuming you have an expected_date field
    )
    
    capital_required = Decimal('0')
    capital_deployed = Decimal('0')
    
    for req in requirements:
        # Calculate based on your pricing logic
        item, _ = req.match_inventory_item(user)
        if item:
            price = getattr(item, 'unit_price', Decimal('0'))
            capital_required += price * req.req_quantity
    
    return {
        'required': capital_required,
        'deployed': capital_deployed
    }


def calculate_capital_for_period(user, start_date, end_date):
    """
    Calculate capital requirements for a date range.
    """
    requirements = Requirements.objects.filter(
        user=user,
        action__in=['Pending', 'To Be Ordered'],
        expected_date__range=[start_date, end_date]
    )
    
    capital_required = Decimal('0')
    capital_deployed = Decimal('0')
    
    for req in requirements:
        item, _ = req.match_inventory_item(user)
        if item:
            price = getattr(item, 'unit_price', Decimal('0'))
            capital_required += price * req.req_quantity
    
    # Add master requirements
    master_requirements = Master_order_requirements.objects.filter(
        user=user,
        action__in=['Pending', 'To Be Ordered'],
        expected_date__range=[start_date, end_date]
    )
    
    for master_req in master_requirements:
        item, _ = master_req.match_inventory_master_item(user)
        if item:
            price = getattr(item, 'unit_price', Decimal('0'))
            capital_required += price * master_req.ord_req_quantity
    
    return {
        'required': capital_required,
        'deployed': capital_deployed
    }


def prepare_indents_data(indent_groups):
    """
    Prepare final indents data for display.
    """
    indents_data = []
    
    for item_key, group in indent_groups.items():
        indents_data.append({
            'item_name': group['most_similar_item_name'],
            'item': group['most_similar_item'],
            'order_quantity': group['order_quantity'],
            'current_stock': group['current_stock'],
            'indent_quantity': group['indent_quantity'],
            'similarity_score': round(group['similarity_score'], 2),
            'capital_required': group['capital_required'],
            'capital_deployed': group['capital_deployed'],
            'is_low_stock': group['is_low_stock'],
            'is_urgent': group['is_urgent'],
            'expected_delivery_date': group['expected_delivery_date'],
            'supplier_info': group['supplier_info'],
            'min_stock_level': group['min_stock_level'],
            'unit_price': group['unit_price'],
            'requirements_count': len(group['requirements'])
        })
    
    # Sort by urgency and capital required
    indents_data.sort(key=lambda x: (not x['is_urgent'], -x['capital_required']))
    
    return indents_data




