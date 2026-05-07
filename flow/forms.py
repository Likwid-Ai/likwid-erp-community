from .models import Customer, Cust_category, Product_Category, Product_Master, Workflow, Orders, Inventory_Category, Requirements, Inv_Stores, Inv_Item, Stock_Refill, Stock_Usage, Vendors, PO, PO_Invitem, Billing_Details, Shipping_Details, Master_requirements, Sales_Order, Inv_item_batches, Projects, ProjectVariation, ProjectComponent, VendorItemMapping, VendorAIProfile,Delivery_Order
from django.core.files.base import File
from django.db.models.base import Model 
from django.forms import ModelForm
from django.forms.utils import ErrorList
from django import forms
from django.forms.widgets import SelectDateWidget
import datetime
import calendar

#FORMS

#Add Customer Category Form

class Cust_Catform(forms.ModelForm):
    class Meta:
        model = Cust_category
        fields = {'cust_category', 'description'}

#Add Customer Form

class Customer_form(forms.ModelForm):
    cust_comname = forms.CharField(widget = forms.TextInput(), required=True)
    first_name = forms.CharField(widget = forms.TextInput(), required=True)
    last_name = forms.CharField(widget = forms.TextInput(), required=True)
    gstin = forms.CharField(widget = forms.TextInput(), required=False)
    lisc_no = forms.CharField(widget = forms.TextInput(), required=False)
    class Meta:
        model = Customer
        fields = {'cust_comname', 'first_name', 'last_name', 'category', 'cust_phn', 'cust_email', 'address', 'city', 'state', 'country', 'gstin', 'lisc_no', 'pin'}

    def __init__(self, *args, **kwargs):
        user = kwargs.pop('user', None)
        super(Customer_form, self).__init__(*args, **kwargs)
        if user:
            self.fields['category'].queryset = Cust_category.objects.filter(user=user)


class Prod_Catform(forms.ModelForm):
    class Meta:
        model = Product_Category
        fields = {'prod_category', 'prod_cat_des'}


class Prod_Masterform(forms.ModelForm):
    class Meta:
        model = Product_Master
        fields = {'prod_cat', 'prod_master_name'}
  
    def __init__(self, *args, **kwargs):
        user = kwargs.pop('user', None)
        super(Prod_Masterform, self).__init__(*args, **kwargs)
        if user:
            self.fields['prod_cat'].queryset = Product_Category.objects.filter(user=user)


class WF_Stageform(forms.ModelForm):
    class Meta:
        model = Workflow
        fields = {'prod_master', 'wf_step', 'wf_step_number', 'tat', 'tat_choice'}
    
    def __init__(self, *args, **kwargs):
        user = kwargs.pop('user', None)
        super(WF_Stageform, self).__init__(*args, **kwargs)
        if user:
            self.fields['prod_master'].queryset = Product_Master.objects.filter(user=user)


class AssignWorkflowForm(forms.Form):
    existing_master = forms.ModelChoiceField(
        queryset=Product_Master.objects.filter(workflow__isnull=False).distinct(),
        label="Select Existing Product Master"
    )

    def __init__(self, *args, **kwargs):
        user = kwargs.pop('user', None)
        super(AssignWorkflowForm, self).__init__(*args, **kwargs)
        if user:
            self.fields['existing_master'].queryset = Product_Master.objects.filter(
                user=user,
                workflow__isnull=False
            ).distinct()


class Orderform(forms.ModelForm):
    class Meta:
        model = Orders
        fields = {'customer', 'prod_master', 'inv_item', 'order_code_manual','order_specification', 'remarks', 'order_quantity', 'order_rate', 'print_rate', 'tax_rate'}

    def __init__(self, *args, **kwargs):
        user = kwargs.pop('user', None)
        super(Orderform, self).__init__(*args, **kwargs)
        if user:
            self.fields['customer'].queryset = Customer.objects.filter(user=user)
            self.fields['prod_master'].queryset = Product_Master.objects.filter(user=user)
            self.fields['inv_item'].queryset = Inv_Item.objects.filter(user=user, item_type='Finished Goods')



class FGform(forms.ModelForm):
    class Meta:
        model = Inv_Item
        fields = {'item_name', 'unit', 'current_stock'}



class Sales_orderform(forms.ModelForm):
    class Meta:
        model = Sales_Order
        fields = {'customer', 'ref_no'}

    def __init__(self, *args, **kwargs):
        user = kwargs.pop('user', None)
        super(Sales_orderform, self).__init__(*args, **kwargs)
        if user:
            self.fields['customer'].queryset = Customer.objects.filter(user=user)



class Order_Statusform(forms.ModelForm):
    class Meta:
        model = Orders
        fields = {'del_status'}


class Inv_Catform(forms.ModelForm):
    class Meta:
        model = Inventory_Category
        fields = {'inv_category', 'inv_cat_des'}


