import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity
import pandas as pd
from sklearn.model_selection import train_test_split
from sklearn.ensemble import RandomForestRegressor
import joblib  
from datetime import datetime
from decimal import Decimal
from django.db.models import Sum, F, Q
from difflib import SequenceMatcher
import re



# Function to calculate similarity based on customer and order name
def find_similar_orders(new_order, past_orders):
    order_names = [order.order_name for order in past_orders]
    customer_names = [order.customer.cust_comname if order.customer else '' for order in past_orders]
    combined_orders = [f"{order_name} {customer_name}" for order_name, customer_name in zip(order_names, customer_names)]
    new_order_combined = new_order_combined = f"{new_order.order_name} {new_order.customer.cust_comname if new_order.customer else ''}"
    vectorizer = TfidfVectorizer().fit_transform(combined_orders + [new_order_combined])
    
    similarity_scores = cosine_similarity(vectorizer[-1], vectorizer[:-1]).flatten()

    most_similar_index = np.argmax(similarity_scores)
    most_similar_score = similarity_scores[most_similar_index]

    most_similar_index = int(most_similar_index)

    return most_similar_index, most_similar_score


def availability_of_stock(inv_item):
    try:
        stock = inv_item.current_stock
        from .models import Inv_Item, Inv_item_batches
        batch_stock = Inv_item_batches.objects.filter(inv_item=inv_item).aggregate(total_batch_stock=Sum('quantity'))['total_batch_stock'] or 0
        total_available_stock = stock + batch_stock
    except Exception as e:
        print(f"Error calculating available inventory: {str(e)}")

    return total_available_stock


def detect_duplicates_ml(new_items, user, threshold=0.8):
    from .models import Inv_Item
    existing_items = Inv_Item.objects.filter(user=user).values('id', 'item_code', 'item_name', 'inv_cat__inv_category', 'unit')
    existing_df = pd.DataFrame(list(existing_items))
    
    if existing_df.empty:
        return {}
    
    # Create a combined text field for better similarity detection
    existing_df['combined_text'] = existing_df.apply(
        lambda row: f"{row['item_name']} {row.get('inv_cat__inv_category', '')} {row.get('unit', '')}", 
        axis=1
    )
    
    # Prepare new items in similar format
    new_items_df = pd.DataFrame(new_items)
    new_items_df['combined_text'] = new_items_df.apply(
        lambda row: f"{row.get('Item_Name', '')} {row.get('Category', '')} {row.get('Unit', '')}", 
        axis=1
    )
    
    # Create TF-IDF vectors
    all_texts = list(existing_df['combined_text']) + list(new_items_df['combined_text'])
    vectorizer = TfidfVectorizer(analyzer='word', stop_words='english')
    tfidf_matrix = vectorizer.fit_transform(all_texts)
    
    # Split the matrix back into existing and new items
    existing_vectors = tfidf_matrix[:len(existing_df)]
    new_vectors = tfidf_matrix[len(existing_df):]
    
    # Calculate similarity
    similarity_matrix = cosine_similarity(new_vectors, existing_vectors)
    
    potential_matches = {}
    
    for idx, row in enumerate(similarity_matrix):
        # Find indices where similarity is above threshold
        similar_indices = np.where(row >= threshold)[0]
        
        if len(similar_indices) > 0:
            matches = []
            for i in similar_indices:
                matches.append({
                    'id': int(existing_df.iloc[i]['id']),
                    'item_name': existing_df.iloc[i]['item_name'],
                    'score': float(row[i])
                })
            
            potential_matches[idx] = {
                'row': idx + 1,
                'new_item': new_items[idx],
                'match_type': 'ml_similarity',
                'matches': sorted(matches, key=lambda x: x['score'], reverse=True),
                'confidence': float(max(row[similar_indices]))
            }
    
    return potential_matches


