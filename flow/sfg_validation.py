"""
Guardrails for semi-finished (SFG) production: require stages + BOM when SFG must be manufactured.
"""
from __future__ import annotations

from decimal import Decimal

from django.db.models import Q

SFG_NOT_DEFINED_MSG = "SFG stages or material not defined"


def _legacy_product_master_for_item(user, inv_item):
    from flow.models import Product_Master

    if not inv_item:
        return None
    return (
        Product_Master.objects.filter(
            user=user, prod_master_name__iexact=inv_item.item_name
        ).first()
    )


def sfg_stages_and_materials_defined(user, inv_item) -> bool:
    """
    True if this item has at least one production stage and at least one active BOM line
    (item-first and/or legacy name-matched Product_Master).
    """
    if not inv_item:
        return False

    from flow.models import Master_requirements
    from spout.models import Production_WF

    pm = _legacy_product_master_for_item(user, inv_item)
    stage_q = Q(inv_item=inv_item)
    mat_q = Q(parent_item=inv_item, is_active=True)
    if pm:
        stage_q |= Q(prod_master=pm)
        mat_q |= Q(prod_master=pm, is_active=True)

    has_stages = Production_WF.objects.filter(user=user).filter(stage_q).exists()
    has_materials = Master_requirements.objects.filter(user=user).filter(mat_q).exists()
    return bool(has_stages and has_materials)


def validate_semi_finished_mapping_before_planning(order, user, indent_service, semi_finished):
    """
    When SFG appears in a shortage list, ensure we never schedule FG production if any SFG that
    must be manufactured lacks Production_WF stages or Master_requirements BOM.

    Returns None if OK, or an error dict compatible with schedule_order_for_production /
    schedule_complete_order failure payloads.
    """
    if not semi_finished:
        return None

    for m in semi_finished:
        sfg_item = m.get("material")
        if (
            not sfg_item
            or getattr(sfg_item, "item_type", None) != "Semi-Finished Goods"
        ):
            continue
        req_qty = m.get("required_qty")
        if req_qty is None:
            req_qty = m.get("shortage_qty", Decimal("0"))
        if not sfg_requires_manufacturing(indent_service, sfg_item, req_qty):
            continue
        if not sfg_stages_and_materials_defined(user, sfg_item):
            return {
                "success": False,
                "error": SFG_NOT_DEFINED_MSG,
                "stage": "sfg_mapping",
                "order_id": getattr(order, "id", None),
            }
    return None


def sfg_requires_manufacturing(indent_service, inv_item, required_quantity) -> bool:
    """
    True if required quantity cannot be covered from free stock alone (must produce SFG).
    """
    if not inv_item or required_quantity is None:
        return False
    rq = required_quantity
    if not isinstance(rq, Decimal):
        rq = Decimal(str(rq))
    if rq <= 0:
        return False
    stock_data = indent_service._calculate_stock_breakdown(
        inv_item=inv_item,
        order_quantity=rq,
        use_buffer_stock=False,
    )
    indent_qty = stock_data.get("indent_quantity") or Decimal("0")
    if not isinstance(indent_qty, Decimal):
        indent_qty = Decimal(str(indent_qty))
    return indent_qty > 0
