from django.db.models import Sum, Count
from .models import Funnel

def get_funnel_stats_for_user(user):
    result = Funnel.objects.filter(user=user, a4_action='Yes').aggregate(
        total_fov=Sum('fov'),
        count_orders=Count('id')
    )
    total_fov = result['total_fov']
    count_orders = result['count_orders']
    
    return total_fov, count_orders

def get_deal_stats_for_user(user):
    from .models import Quotations
    con_deals = Quotations.objects.filter(user=user, status='Converted' or 'Partial').order_by('-date')
    c_count = con_deals.count()
    total_won = con_deals.aggregate(total_value=Sum('final_amount'))['total_value'] or 0
    pen_deals = Quotations.objects.filter(user=user, status='Pending').order_by('-date')
    p_count = pen_deals.count()
    pen_amount = pen_deals.aggregate(total_value=Sum('final_amount'))['total_value'] or 0
    fail_deals = Quotations.objects.filter(user=user, status='Cancelled').order_by('-date')
    f_count = fail_deals.count()
    all_deals = Quotations.objects.filter(user=user)
    all_count = all_deals.count()
    total_deal_amount = all_deals.aggregate(total_value=Sum('final_amount'))['total_value'] or 0

    return total_won, c_count, pen_amount, p_count, f_count, all_count, total_deal_amount, con_deals, pen_deals, fail_deals, all_deals


def get_funnel_stats_for_user(user):
    fun_leads = Funnel.objects.filter(user=user).order_by('-lead__created')
    tot_count = fun_leads.count()

    aware = Funnel.objects.filter(user=user, funnel_status='Awareness').order_by('-lead__created')
    a_leads = aware.count()

    interest = Funnel.objects.filter(user=user, funnel_status='Interest').order_by('-lead__created')
    i_leads = interest.count()

    decision = Funnel.objects.filter(user=user, funnel_status='Decision').order_by('-lead__created')
    d_leads = decision.count()

    purchase = Funnel.objects.filter(user=user, a4_action='Yes').order_by('-lead__created')
    p_leads = purchase.count()

    failed = Funnel.objects.filter(user=user, a4_action='No').order_by('-lead__created')
    f_leads = failed.count()

    return tot_count, a_leads, i_leads, d_leads, p_leads, f_leads