def process_potential_duplicates(potential_matches, action='skip'):
    """
    Process items identified as potential duplicates.
    
    Args:
        potential_matches (dict): Dictionary of potential matches
        action (str): One of 'skip', 'update', 'force_create'
        
    Returns:
        tuple: (processed_items, skipped_items)
    """
    processed_items = []
    skipped_items = []
    
    for idx, match_info in potential_matches.items():
        if action == 'skip':
            skipped_items.append({
                'row': match_info['row'],
                'item': match_info['new_item'],
                'reason': f"Potential duplicate of {match_info['matches'][0]['item_name']}"
            })
        elif action == 'update':
            best_match = match_info['matches'][0]
            from .models import Inv_Item
            existing_item = Inv_Item.objects.get(id=best_match['id'])
            
            new_data = match_info['new_item']
            # Update logic here...
            
            processed_items.append({
                'row': match_info['row'],
                'item': existing_item,
                'action': 'updated'
            })
        elif action == 'force_create':
            # Create new item despite potential duplicate
            new_data = match_info['new_item']
            # Create logic here...
            
            processed_items.append({
                'row': match_info['row'],
                'item': new_data,
                'action': 'created'
            })
    
    return processed_items, skipped_items


def normalize_company_name(name):
    """
    Normalize company names for better matching
    """
    if not name:
        return ""
    
    # Convert to lowercase
    name = str(name).lower().strip()
    
    # Common abbreviations to expand
    replacements = {
        r'\bpvt\.?\s*ltd\.?\b': 'private limited',
        r'\bltd\.?\b': 'limited',
        r'\binc\.?\b': 'incorporated',
        r'\bcorp\.?\b': 'corporation',
        r'\bco\.?\b': 'company',
        r'\bind\.?\b': 'industries',
        r'\bmfg\.?\b': 'manufacturing',
        r'\bintl\.?\b': 'international',
        r'\bassoc\.?\b': 'associates',
        r'\bgrp\.?\b': 'group',
        r'\b&\b': 'and',
    }
    
    for pattern, replacement in replacements.items():
        name = re.sub(pattern, replacement, name)
    
    # Remove extra spaces and special characters
    name = re.sub(r'[^\w\s]', ' ', name)
    name = ' '.join(name.split())
    
    return name


def normalize_phone(phone):
    """
    Normalize phone numbers by removing formatting
    """
    if not phone:
        return ""
    # Keep only digits
    return re.sub(r'[^\d]', '', str(phone))

def detect_duplicates_customers(new_customers, user, threshold=0.8):  # Lowered threshold
    """
    Detect potential duplicate customers using cosine similarity
    """
    from .models import Customer
    
    
    # Get existing customers for the user
    existing_customers = list(Customer.objects.filter(user=user).values(
        'cust_id', 'cust_comname',
        'cust_phn', 'cust_email', 'gstin'
    ))
    existing_df = pd.DataFrame(list(existing_customers))

    if not existing_customers:
        return {}
    
    # Prepare normalized company names for existing customers
    existing_df['combined_text'] = existing_df.apply(
        lambda row: f"{row['cust_comname']} {row.get('cust_phn', '')} {row.get('cust_email', '')}",
        axis=1
    )
    new_customers_df = pd.DataFrame(new_customers)

    new_customers_df['combined_text'] = new_customers_df.apply(
        lambda row: f"{row.get('Company Name', '')} {row.get('Phone Number', '')} {row.get('Email', '')}",
        axis=1
    )
    # Create TF-IDF vectorizer
    all_texts = list(existing_df['combined_text']) + list(new_customers_df['combined_text'])
    vectorizer = TfidfVectorizer(analyzer='word', stop_words='english')
    tfidf_matrix = vectorizer.fit_transform(all_texts)

    existing_vectors = tfidf_matrix[:len(existing_df)]
    new_vectors = tfidf_matrix[len(existing_df):]
    
    similarity_matrix = cosine_similarity(new_vectors, existing_vectors)

    potential_matches = {}
    
    for idx, row in enumerate(similarity_matrix):
       # Find indices where similarity is above threshold
       similar_indices = np.where(row >= threshold)[0]
      
       if len(similar_indices) > 0:
           matches = []
           for i in similar_indices:
            matches.append({
                   'cust_id': int(existing_df.iloc[i]['cust_id']),
                   'cust_comname': existing_df.iloc[i]['cust_comname'],
                   'score': float(row[i])
               })
            
            potential_matches[idx] = {
                  'row': idx + 1,
                  'new_item': new_customers[idx],
                  'match_type': 'ml_similarity',
                  'matches': sorted(matches, key=lambda x: x['score'], reverse=True),
                  'confidence': float(max(row[similar_indices]))
              }

    return potential_matches



