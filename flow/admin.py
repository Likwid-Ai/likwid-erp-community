from django.contrib import admin
from .models import Cust_category, Customer, Product_Category, Product_Master, Inv_Item, Workflow, PO, PO_Invitem

# Register your models here.

class Workflow_Admin(admin.ModelAdmin):
    list_display=('user', 'inv_item', 'prod_master', 'wf_step', 'wf_step_number')

class WF_Action_Admin(admin.ModelAdmin):
    list_display=('user', 'prod_master', 'wf_step', 'action_choice')

class Cust_Catadmin(admin.ModelAdmin):
    list_display = ('user', 'cust_category', 'description')

class Cust_admin(admin.ModelAdmin):
    list_display = ('user', 'cust_comname', 'first_name', 'last_name', 'category', 'cust_phn', 'cust_email', 'address', 'city', 'state', 'country', 'gstin', 'lisc_no', 'pin')

class Prod_Catadmin(admin.ModelAdmin):
    list_display = ('user', 'prod_category', 'prod_cat_des')

class Prod_Masteradmin(admin.ModelAdmin):
    list_display = ('user', 'prod_cat', 'prod_master_name')

class Inv_Itemadmin(admin.ModelAdmin):
    list_display = ('user', 'item_name', 'item_type', 'inv_cat', 'current_stock')

class PO_admin(admin.ModelAdmin):
    list_display = ('user', 'vendor', 'lead_time', 'priority', 'payment_cycle', 'title', 'instructions', 'date')

class PO_Itemadmin(admin.ModelAdmin):
    list_display = ('user', 'inv_item', 'quantity', 'price', 'tax_rate')




admin.site.register(Workflow,Workflow_Admin)
admin.site.register(Cust_category,Cust_Catadmin)
admin.site.register(Customer,Cust_admin)
admin.site.register(Product_Category,Prod_Catadmin)
admin.site.register(Product_Master,Prod_Masteradmin)
admin.site.register(Inv_Item, Inv_Itemadmin)
admin.site.register(PO, PO_admin)
admin.site.register(PO_Invitem, PO_Itemadmin)