class Req_Form(forms.ModelForm):
    class Meta:
        model = Requirements
        fields = {'inv_item', 'req_quantity', 'req_type'}
    
    def __init__(self, *args, **kwargs):
        user = kwargs.pop('user', None)
        super(Req_Form, self).__init__(*args, **kwargs)
        if user:
            self.fields['inv_item'].queryset = Inv_Item.objects.filter(user=user, item_type__in=['Others', 'Semi-Finished Goods'])
        
class Delivery_Order_Form(forms.ModelForm):
    class Meta:
        model = Delivery_Order
        fields = ['date', 'quantity', 'notes']


class Store_form(forms.ModelForm):
    class Meta:
        model = Inv_Stores
        fields = {'inv_store', 'inv_store_des', 'inv_cat'}

    def __init__(self, *args, **kwargs):
        user = kwargs.pop('user', None)
        super(Store_form, self).__init__(*args, **kwargs)
        if user:
            self.fields['inv_cat'].queryset = Inventory_Category.objects.filter(user=user)

class Stock_Itemform(forms.ModelForm):
    class Meta:
        model = Inv_Item
        fields = {'inv_cat', 'item_name', 'unit', 'current_stock', 'buying_price', 'min_stock', 'max_stock', 'label', 'store', 'standard_lead_time', 'tat_choice', 'method', 'item_type'}

    def __init__(self, *args, **kwargs):
        user = kwargs.pop('user', None)
        super(Stock_Itemform, self).__init__(*args, **kwargs)
        if user:
            self.fields['inv_cat'].queryset = Inventory_Category.objects.filter(user=user)
            self.fields['store'].queryset = Inv_Stores.objects.filter(user=user)
        self.fields['item_name'].required = False


class AddStock_form(forms.ModelForm):
    class Meta:
        model = Stock_Refill
        fields = {'add_to_store', 'inv_item', 'quantity', 'date'}
    
    def __init__(self, *args, **kwargs):
        user = kwargs.pop('user', None)
        initial_inv_item = kwargs.pop('initial_inv_item', None)
        initial_store = kwargs.pop('initial_store', None)
        super(AddStock_form, self).__init__(*args, **kwargs)
        if user:
            self.fields['add_to_store'].queryset = Inv_Stores.objects.filter(user=user)
            self.fields['inv_item'].queryset = Inv_Item.objects.filter(user=user)
        
        if initial_store:
            self.fields['add_to_store'].initial = initial_store
        
        if initial_inv_item:
            self.fields['inv_item'].initial = initial_inv_item

class Add_StockBatchform(forms.ModelForm):
    batch_number = forms.CharField(required=False)
    expiry_month = forms.ChoiceField(
        choices=[('', 'Month')] + [(str(i), calendar.month_name[i]) for i in range(1, 13)],
        required=False,  # Make optional
        widget=forms.Select(attrs={'class': 'form-control'})
    )
    expiry_year = forms.ChoiceField(
        choices=[('', 'Year')] + [(str(year), str(year)) for year in range(datetime.date.today().year, datetime.date.today().year + 20)],
        required=False,  # Make optional
        widget=forms.Select(attrs={'class': 'form-control'})
    )
    new_price = forms.DecimalField(required=False)
    class Meta:
        model = Inv_item_batches
        fields = ['batch_number', 'quantity', 'new_price', 'expiry_month', 'expiry_year']

    def save(self, commit=True):
        instance = super().save(commit=False)
        expiry_month = self.cleaned_data.get('expiry_month')
        expiry_year = self.cleaned_data.get('expiry_year')

        if expiry_month and expiry_year: 
            instance.expiry_date = datetime.date(int(expiry_year), int(expiry_month), 1)
        else:
            instance.expiry_date = None 

        if commit:
            instance.save()
        return instance



class ReduceStock_form(forms.ModelForm):
    class Meta:
        model = Stock_Usage
        fields = {'from_store', 'move_to_store', 'inv_item', 'quantity', 'date'}
    
    def __init__(self, *args, **kwargs):
        user = kwargs.pop('user', None)
        initial_inv_item = kwargs.pop('initial_inv_item', None)
        initial_store = kwargs.pop('initial_store', None)
        super(ReduceStock_form, self).__init__(*args, **kwargs)
        if user:
            self.fields['from_store'].queryset = Inv_Stores.objects.filter(user=user)
            self.fields['move_to_store'].queryset = Inv_Stores.objects.filter(user=user)
            self.fields['inv_item'].queryset = Inv_Item.objects.filter(user=user)

        if initial_store:
            self.fields['from_store'].initial = initial_store

        if initial_inv_item:
            self.fields['inv_item'].initial = initial_inv_item


class Vendor_form(forms.ModelForm):
    vend_email = forms.EmailField(required=False)
    class Meta:
        model = Vendors
        fields = {'inv_cat', 'vend_comname', 'first_name', 'last_name', 'vend_phn', 'vend_email', 'address', 'city', 'state', 'country', 'gstin', 'lisc_no', 'pin'}

    def __init__(self, *args, **kwargs):
        user = kwargs.pop('user', None)
        super(Vendor_form, self).__init__(*args, **kwargs)
        if user:
            self.fields['inv_cat'].queryset = Inventory_Category.objects.filter(user=user)