def process_customer_duplicates(potential_matches, action='skip'):
    """
    Process duplicate customers based on the specified action
    """
    processed_items = []
    skipped_items = []
    
    for idx, match_info in potential_matches.items():
        if action == 'skip':
            skipped_items.append(match_info['new_item'])
        elif action == 'update':
            # In update mode, we'll let the main function handle the actual update
            # Store identifying information instead of UUID
            best_match = match_info['matches'][0]
            processed_items.append({
                'company_name': best_match['company_name'],
                'email': best_match.get('email', ''),
                'phone': best_match.get('phone', ''),
                'data': match_info['new_item']
            })
        elif action == 'create':
            # In create mode, we'll create new items despite duplicates
            processed_items.append(match_info['new_item'])
    
    return processed_items, skipped_items


def get_total_orders_value(user):
    from .models import Orders
    average_o_value = 1
    total_o_value = (
        Orders.objects.filter(user=user, del_status='Pending')
        .aggregate(total_value=Sum('order_value'))
    )['total_value'] or 1
    total_orders = Orders.objects.filter(user=user, del_status='Pending').count()
    if total_orders == 0:
        total_o_value = 0
    else:
        if total_orders > 0 and total_o_value > 0:
            average_o_value = Decimal(total_o_value) / total_orders
        else:
            average_o_value = 1
    return total_o_value, total_orders, average_o_value

def customer_metrics(user):
    from .models import Customer, Cust_category
    total_customers = Customer.objects.filter(user=user).count()
    total_categories = Cust_category.objects.filter(user=user).count()
    return total_customers, total_categories

def inv_metrics(user):
    from .models import Inv_Item, Inv_item_batches
    total_fg_value = 0
    total_inv_value = 0    
    total_items_finished = Inv_Item.objects.filter(user=user, item_type='Finished Goods')
    fg_count = total_items_finished.count()
    for item in total_items_finished:
        item_value = item.current_stock * item.buying_price
        batch_value = Inv_item_batches.objects.filter(inv_item=item).aggregate(total_value=Sum(F('quantity') * F('new_price')))['total_value'] or 0
        total_value = item_value + batch_value
        total_fg_value += total_value
    
    
    total_items_others = Inv_Item.objects.filter(user=user, item_type__in=['Others','Semi-Finished Goods'])
    inv_count = total_items_others.count()

    for item in total_items_others:
        item_value = item.current_stock * item.buying_price
        batch_value = Inv_item_batches.objects.filter(inv_item=item).aggregate(total_value=Sum(F('quantity') * F('new_price')))['total_value'] or 0
        total_value = item_value + batch_value
        total_inv_value += total_value

    low_stock_items, overstocked_items = [], []
    low_count_percent = 0
    overstocked_count_percent = 0
    optimum_stock_per = 0
    all_inv_items = Inv_Item.objects.filter(user=user).order_by('-id')
    all_items = all_inv_items.count()
    for item in all_inv_items:
        item_quantity = item.current_stock
        batch_quantity = Inv_item_batches.objects.filter(inv_item=item).aggregate(total_quantity=Sum('quantity'))['total_quantity'] or 0
        total_quantity = item_quantity + batch_quantity
        if total_quantity < item.min_stock:
            low_stock_items.append(item)
        elif total_quantity > item.max_stock:
            overstocked_items.append(item)
        
        low_count = len(low_stock_items)
        low_count_percent = (low_count / all_items) * 100 if all_items > 0 else 0
        overstocked_count = len(overstocked_items)
        overstocked_count_percent = (overstocked_count / all_items) * 100 if all_items > 0 else 0

        optimum_stock_per = 100 - (low_count_percent + overstocked_count_percent)
            
    
    return total_fg_value, total_inv_value, fg_count, inv_count, low_count_percent, overstocked_count_percent, optimum_stock_per


