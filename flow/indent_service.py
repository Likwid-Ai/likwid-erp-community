"""
Production Indent Service
Handles intelligent indent creation with committed stock tracking
"""

from django.db import transaction, IntegrityError
from django.utils import timezone
from decimal import Decimal
from .models import (
    Production_Indent, 
    Stock_Commitment, 
    Inv_Item, 
    Inv_item_batches,
    Orders,
    Product_Master,
)
from spout.models import Production_Plan, Bill_of_materials
from django.db.models import Sum, Q
import logging

logger = logging.getLogger(__name__)


class ProductionIndentService:
    """
    Creates production indents with full stock intelligence:
    - Calculates available, committed, buffer, and free stock
    - Tracks which orders have committed stock
    - Prevents over-production
    - Creates complete decision logs
    """
    
    def __init__(self, user):
        self.user = user

    def _resolve_prod_master(self, order=None, inv_item=None):
        """
        Production_Indent currently requires prod_master in DB.
        Resolve from order first, then by inv_item name; create a legacy shadow PM if needed.
        """
        if order and order.prod_master:
            return order.prod_master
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
            # Handle race/slug collision by re-fetching case-insensitive match.
            return Product_Master.objects.filter(
                user=self.user,
                prod_master_name__iexact=inv_item.item_name
            ).first()
    
    def create_indent_for_order(self, order, use_buffer_stock=True):
        """
        Create production indent for an order with complete stock analysis.
        
        Args:
            order: Orders object
            use_buffer_stock: If True, respects min_stock as buffer. If False, min_stock=0
        
        Returns:
            dict with indent creation result
        """
        try:
            # Validate order
            if not order.inv_item:
                return {
                    'success': False,
                    'error': 'Order has no inventory item mapped',
                    'order_id': order.id
                }
            
            # Check for existing active indent
            existing_indent = Production_Indent.objects.filter(
                order=order,
                status__in=['Pending', 'Production Scheduled', 'In Production'],
                is_expired=False
            ).first()
            
            if existing_indent:
                logger.warning(f"Active indent already exists for order {order.order_code}: {existing_indent.indent_code}")
                return {
                    'success': False,
                    'error': f'Active indent already exists: {existing_indent.indent_code}',
                    'existing_indent': existing_indent,
                    'order_id': order.id
                }
            
            # ========== USE DIRECTLY MAPPED inv_item FROM ORDER ==========
            inv_item = order.inv_item
            
            if not inv_item:
                logger.info(f"Order {order.order_code} has no inv_item mapped - treating as non-inventory product")
            
            # Calculate stock breakdown
            stock_data = self._calculate_stock_breakdown(
                inv_item, 
                order.order_quantity,
                use_buffer_stock
            )
            
            # Check if can fulfill from stock
            if stock_data['can_fulfill_from_stock']:
                logger.info(
                    f"✅ Order {order.order_code} can be fulfilled from stock. "
                    f"Free stock: {stock_data['free_stock']} >= Order qty: {order.order_quantity}"
                )
                
                # Create indent with status 'Fulfilled from Stock'
                indent = self._create_indent_record(
                    order=order,
                    stock_data=stock_data,
                    inv_item=inv_item,
                    status='Fulfilled from Stock'
                )
                
                # ========== CRITICAL FIX: CREATE STOCK COMMITMENT IMMEDIATELY ==========
                # This reserves the stock for this order so next order sees it as committed
                commitment = None
                if inv_item:
                    try:
                        commitment = Stock_Commitment.objects.create(
                            user=self.user,
                            inv_item=inv_item,
                            production_indent=indent,
                            order=order,
                            production_plan=None,  # No production plan since fulfilled from stock
                            committed_quantity=order.order_quantity,  # Full order quantity is committed
                            status='Active',
                            notes=f"Stock committed for order {order.order_code} - fulfilled from existing inventory"
                        )
                        print(commitment)
                        
                        logger.info(
                            f"✅ Stock commitment created: {commitment.committed_quantity} {indent.unit} "
                            f"committed for order {order.order_code}"
                        )
                    except Exception as commit_error:
                        logger.error(f"Failed to create stock commitment: {str(commit_error)}")
                
                return {
                    'success': True,
                    'indent': indent,
                    'commitment': commitment,
                    'fulfilled_from_stock': True,
                    'message': f'Order can be fulfilled from existing stock. No production needed.',
                    'stock_summary': stock_data
                }
            
            # Create indent for production
            indent = self._create_indent_record(
                order=order,
                stock_data=stock_data,
                inv_item=inv_item,
                status='Pending'
            )
            
            logger.info(
                f"✅ Created production indent {indent.indent_code} for order {order.order_code}. "
                f"Indent quantity: {indent.indent_quantity} {indent.unit}"
            )
            
            # ========== CREATE STOCK COMMITMENT FOR PARTIAL STOCK USAGE ==========
            # If some stock is being used (free_stock was available), commit it now
            commitment = None
            if inv_item and stock_data['free_stock'] > 0:
                stock_used = order.order_quantity - indent.indent_quantity
                
                if stock_used > 0:
                    try:
                        commitment = Stock_Commitment.objects.create(
                            user=self.user,
                            inv_item=inv_item,
                            production_indent=indent,
                            order=order,
                            production_plan=None,  # Will be updated when production plan is created
                            committed_quantity=stock_used,
                            status='Active',
                            notes=f"Stock committed for order {order.order_code} - partial fulfillment from inventory"
                        )
                        print(commitment)
                        
                        logger.info(
                            f"✅ Partial stock commitment created: {commitment.committed_quantity} {indent.unit} "
                            f"from inventory, {indent.indent_quantity} {indent.unit} will be produced"
                        )
                    except Exception as commit_error:
                        logger.error(f"Failed to create stock commitment: {str(commit_error)}")
            
            return {
                'success': True,
                'indent': indent,
                'commitment': commitment,
                'fulfilled_from_stock': False,
                'requires_production': True,
                'indent_quantity': float(indent.indent_quantity),
                'message': f'Production indent created: {indent.indent_code}',
                'stock_summary': stock_data
            }
        
        except Exception as e:
            logger.error(f"Error creating indent for order {order.id}: {str(e)}", exc_info=True)
            return {
                'success': False,
                'error': f'Failed to create indent: {str(e)}',
                'order_id': order.id
            }
    
    def _calculate_stock_breakdown(self, inv_item, order_quantity, use_buffer_stock=True):
        """
        Calculate complete stock breakdown including committed stock.
        
        Returns:
            dict with all stock calculations
        """
        try:
            # If no inventory item exists, all stock values are 0
            if not inv_item:
                return {
                    'opening_stock': Decimal('0'),
                    'batch_stock': Decimal('0'),
                    'total_available_stock': Decimal('0'),
                    'committed_stock': Decimal('0'),
                    'buffer_stock': Decimal('0'),
                    'free_stock': Decimal('0'),
                    'indent_quantity': order_quantity,
                    'can_fulfill_from_stock': False,
                    'commitments': [],
                    'decision_log': {
                        'note': 'No inventory item mapped. Full production required.',
                        'calculation': f'{order_quantity} - 0 = {order_quantity}'
                    }
                }
            
            # 1. Get opening stock
            opening_stock = inv_item.current_stock or Decimal('0')
            
            # 2. Get batch stock
            batch_stock = Inv_item_batches.objects.filter(
                inv_item=inv_item
            ).aggregate(
                total=Sum('quantity')
            )['total'] or Decimal('0')
            
            # 3. Total available
            total_available = opening_stock + batch_stock
            
            # 4. Get committed stock (stock allocated to other orders)
            committed_data = self._get_committed_stock(inv_item)
            committed_stock = committed_data['total_committed']
            commitments = committed_data['commitments']
            
            # 5. Get buffer stock (safety stock)
            buffer_stock = Decimal('0')
            if use_buffer_stock and inv_item.min_stock:
                buffer_stock = inv_item.min_stock
            
            # 6. Calculate free stock
            free_stock = max(
                Decimal('0'),
                total_available - committed_stock - buffer_stock
            )
            
            # 7. Calculate indent quantity (no partial fulfillment)
            indent_quantity = max(Decimal('0'), order_quantity - free_stock)
            
            # 8. Can fulfill from stock?
            can_fulfill = free_stock >= order_quantity
            
            # Build decision log
            decision_log = {
                'timestamp': str(timezone.now()),
                'user': self.user.username,
                'inv_item': inv_item.item_name,
                'stock_breakdown': {
                    'opening_stock': float(opening_stock),
                    'batch_stock': float(batch_stock),
                    'total_available': float(total_available)
                },
                'commitments': commitments,
                'committed_total': float(committed_stock),
                'buffer_stock': float(buffer_stock),
                'buffer_source': f'min_stock={inv_item.min_stock}' if use_buffer_stock else 'disabled',
                'free_stock_calculation': f'{total_available} (available) - {committed_stock} (committed) - {buffer_stock} (buffer) = {free_stock}',
                'free_stock': float(free_stock),
                'indent_calculation': f'{order_quantity} (order) - {free_stock} (free) = {indent_quantity}',
                'indent_quantity': float(indent_quantity),
                'can_fulfill_from_stock': can_fulfill,
                'warnings': [],
                'notes': []
            }
            
            # Add warnings
            if committed_stock > 0:
                decision_log['warnings'].append(
                    f'{committed_stock} {inv_item.unit} already committed to {len(commitments)} other order(s)'
                )
            
            if buffer_stock > 0:
                decision_log['notes'].append(
                    f'Maintaining buffer stock of {buffer_stock} {inv_item.unit} (min_stock setting)'
                )
            
            if can_fulfill:
                decision_log['notes'].append(
                    f'✅ Order can be fulfilled from stock. No production required.'
                )
            
            logger.info(
                f"📊 Stock calculation for {inv_item.item_name}: "
                f"Available={total_available}, Committed={committed_stock}, "
                f"Buffer={buffer_stock}, Free={free_stock}, Indent={indent_quantity}"
            )
            
            return {
                'opening_stock': opening_stock,
                'batch_stock': batch_stock,
                'total_available_stock': total_available,
                'committed_stock': committed_stock,
                'buffer_stock': buffer_stock,
                'free_stock': free_stock,
                'indent_quantity': indent_quantity,
                'can_fulfill_from_stock': can_fulfill,
                'commitments': commitments,
                'decision_log': decision_log
            }
        
        except Exception as e:
            logger.error(f"Error calculating stock breakdown: {str(e)}", exc_info=True)
            raise
    
    def _get_committed_stock(self, inv_item):
        """
        Calculate stock committed to other pending/in-progress orders.
        Returns detailed breakdown of which orders have committed stock.
        """
        try:
            # Get all active stock commitments for this item
            active_commitments = Stock_Commitment.objects.filter(
                inv_item=inv_item,
                status='Active'
            ).select_related('order', 'production_plan')
            
            total_committed = Decimal('0')
            commitments_detail = []
            
            for commitment in active_commitments:
                total_committed += commitment.committed_quantity
                
                commitments_detail.append({
                    'order_code': commitment.order.order_code if commitment.order else 'N/A',
                    'order_name': commitment.order.order_name if commitment.order else 'N/A',
                    'quantity': float(commitment.committed_quantity),
                    'production_plan_id': commitment.production_plan.plan_id if commitment.production_plan else None,
                    'committed_at': str(commitment.committed_at)
                })
            
            logger.debug(
                f"Found {len(commitments_detail)} active commitments for {inv_item.item_name}. "
                f"Total committed: {total_committed}"
            )
            
            return {
                'total_committed': total_committed,
                'commitments': commitments_detail
            }
        
        except Exception as e:
            logger.error(f"Error getting committed stock: {str(e)}", exc_info=True)
            return {
                'total_committed': Decimal('0'),
                'commitments': []
            }
    
    @transaction.atomic
    def _create_indent_record(self, order, stock_data, inv_item, status='Pending'):
        """
        Create the actual Production_Indent record with all calculated data.
        Uses transaction to ensure data consistency.
        """
        try:
            resolved_prod_master = self._resolve_prod_master(order=order, inv_item=inv_item)
            if not resolved_prod_master:
                raise ValueError("Unable to resolve Product Master for indent creation")

            resolved_unit = 'No'
            if inv_item and getattr(inv_item, 'unit', None):
                resolved_unit = inv_item.unit
            elif order and getattr(order, 'inv_item', None) and getattr(order.inv_item, 'unit', None):
                resolved_unit = order.inv_item.unit

            indent = Production_Indent.objects.create(
                user=self.user,
                order=order,
                prod_master=resolved_prod_master,
                inv_item=inv_item,
                
                # Quantities
                order_quantity=order.order_quantity,
                opening_stock=stock_data['opening_stock'],
                batch_stock=stock_data['batch_stock'],
                total_available_stock=stock_data['total_available_stock'],
                committed_stock=stock_data['committed_stock'],
                buffer_stock=stock_data['buffer_stock'],
                free_stock=stock_data['free_stock'],
                indent_quantity=stock_data['indent_quantity'],
                
                unit=resolved_unit,
                
                status=status,
                decision_log=stock_data['decision_log'],
                created_by=self.user,
                notes=f"Auto-generated indent for order {order.order_code}"
            )
            
            logger.info(f"✅ Created indent record: {indent.indent_code} (Status: {status})")
            return indent
        
        except Exception as e:
            logger.error(f"Error creating indent record: {str(e)}", exc_info=True)
            raise
    
    def create_stock_commitment(self, indent, production_plan=None):
        """
        Create stock commitment when production is scheduled.
        This reserves the free stock used in indent calculation.
        
        Args:
            indent: Production_Indent object
            production_plan: Production_Plan object (optional)
        
        Returns:
            Stock_Commitment object or None
        """
        try:
            # Only create commitment if there's an inventory item and free stock was used
            if not indent.inv_item:
                logger.debug(f"No inventory item for indent {indent.indent_code}. No commitment needed.")
                return None
            
            # Calculate how much stock was actually used from inventory
            stock_used = indent.order_quantity - indent.indent_quantity
            
            if stock_used <= 0:
                logger.debug(f"No stock used from inventory for indent {indent.indent_code}. No commitment needed.")
                return None
            
            # Create commitment
            commitment = Stock_Commitment.objects.create(
                user=self.user,
                inv_item=indent.inv_item,
                order=indent.order,
                production_plan=production_plan,
                committed_quantity=stock_used,
                status='Active',
                notes=f"Stock committed for indent {indent.indent_code}"
            )
            
            logger.info(
                f"✅ Created stock commitment: {commitment.committed_quantity} {indent.unit} "
                f"of {indent.inv_item.item_name} for order {indent.order.order_code}"
            )
            
            return commitment
        
        except Exception as e:
            logger.error(f"Error creating stock commitment: {str(e)}", exc_info=True)
            return None
    
    def get_indent_summary(self, indent):
        """Get human-readable summary of an indent"""
        return indent.get_calculation_summary()
    
    def check_duplicate_indent(self, order):
        """
        Check if an active indent already exists for this order.
        
        Returns:
            (has_duplicate: bool, existing_indent: Production_Indent or None)
        """
        try:
            existing = Production_Indent.objects.filter(
                order=order,
                status__in=['Pending', 'Production Scheduled', 'In Production'],
                is_expired=False
            ).first()
            
            return (existing is not None, existing)
        
        except Exception as e:
            logger.error(f"Error checking duplicate indent: {str(e)}")
            return (False, None)