class VendorItemMappingForm(forms.ModelForm):
    class Meta:
        model = VendorItemMapping
        fields = [
            'inventory_item', 'vendor_item_code', 'vendor_item_name',
            'minimum_order_quantity', 'standard_unit_price', 'lead_time_days',
            'is_preferred_vendor', 'is_active'
        ]
        widgets = {
            
            'inventory_item': forms.Select(attrs={'class': 'form-select form-select-solid', 'placeholder': 'Select Inventory Item'}),
            'vendor_item_code': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Vendor\'s item code'}),
            'vendor_item_name': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'How vendor refers to this item'}),
            'minimum_order_quantity': forms.NumberInput(attrs={'class': 'form-control', 'step': '0.01'}),
            'standard_unit_price': forms.NumberInput(attrs={'class': 'form-control', 'step': '0.01'}),
            'lead_time_days': forms.NumberInput(attrs={'class': 'form-control'}),
            
            'is_preferred_vendor': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'is_active': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
        }

    def __init__(self, *args, **kwargs):
        user = kwargs.pop('user', None)
        super().__init__(*args, **kwargs)
        
        if user:
            
            self.fields['inventory_item'].queryset = Inv_Item.objects.filter(user=user)

class PO_Form(forms.ModelForm):
    class Meta:
        model = PO
        fields = ['vendor', 'lead_time', 'priority', 'payment_cycle', 'title', 'instructions', 'date', 'billing_address', 'shipping_address']

    def __init__(self, *args, **kwargs):
        user = kwargs.pop('user', None)
        super(PO_Form, self).__init__(*args, **kwargs)
        if user:
            self.fields['vendor'].queryset = Vendors.objects.filter(user=user)
            self.fields['billing_address'].queryset = Billing_Details.objects.filter(user=user)
            self.fields['shipping_address'].queryset = Shipping_Details.objects.filter(user=user)


class PO_Itemform(forms.ModelForm):
    class Meta:
        model = PO_Invitem
        fields = ['inv_item', 'quantity', 'price', 'tax_rate']
    
    def __init__(self, *args, **kwargs):
        user = kwargs.pop('user', None)
        super(PO_Itemform, self).__init__(*args, **kwargs)
        if user:
            self.fields['inv_item'].queryset = Inv_Item.objects.filter(user=user)


class Billing_form(forms.ModelForm):
    class Meta:
        model = Billing_Details
        fields = ['title', 'address', 'city', 'state', 'country', 'gstin', 'lisc_no', 'pin']

class Shipping_form(forms.ModelForm):
    class Meta:
        model = Shipping_Details
        fields = ['title', 'address', 'city', 'state', 'country', 'gstin', 'lisc_no', 'pin']

class Master_Req_Form(forms.ModelForm):
    class Meta:
        model = Master_requirements
        fields = {'inv_item', 'req_quantity', 'unit', 'production_stage'}
    
    def __init__(self, *args, **kwargs):
        user = kwargs.pop('user', None)
        workflow_stages = kwargs.pop('workflow_stages', None)
        super(Master_Req_Form, self).__init__(*args, **kwargs)
        if user:
            self.fields['inv_item'].queryset = Inv_Item.objects.filter(user=user, item_type__in=['Others', 'Semi-Finished Goods'])
        if workflow_stages is not None:
            self.fields['production_stage'].queryset = workflow_stages
        self.fields['production_stage'].required = False


class Req_ruleform(forms.ModelForm):
    class Meta:
        model = Master_requirements
        fields = {'rule_capacity', 'rule_unit', 'standard_output'}


class Edit_masterreqform(forms.ModelForm):
    class Meta:
        model = Master_requirements
        fields = {'inv_item', 'req_quantity', 'unit', 'rule_capacity', 'rule_unit', 'standard_output', 'inv_cat', 'tat'}
    
    def __init__(self, *args, **kwargs):
        user = kwargs.pop('user', None)
        super(Edit_masterreqform, self).__init__(*args, **kwargs)
        if user:
            self.fields['inv_item'].queryset = Inv_Item.objects.filter(user=user)
            self.fields['inv_cat'].queryset = Inventory_Category.objects.filter(user=user)



class Varform(forms.ModelForm):
    class Meta:
        model = ProjectVariation
        fields = {'name'}
    


class Procomponent(forms.ModelForm):
    class Meta:
        model = ProjectComponent
        fields = {'prod_master', 'quantity', 'custom_notes'}
    
    def __init__(self, *args, **kwargs):
        user = kwargs.pop('user', None)
        super(Procomponent, self).__init__(*args, **kwargs)
        if user:
            self.fields['prod_master'].queryset = Product_Master.objects.filter(user=user)
        else:
            print("No user provided to form!")