def get_order_stats(user):
    from .models import Orders
    all_orders = Orders.objects.filter(user=user, del_status='Pending').order_by('-created')
    o_count = all_orders.count()
    total_o_value = (
        Orders.objects.filter(user=user, del_status='Pending')
        .aggregate(total_value=Sum('order_value'))
    )['total_value'] or 1

    return all_orders, o_count, total_o_value




def find_vendors_for_item(inventory_item, user):
    """
    Find vendors that can supply a specific inventory item
    """
    try:
        mapped_vendors = []
        from .models import Inv_Item, VendorItemMapping, Vendors
        from typing import List
        

        
        # Method 1: Direct vendor-item mappings
        direct_mappings = VendorItemMapping.objects.filter(
            inventory_item=inventory_item,
            vendor__user=user 
        ).select_related('vendor')
        
        print(f"DEBUG: Direct mappings found: {direct_mappings.count()}")
        
        for mapping in direct_mappings:
            mapped_vendors.append(mapping.vendor)
            print(f"DEBUG: Added vendor: {mapping.vendor.vend_comname} (ID: {mapping.vendor.vend_id})")

        seen = set()
        unique_vendors = []
        for vendor in mapped_vendors:
            if vendor.vend_id not in seen:
                seen.add(vendor.vend_id)
                unique_vendors.append(vendor)

        return unique_vendors
        
    except Exception as e:
        
        import traceback
        traceback.print_exc()
        return []


# def find_vendors_for_item(inventory_item, user):
#     """Find vendors that can supply a specific inventory item"""
#     if not inventory_item:
#         return []
    
#     print(f"DEBUG: Finding vendors for item: {inventory_item.item_name}")
#     print(f"DEBUG: Item ID: {inventory_item.id}")
#     print(f"DEBUG: User: {user.username}")

#     # First, try exact item mapping
#     from. models import VendorItemMapping, Vendors
#     mapped_vendor_ids = list(VendorItemMapping.objects.filter(
#         inventory_item=inventory_item,
#     ).values_list('id', flat=True))

#     print(f"DEBUG: Mapped Vendor IDs: {mapped_vendor_ids}")
    
#     if mapped_vendor_ids:
#         vendors = Vendors.objects.filter(
#             vend_id__in=mapped_vendor_ids,
#             user=user
#         ).prefetch_related('ai_profile')
#         return [v for v in vendors if hasattr(v, 'ai_profile') and v.ai_profile.ai_enabled]
    
#     # If no exact mapping, try category-based matching
#     if inventory_item.inv_cat:
#         category_vendor_ids = list(VendorItemMapping.objects.filter(
#             inventory_item__inv_cat=inventory_item.inv_cat,
#             is_active=True
#         ).values_list('id', flat=True).distinct())
        
#         vendors = Vendors.objects.filter(
#             vend_id__in=category_vendor_ids,
#             user=user
#         ).prefetch_related('ai_profile')
#         return [v for v in vendors if hasattr(v, 'ai_profile') and v.ai_profile.ai_enabled]
    
#     # Fallback: return all AI-enabled vendors
#     vendors = Vendors.objects.filter(user=user).prefetch_related('ai_profile')
#     return [v for v in vendors if hasattr(v, 'ai_profile') and v.ai_profile.ai_enabled]


# NEW: Helper function to prepare indent data for AI service
def prepare_indent_data_for_ai(indent_items):
    """Convert indent data format to AI procurement service format"""
    ai_items = []
    
    for item in indent_items:
        if item['most_similar_item'] and item['indent_quantity'] > 0:
            ai_items.append({
                'most_similar_item_name': item['most_similar_item_name'],
                'most_similar_item': item['most_similar_item'],
                'indent_quantity': item['indent_quantity'],
                'current_stock': item['current_stock'],
                'order_quantity': item['order_quantity'],
                'similarity_score': item['similarity_score'],
                'source_requirements': item.get('source_requirements', []),
                'source_master_requirements': item.get('source_master_requirements', []),
                'mapped_vendors': item.get('mapped_vendors', []),
                'estimated_cost': item.get('estimated_cost', 0)
            })
    
    return ai_items



