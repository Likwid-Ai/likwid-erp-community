# new model from fastrack 
from django.db import models
import uuid
from django.db.models.fields.related import ForeignKey, OneToOneField, ManyToManyField
from datetime import datetime
from django.contrib.auth.models import User
from django.contrib.auth import get_user_model
from django.template.defaultfilters import slugify
import string
import random
from datetime import timedelta, date
from django.utils import timezone
from django.db.models import Sum
from decimal import Decimal, ROUND_CEILING
from django.utils.timezone import now
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity
import numpy as np
from .functions import find_similar_orders
from django.core.exceptions import ValidationError
from django.apps import apps
from django.contrib import messages, auth
from django.conf import settings


#Create your models here.

user = get_user_model()


#Customer Models

class Cust_category(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, null=False, blank=False)
    cust_category = models.CharField(max_length=254, unique=False, blank=False, null=True)
    description = models.TextField(max_length=5000, blank = True, null = True)
    created = models.DateTimeField(auto_now_add=True)
    cat_slug = models.SlugField(max_length=200, unique=True, default='Null', null=False)

    def __str__(self):
            return f'{self.cust_category}'
    
    def save(self, *args, **kwargs):
        self.cat_slug = slugify(self.user.username+self.cust_category)
        super().save(*args, **kwargs)


class Customer(models.Model):
    cust_id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    cust_code = models.CharField(max_length=254, unique=True, blank=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, null=False, blank=False)
    category = models.ForeignKey(Cust_category,on_delete=models.CASCADE, null=True, blank=True)
    cust_comname = models.CharField(max_length=254, blank = False, null = False)
    first_name = models.CharField(max_length=254, blank = False, null = False)
    last_name = models.CharField(max_length=300, blank = False, null = False)
    cust_phn = models.BigIntegerField(null=False, blank=False)
    cust_email = models.EmailField(max_length=254, blank = True, null = True)
    address = models.TextField(max_length=5000, blank = True, null = True)
    city = models.CharField(max_length=254, blank = True, null = True)
    state = models.CharField(max_length=254, blank = True, null = True)
    country = models.CharField(max_length=254, blank = True, null = True)
    gstin = models.CharField(max_length=254, blank = True, null = True)
    lisc_no = models.CharField(max_length=254, blank = True, null = True)
    pin = models.BigIntegerField(null=False, blank=False)
    created = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f'{self.cust_comname}'
    
    def save(self, *args, **kwargs):
        if not self.cust_code:
            self.cust_code = self.generate_customer_code()
        super().save(*args, **kwargs)

    def generate_customer_code(self):      
        prefix = "CLI-"
        length = 5
        while True:
            number_part = ''.join(random.choices(string.digits, k=length))
            code = f"{prefix}{self.user.id}-{number_part}"
            if not Customer.objects.filter(cust_code=code).exists():
                return code


class Product_Category(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, null=False, blank=False)
    prod_category = models.CharField(max_length=254, unique=False, blank=False, null=True)
    prod_cat_des = models.TextField(max_length=5000, blank = True, null = True)
    created = models.DateTimeField(auto_now_add=True)
    prod_cat_slug = models.SlugField(max_length=200, unique=True, default='Null', null=False)

    def __str__(self):
            return f'{self.prod_category}'
    
    def save(self, *args, **kwargs):
        self.prod_cat_slug = slugify(self.user.username+self.prod_category)
        super().save(*args, **kwargs)


class Product_Master(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, null=False, blank=False)
    prod_cat = models.ForeignKey(Product_Category, on_delete=models.SET_NULL, null='Nill', blank=True)
    prod_master_name = models.CharField(max_length=254, blank=False, null = False)
    created = models.DateTimeField(auto_now_add=True)
    prod_master_slug = models.SlugField(max_length=200, unique=True, default='Null', null=False)

    def __str__(self):
            return f'{self.prod_master_name}'
    
    def save(self, *args, **kwargs):
        self.prod_master_slug = slugify(self.user.username+self.prod_master_name)
        super().save(*args, **kwargs)


class Projects(models.Model):
    project_id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, null=False, blank=False)
    name = models.CharField(max_length=254, blank=False, null = False)
    created = models.DateTimeField(auto_now_add=True)


    def __str__(self):
        return self.name


class ProjectVariation(models.Model):
    project = models.ForeignKey(Projects, related_name='variations', on_delete=models.CASCADE)
    name = models.CharField(max_length=254)
    is_default = models.BooleanField(default=False)
    created = models.DateTimeField(auto_now_add=True)
    
    def __str__(self):
        return f"{self.project.name} - {self.name}"



class ProjectComponent(models.Model):
    pro_var = models.ForeignKey(ProjectVariation, related_name='components', on_delete=models.CASCADE)
    prod_master = models.ForeignKey(Product_Master, on_delete=models.CASCADE)
    inv_item = models.ForeignKey('flow.Inv_Item', on_delete=models.SET_NULL, null=True, blank=True)
    quantity = models.PositiveIntegerField(default=1)
    custom_notes = models.TextField(blank=True, null=True)

    component_cost = models.DecimalField(max_digits=15, decimal_places=2, default=0)
        
    def calculate_component_cost(self):
        if self.inv_item:
            requirements = Master_requirements.objects.filter(parent_item=self.inv_item)
        else:
            requirements = Master_requirements.objects.filter(prod_master=self.prod_master)
        total_cost = 0
        for req in requirements:
                required_qty = req.req_quantity * self.quantity
                valuation_method = req.inv_item.method  # 'FIFO', 'LIFO', 'FEFO', 'WA'
                current_stock = req.inv_item.current_stock
                current_stock_cost = current_stock * req.inv_item.buying_price
                batches = Inv_item_batches.objects.filter(inv_item=req.inv_item, quantity__gt=0)
                if not batches.exists() and current_stock <= 0:
                    total_cost += required_qty * req.inv_item.buying_price
                    continue
                    
                if valuation_method == 'WA':  # Weighted Average
                    total_qty = current_stock + sum(batch.quantity for batch in batches)
                    total_value = current_stock_cost + sum(batch.quantity * batch.new_price for batch in batches)
                    
                    if total_qty > 0:
                        avg_price = total_value / total_qty
                        item_cost = required_qty * avg_price
                    else:
                        item_cost = required_qty * req.inv_item.buying_price
                        
                    total_cost += item_cost
                    
                else:
                    if valuation_method == 'FIFO':
                        batches = batches.order_by('entry_date')
                    elif valuation_method == 'LIFO':
                        batches = batches.order_by('-entry_date')
                    elif valuation_method == 'FEFO':
                        batches = batches.order_by('expiry_date')
                    
                    remaining_qty = required_qty
                    item_cost = 0
                    if current_stock > 0:
                        if remaining_qty <= current_stock:
                            item_cost += remaining_qty * req.inv_item.buying_price
                            remaining_qty = 0
                        else:
                            item_cost += current_stock * req.inv_item.buying_price
                            remaining_qty -= current_stock
                    
                    for batch in batches:
                        if remaining_qty <= 0:
                            break
                            
                        if batch.quantity <= remaining_qty:
                            item_cost += batch.quantity * batch.new_price
                            remaining_qty -= batch.quantity
                        else:
                            item_cost += remaining_qty * batch.new_price
                            remaining_qty = 0
                    if remaining_qty > 0:
                        item_cost += remaining_qty * req.inv_item.buying_price
                        
                    total_cost += item_cost
            
        self.component_cost = total_cost
        self.save()
        return self.component_cost
        
    def __str__(self):
        item_name = self.inv_item.item_name if self.inv_item else self.prod_master.prod_master_name
        return f"{self.pro_var.name} - {item_name} (x{self.quantity})"



class Workflow(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, null=False, blank=False)
    prod_master = models.ForeignKey(Product_Master,on_delete=models.SET_NULL, null='Nill', blank=True)
    inv_item = models.ForeignKey('flow.Inv_Item', on_delete=models.SET_NULL, null=True, blank=True)
    wf_step = models.CharField(max_length=254, blank=False, null = False)
    wf_step_number = models.BigIntegerField(null=False, blank=False)
    actionchoice = (
        ('Pending', 'Pending'),
        ('In Progress','In Progress'),
        ('Completed','Completed'),
        ('Delayed','Delayed'),
    )
    actions = models.CharField(choices=actionchoice, max_length=50, null=True, blank=True)
    tat = models.BigIntegerField(null=True, blank=True)
    tat_unitchoice = (
        ('Month', 'Months'),
        ('Weeks','Weeks'),
        ('Days','Days'),
        ('Minutes','Minutes'), 
    )
    tat_choice = models.CharField(choices=tat_unitchoice,max_length=20, null=True, blank=True, default='Days')

    def __str__(self):
            return f'{self.wf_step}'

class Inventory_Category(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, null=False, blank=False)
    inv_category = models.CharField(max_length=254, unique=False, blank=False, null=True)
    inv_cat_des = models.TextField(max_length=5000, blank = True, null = True)
    created = models.DateTimeField(auto_now_add=True)
    inv_cat_slug = models.SlugField(max_length=200, unique=True, default='Null', null=False)

    def __str__(self):
            return f'{self.inv_category}'
    
    def save(self, *args, **kwargs):
        self.inv_cat_slug = slugify(self.user.username+self.inv_category)
        super().save(*args, **kwargs)

class Inv_Stores(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, null=False, blank=False)
    inv_store = models.CharField(max_length=254, unique=False, blank=False, null=True)
    inv_store_des = models.TextField(max_length=5000, blank = True, null = True)
    created = models.DateTimeField(auto_now_add=True)
    inv_cat = models.ForeignKey(Inventory_Category,on_delete=models.CASCADE, null='Nill', blank=True)
    inv_store_slug = models.SlugField(max_length=200, unique=True, default='Null', null=False)

    def __str__(self):
        return f'{self.inv_store}'
    
    def save(self, *args, **kwargs):
        self.inv_store_slug = slugify(self.user.username+self.inv_store)
        super().save(*args, **kwargs)


#from Predictions.model_extensions import InventoryPredictionMixin

class Inv_Item(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, null=False, blank=False)
    inv_cat = models.ForeignKey(Inventory_Category,on_delete=models.SET_NULL, null='Nill', blank=True)
    created = models.DateTimeField(auto_now_add=True)
    item_code = models.CharField(max_length=254, unique=True, blank=True)
    item_name = models.CharField(max_length=254, unique=False, blank=False)
    unitchoice = (
        ('Kg', 'Kg'),
        ('Grams', 'Grams'),
        ('No', 'No'),
        ('Mtr', 'Mtr'),
        ('Ltr', 'Ltr'),
        ('Tonne', 'Tonne'),
        ('Metric Tonne', 'Metric Tonne'),
        ('Quintal', 'Quintal'),
        ('Nill', 'Nill'),
    )
    unit = models.CharField(choices=unitchoice, max_length=25, null=True, blank=True)
    current_stock = models.DecimalField(max_digits=10, decimal_places=2, null=False, blank=False, default=0)
    min_stock = models.DecimalField(max_digits=10, decimal_places=2, null=False, blank=False, default=0)
    max_stock = models.DecimalField(max_digits=10, decimal_places=2, null=False, blank=False,default=0)
    buying_price = models.DecimalField(max_digits=10, decimal_places=2, null=False, blank=False,default=0)
    packing_size = models.DecimalField(max_digits=10, decimal_places=2, null=False, blank=False,default=0)
    pack_unit = models.CharField(choices=unitchoice, max_length=25, null=True, blank=True)
    pack_type_choice = (
        ('Carton', 'Carton'),
        ('Bag', 'Bag'),
        ('Roll', 'Roll'),
    )
    pack_type = models.CharField(choices=pack_type_choice, max_length=25, null=True, blank=True)
    labelchoice = (
        ('High', 'High'),
        ('Medium', 'Medium'),
        ('Low', 'Low'),
    )
    method_choice = (
        ('FIFO', 'First In, First Out'),
        ('LIFO', 'Last In, First Out'),
        ('WA', 'Weighted Average'),
        ('FEFO', 'First Expiry, First Out'),
    )
    method = models.CharField(choices=method_choice, max_length=8, default='FIFO',null=False,blank=False)
    label = models.CharField(choices=labelchoice, max_length=25, null=True, blank=True)
    pack_number = models.DecimalField(max_digits=10, decimal_places=2, null=False, blank=False,default=0)
    store = models.ForeignKey(Inv_Stores, on_delete=models.CASCADE, null='Nill', blank=True)
    standard_lead_time = models.BigIntegerField(null=False, blank=False, default='0')
    tat_unitchoice = (
        ('Month', 'Months'),
        ('Weeks','Weeks'),
        ('Days','Days'),
        ('Minutes','Minutes'), 
    )
    tat_choice = models.CharField(choices=tat_unitchoice,max_length=20, null=True, blank=True, default='Days')
    inv_cost = models.DecimalField(max_digits=10, decimal_places=2, null=False, blank=False, default=0)
    average_monthly_consumption = models.DecimalField(max_digits=10, decimal_places=2, null=False, blank=False, default=0)
    out_of_stock_rate = models.DecimalField(max_digits=10, decimal_places=2, null=False, blank=False, default=0)
    cost_of_carry = models.DecimalField(max_digits=10, decimal_places=2, null=False, blank=False, default=0)
    holding_period = models.BigIntegerField(null=False, blank=False, default='0')
    wastage = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True, default=0)
    waste_cost = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True, default=0)
    updated = models.DateTimeField(null=True, blank=True)
    item_type_choice = (
        ('Finished Goods', 'Finished Goods'),
        ('Semi-Finished Goods', 'Semi-Finished Goods'),
        ('Raw Material', 'Raw Material'),
        ('Others', 'Others'),
        ('Machinery Parts','Machinery Parts')
    )
    item_type = models.CharField(choices=item_type_choice, max_length=25, default='Others', null=False, blank=False)
    prod_plan = models.ForeignKey('spout.Production_Plan', on_delete=models.CASCADE,
                                 null=True, blank=True, related_name='inv_item_prod_plans')

    def __str__(self):
            return f'{self.item_name}'


    def save(self, *args, **kwargs):
        update_fields = kwargs.get('update_fields')
        update_fields_set = set(update_fields) if update_fields else None

        if not self.user:
            self.user = kwargs.get('user')

        if not self.item_code:
            self.item_code = self.generate_item_code()
        
        if self.unit == self.pack_unit and self.packing_size > 0:
            self.pack_number = self.current_stock / self.packing_size
        
        if self.current_stock > 0:
             self.inv_cost = self.current_stock * self.buying_price
        
        if self.wastage:
            self.waste_cost = self.wastage * self.buying_price
        
        self.update_holding_period()
        

        super(Inv_Item, self).save(*args, **kwargs)

        self.calculate_average_monthly_consumption()

    def update_holding_period(self):
        # When stock is refilled
        if self.current_stock > 0 and self.updated is None:
            self.updated = now()  # Record the date of refill
            self.holding_period = 0  # Reset holding period to 0
        # Calculate holding period if stock turns zero
        elif self.current_stock == 0 and self.updated:
            self.holding_period = (now().date() - self.updated.date()).days
            self.last_refill_date = None  # Reset the last refill date
    
    def calculate_average_monthly_consumption(self):
        six_months_ago = now() - timedelta(days=180)
        consumption_records = Stock_Usage.objects.filter(inv_item=self, date__gte=six_months_ago)
        total_consumed = consumption_records.aggregate(total=Sum('quantity'))['total'] or 0
        self.average_monthly_consumption = total_consumed / 6
    
    def get_starting_balance(self):
        total_refills = Stock_Refill.objects.filter(inv_item=self).aggregate(Sum('quantity'))['quantity__sum'] or 0
        total_usages = Stock_Usage.objects.filter(inv_item=self).aggregate(Sum('quantity'))['quantity__sum'] or 0
        return total_refills - total_usages
    
    def get_final_balance(self, date):
        if isinstance(date, datetime):
            end_of_day = date.replace(hour=23, minute=59, second=59, microsecond=999999)
        else:
            end_of_day = datetime.combine(date, datetime.max.time())
        total_refills = Stock_Refill.objects.filter(inv_item=self, date__lt=end_of_day).aggregate(Sum('quantity'))['quantity__sum'] or 0
        total_usages = Stock_Usage.objects.filter(inv_item=self, date__lt=end_of_day).aggregate(Sum('quantity'))['quantity__sum'] or 0
        return total_refills - total_usages


    def generate_item_code(self):      
        prefix = "STOCK-"
        length = 5
        while True:
            number_part = ''.join(random.choices(string.digits, k=length))
            code = f"{prefix}{self.user.id}-{number_part}"
            if not Inv_Item.objects.filter(item_code=code).exists():
                return code

class Sales_Order(models.Model):
    so_id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    so_code = models.CharField(max_length=254, unique=True, blank=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, null=False, blank=False)
    sender = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, related_name='so_sender', null='Non-User', blank=True)
    receiver = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='so_receiver', null='None', blank=True)
    customer = models.ForeignKey(Customer, on_delete=models.CASCADE, null=False, blank=False)
    total_amount = models.DecimalField(max_digits=15, decimal_places=2, default=0)
    tax_amount = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    final_amount = models.DecimalField(max_digits=15, decimal_places=2, default=0)
    ref_no = models.CharField(max_length=254, blank=False, null = False)

    def __str__(self):
        return f'{self.so_code}'
    
    def save(self, *args, **kwargs):
        if not self.so_code:
            self.so_code = self.generate_so_code()
        
        super().save(*args, **kwargs)
    
    def generate_so_code(self):      
        prefix = "SO-"
        length = 5
        while True:
            number_part = ''.join(random.choices(string.digits, k=length))
            code = f"{prefix}{self.user.id}-{number_part}"
            if not Sales_Order.objects.filter(so_code=code).exists():
                return code


class Orders(models.Model):
    order_code = models.CharField(max_length=254, unique=True, blank=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, null=False, blank=False)
    so = models.ForeignKey(Sales_Order, on_delete=models.SET_NULL, null='Non-User', blank=True)
    sender = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, related_name='order_sender', null='Non-User', blank=True)
    receiver = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='order_receiver', null=True, blank=True)
    customer = models.ForeignKey(Customer, on_delete=models.SET_NULL, null='Non-User', blank=True)
    prod_cat = models.ForeignKey(Product_Category, on_delete=models.SET_NULL, null='Nill', blank=True)
    prod_master = models.ForeignKey(Product_Master,on_delete=models.SET_NULL, null='Nill', blank=True)
    inv_item = models.ForeignKey(Inv_Item, on_delete=models.SET_NULL, null='Nill', blank=True)
    order_name = models.CharField(max_length=254, blank=False, null = False)
    order_code_manual = models.CharField(max_length=254, blank=True, null = True)
    order_specification = models.CharField(max_length=254, blank=False, null = False)
    remarks = models.CharField(max_length=254, blank=False, null = False)
    order_quantity = models.DecimalField(max_digits=10, decimal_places=2, null=False, blank=False)
    order_rate = models.DecimalField(max_digits=10, decimal_places=2, null=False, blank=False)
    print_rate = models.DecimalField(max_digits=10, decimal_places=2, null=False, blank=False)
    order_value = models.DecimalField(max_digits=10, decimal_places=2, null=False, blank=False, default=Decimal('0.00'))
    tax_rate = models.FloatField(null = False, blank = False, default=Decimal('0.00'))
    tax_value = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal('0.00'))
    subtotal = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal('0.00'))
    order_details = models.TextField(max_length=10000, blank=False, null = False)
    delivery_period = models.BigIntegerField(null=True, blank=False)
    delivery_date = models.DateField(null=True, blank=True) 
    delivery_status_choice = (
        ('Pending', 'Pending'),
        ('Delivered','Delivered'),
        ('Cancelled','Cancelled'),
        ('Ready','Ready'),
    )
    del_status = models.CharField(choices=delivery_status_choice, max_length=50, null=True, blank=True)
    current_status_choice = models.ForeignKey(Workflow, on_delete=models.SET_NULL, null='Nill', blank=True)
    created = models.DateTimeField(auto_now_add=True)
    actual_delivery_date = models.DateField(null=True, blank=True)
    actual_tat = models.BigIntegerField(null=True, blank=True)
    tat_difference = models.BigIntegerField(null=True, blank=True)
    expedition = models.FloatField(null=True, blank=True)

    def __str__(self):
        return f'{self.order_name}-{self.order_code}'
    
    def save(self, *args, **kwargs):
        update_fields = kwargs.get('update_fields')
        update_fields_set = set(update_fields) if update_fields else None
        is_new_order = self._state.adding

        if not self.user:
            self.user = kwargs.get('user')
        
        order_quantity = self.order_quantity if self.order_quantity is not None else Decimal(0)
        order_rate = self.order_rate if self.order_rate is not None else Decimal(0)
        tax_rate = self.tax_rate if self.tax_rate is not None else 0.0
        tax_rate_decimal = Decimal(tax_rate)
        self.order_value = order_quantity * order_rate
        self.tax_value = (tax_rate_decimal * self.order_value) / Decimal(100)
        self.subtotal = self.order_value + self.tax_value

        if not self.order_code:
            self.order_code = self.generate_order_code()
        
        if self.prod_master:
            self.prod_cat = self.prod_master.prod_cat

        # Respect explicit delivery_date updates (scheduler/API) and avoid overriding them.
        # Recalculate only on normal/full saves or when ETA-driving fields are being updated.
        eta_recalc_fields = {
            'prod_master', 'inv_item', 'order_quantity', 'delivery_period', 'delivery_date'
        }
        should_recalculate_eta = (
            update_fields_set is None
            or bool(update_fields_set & eta_recalc_fields)
        )
        explicit_delivery_date_update_only = (
            update_fields_set is not None
            and 'delivery_date' in update_fields_set
            and update_fields_set.isdisjoint({'prod_master', 'inv_item', 'order_quantity', 'delivery_period'})
        )

        if should_recalculate_eta and not explicit_delivery_date_update_only:
            # Convert workflow TAT to days using each stage unit.
            # Previous logic summed raw tat and treated it as days, which could push ETC years ahead.
            total_tat_days = Decimal('0')
            if self.inv_item:
                workflows = Workflow.objects.filter(inv_item=self.inv_item).only('tat', 'tat_choice')
            else:
                workflows = Workflow.objects.filter(prod_master=self.prod_master).only('tat', 'tat_choice')
            for wf in workflows:
                if wf.tat is None:
                    continue
                tat_value = Decimal(str(wf.tat))
                unit = (wf.tat_choice or 'Days').strip()
                if unit in ('Month', 'Months'):
                    total_tat_days += tat_value * Decimal('30')
                elif unit == 'Weeks':
                    total_tat_days += tat_value * Decimal('7')
                elif unit == 'Minutes':
                    # Manufacturing baseline: 8-hour day
                    total_tat_days += tat_value / Decimal('480')
                else:
                    # Days (default/fallback)
                    total_tat_days += tat_value

            total_days_int = int(total_tat_days.to_integral_value(rounding=ROUND_CEILING)) if total_tat_days > 0 else 0
            self.delivery_period = total_days_int

            if order_applies_stock_buffer_etc(self):
                self.delivery_date = order_stock_buffer_etc_date(self)
            elif self.delivery_period:
                self.delivery_date = timezone.now().date() + timedelta(days=self.delivery_period)
        
        if self.actual_delivery_date and self.created:
            self.actual_tat = (self.actual_delivery_date - self.created.date()).days
            self.tat_difference = self.actual_tat - self.delivery_period
            
            if self.delivery_period != 0:
                self.expedition = (self.tat_difference / self.delivery_period) * 100
            else:
                self.expedition = 0

        self.order_value = self.order_quantity * self.order_rate

        in_stock = False
        if self.inv_item:
            from .functions import availability_of_stock
            av_qty = availability_of_stock(self.inv_item)
            if av_qty >= (self.order_quantity or Decimal('0')):
                in_stock = True
                if (self.del_status in (None, '', 'Pending')):
                    self.del_status = 'Ready'

        super(Orders, self).save(*args, **kwargs)
        if not is_new_order:
            return

        if not Order_WF.objects.filter(order=self).exists():
            if self.inv_item:
                workflows = Workflow.objects.filter(inv_item=self.inv_item)
            else:
                workflows = Workflow.objects.filter(prod_master=self.prod_master)
            for wf in workflows:
                Order_WF.objects.create(
                    user=self.user,
                    prod_master=self.prod_master,
                    inv_item=self.inv_item,
                    order=self,
                    owf_step=wf.wf_step,
                    owf_step_number=wf.wf_step_number,
                    actions=wf.actions,
                    tat=wf.tat,
                    tat_choice=wf.tat_choice,
                )
        if not Master_order_requirements.objects.filter(order=self).exists():
            if self.inv_item:
                master_reqs = Master_requirements.objects.filter(parent_item=self.inv_item)
            else:
                master_reqs = Master_requirements.objects.filter(prod_master=self.prod_master)
            for mr in master_reqs:
                try:
                    ord_req_code = mr.code_name.code_name
                except AttributeError:
                    ord_req_code = mr.req_name
                Master_order_requirements.objects.create(
                    user = self.user,
                    prod_master = self.prod_master,
                    inv_item=self.inv_item,
                    order = self,
                    ord_req_name= mr.req_name,
                    ord_req_code = ord_req_code,
                    ord_req_number = mr.req_number,
                    unit = mr.unit,
                    tat = mr.tat,
                    inv_cat = mr.inv_cat,
                    ord_req_quantity= (
                        (self.order_quantity / mr.standard_output) * mr.req_quantity
                        if mr.standard_output
                        else self.order_quantity * mr.req_quantity
                    )
                )

    def generate_order_code(self):      
        prefix = "ORD-"
        length = 5
        while True:
            number_part = ''.join(random.choices(string.digits, k=length))
            code = f"{prefix}{self.user.id}-{number_part}"
            if not Orders.objects.filter(order_code=code).exists():
                return code
            
STOCK_BUFFER_ETC_DAYS = 4


def order_applies_stock_buffer_etc(order, has_dist_plan=None):
    """
    True when the order has no Dist_plan row and enough on-hand stock to fulfill qty.
    Used for ETC = received date + STOCK_BUFFER_ETC_DAYS (no manufacturing lead time).
    """
    if not order.inv_item_id:
        return False
    if has_dist_plan is None:
        if order.pk:
            from spout.models import Dist_plan
            has_dist_plan = Dist_plan.objects.filter(order_id=order.pk).exists()
        else:
            has_dist_plan = False
    if has_dist_plan:
        return False
    from .functions import availability_of_stock
    try:
        av_qty = availability_of_stock(order.inv_item)
    except Exception:
        return False
    return av_qty >= (order.order_quantity or Decimal('0'))


def order_stock_buffer_etc_date(order):
    """Calendar date for stock-buffer ETC (order received + buffer days)."""
    received = order.created.date() if order.created else timezone.now().date()
    return received + timedelta(days=STOCK_BUFFER_ETC_DAYS)


class Order_WF(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, null=False, blank=False)
    prod_master = models.ForeignKey(Product_Master,on_delete=models.SET_NULL, null='Nill', blank=True)
    inv_item = models.ForeignKey(Inv_Item, on_delete=models.SET_NULL, null=True, blank=True)
    order = models.ForeignKey(Orders,on_delete=models.CASCADE, null='Nill', blank=True)
    owf_step = models.CharField(max_length=254, blank=False, null = False)
    owf_step_number = models.BigIntegerField(null=False, blank=False, default='Nill')
    actionchoice = (
        ('Pending', 'Pending'),
        ('In Progress','In Progress'),
        ('Completed','Completed'),
        ('Delayed','Delayed'),
    )
    actions = models.CharField(choices=actionchoice, max_length=50, null=True, blank=True)
    tat = models.BigIntegerField(null=True, blank=True)
    tat_unitchoice = (
        ('Month', 'Months'),
        ('Weeks','Weeks'),
        ('Days','Days'),
        ('Minutes','Minutes'), 
    )
    tat_choice = models.CharField(choices=tat_unitchoice,max_length=20, null=True, blank=True, default='Days')
    created = models.DateTimeField(auto_now_add=True)
    updated = models.DateTimeField(auto_now_add=True)

    def __str__(self):
            return f'{self.owf_step}'
    
    

    

class Requirements(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, null=False, blank=False)
    order = models.ForeignKey(Orders,on_delete=models.CASCADE, null='Nill', blank=True)
    inv_item = models.ForeignKey(Inv_Item,on_delete=models.CASCADE, null=True, blank=True)
    req_name = models.CharField(max_length=254, blank=False, null = False)
    req_number = models.BigIntegerField(null=False, blank=False, default='1')
    inv_cat = models.ForeignKey(Inventory_Category,on_delete=models.CASCADE, null='Nill', blank=True)
    req_quantity = models.DecimalField(max_digits=10, decimal_places=2, null=False, default=0, blank=False)
    type_choice = (
        ('Dynamic', 'Dynamic'),
        ('Fixed', 'Fixed'),
    )
    req_type = models.CharField(choices=type_choice, max_length=25, null=True, default='Nill', blank=True)
    unitchoice = (
        ('Kg', 'Kg'),
        ('Grams', 'Grams'),
        ('No', 'No'),
        ('Mtr', 'Mtr'),
        ('Nill', 'Nill'),
        ('Ltr', 'Ltr'),
        ('Tonne', 'Tonne'),
        ('Metric Tonne', 'Metric Tonne'),
        ('Quintal', 'Quintal'),
    )
    unit = models.CharField(choices=unitchoice, max_length=25, null=True, default='Nill', blank=True)
    actionchoice = (
        ('Pending', 'Pending'),
        ('To Be Ordered','To Be Ordered'),
        ('Ordered','Ordered'),
        ('In-Stock','In-Stock'),
        ('Delayed','Delayed'),
    )
    action = models.CharField(choices=actionchoice, max_length=50, null=True, blank=True)
    created = models.DateTimeField(auto_now_add=True)
    updated = models.DateTimeField(auto_now_add=True)
    tat = models.BigIntegerField(null=False, blank=False)
    tat_unitchoice = (
        ('Month', 'Months'),
        ('Weeks','Weeks'),
        ('Days','Days'),
        ('Minutes','Minutes'), 
    )
    tat_choice = models.CharField(choices=tat_unitchoice,max_length=20, null=True, blank=True, default='Days')

    def save(self, *args, **kwargs):
        if self.inv_item:
            self.req_name = self.inv_item.item_name
            self.inv_cat = self.inv_item.inv_cat
            self.tat = self.inv_item.standard_lead_time
            self.tat_choice = self.inv_item.tat_choice
        super().save(*args, **kwargs)

    def __str__(self):
            return f'{self.req_name}'
    
    def match_inventory_item(self, user):
        # Get all inventory items
        inv_items = Inv_Item.objects.filter(user=user)
        inv_names = [item.item_name for item in inv_items]

        if not inv_items.exists():
            return None, 0
        # Create TF-IDF vectors for the requirement name and inventory item names
        vectorizer = TfidfVectorizer().fit_transform([self.req_name] + inv_names)
        vectors = vectorizer.toarray()

        # Calculate cosine similarity
        cosine_sim = cosine_similarity(vectors[0:1], vectors[1:])
        similarity_scores = cosine_sim.flatten()

        # Get the index of the most similar inventory item
        most_similar_idx = int(similarity_scores.argmax())
        most_similar_item = inv_items[most_similar_idx]

        return most_similar_item, similarity_scores[most_similar_idx]



class Inv_item_batches(models.Model):
    inv_item = models.ForeignKey(Inv_Item, related_name='batches', on_delete=models.CASCADE)
    batch_number = models.CharField(max_length=50, unique=False, blank=False,null=False)
    quantity = models.DecimalField(max_digits=10, decimal_places=2)
    new_price = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=False)
    entry_date = models.DateField(auto_now_add=True)
    expiry_date = models.DateField(null=True, blank=True)
    prod_plan = models.ForeignKey('spout.Production_Plan', on_delete=models.CASCADE, 
                                 null=True, blank=True)

    def __str__(self):
        return f"Added {self.quantity} of {self.inv_item.item_name}' on {self.entry_date}"
    
    def save(self, *args, **kwargs):
        if not self.batch_number:
            self.batch_number = self.generate_batch_code()
        super().save(*args, **kwargs)

    def generate_batch_code(self):      
        last_batch = Inv_item_batches.objects.filter(inv_item=self.inv_item).order_by('batch_number').last()
        if last_batch and "-" in last_batch.batch_number:
            last_number = int(last_batch.batch_number.split('-')[-1])
            next_number = last_number + 1
        else:
            next_number = 1
        number_part = f"{next_number:05}"
        return f"{self.inv_item.item_code}-{number_part}"



class Stock_Refill(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, null=True, blank=True)
    add_to_store = models.ForeignKey(Inv_Stores, on_delete=models.CASCADE, related_name="refill_add_to_store", null=True, blank=True)
    inv_item = models.ForeignKey(Inv_Item, on_delete=models.CASCADE)
    quantity = models.DecimalField(max_digits=10, decimal_places=2)
    date = models.DateTimeField(default=timezone.now)
    price = models.DecimalField(max_digits=10, decimal_places=2)
    
    def __str__(self):
        return f"Added {self.quantity} of {self.inv_item.item_name}' on {self.date}"
    
    def save(self, *args, **kwargs):
        self.inv_item.current_stock += self.quantity
        self.inv_item.save()
        super().save(*args, **kwargs)



class Stock_Usage(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, null=True, blank=True)
    from_store = models.ForeignKey(Inv_Stores, on_delete=models.CASCADE, related_name="usage_from_store", null=True, blank=True)
    move_to_store = models.ForeignKey(Inv_Stores, on_delete=models.CASCADE, related_name="usage_move_to_store", null=True, blank=True)
    inv_item = models.ForeignKey(Inv_Item, on_delete=models.CASCADE)
    delivery_order = models.ForeignKey(
        'Delivery_Order',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='stock_usages'
    )
    quantity = models.DecimalField(max_digits=10, decimal_places=2)
    date = models.DateTimeField(default=timezone.now)
    price = models.DecimalField(max_digits=10, decimal_places=2)
    prod_plan = models.ForeignKey('spout.Production_Plan', on_delete=models.CASCADE, 
                                 null=True, blank=True)

    def __str__(self):
        return f"Consumed {self.quantity} of {self.inv_item.item_name} on {self.date}"
    
    def save(self, *args, **kwargs):
        strategy = kwargs.pop("strategy", "FIFO")  # Default strategy is FIFO
        remaining_quantity = self.quantity
        total_cost = Decimal(0)
        total_quantity_used = Decimal(0)
 
        # Calculate total available stock
        total_available = self.inv_item.current_stock + sum(
            batch.quantity for batch in Inv_item_batches.objects.filter(inv_item=self.inv_item, quantity__gt=0)
        )
        if remaining_quantity > total_available:
            raise ValidationError(
                f"Not enough stock available to fulfill the transaction. {remaining_quantity - total_available} units still required."
            )
        
        if not self.pk:  # Check if the instance is new
            super().save(*args, **kwargs)

        # Consume from opening stock first
        if self.inv_item.current_stock > 0:
            if remaining_quantity <= self.inv_item.current_stock:
                total_cost += remaining_quantity * self.inv_item.buying_price
                total_quantity_used += remaining_quantity
                try:
                    BatchWithdrawalRecord.objects.create(
                        stock_usage=self,
                        batch=None,  # Replace batch_or_none with actual value
                        quantity=total_quantity_used,
                        cost=total_cost,
                    )
                    print(f"BatchWithdrawalRecord created successfully for")
                except Exception as e:
                    print(f"Error creating BatchWithdrawalRecord: {e}")
                self.inv_item.current_stock -= remaining_quantity
                remaining_quantity = 0
            else:
                total_cost += self.inv_item.current_stock * self.inv_item.buying_price
                total_quantity_used += self.inv_item.current_stock
                BatchWithdrawalRecord.objects.create(
                    stock_usage=self,
                    batch=None,
                    quantity=self.inv_item.current_stock,
                    cost=self.inv_item.current_stock * self.inv_item.buying_price
                )
                remaining_quantity -= self.inv_item.current_stock
                self.inv_item.current_stock = 0

        # Consume from batches
        if remaining_quantity > 0:
            batches = Inv_item_batches.objects.filter(inv_item=self.inv_item, quantity__gt=0)

            if strategy == "FIFO":
                batches = batches.order_by('entry_date')  # Oldest first
            elif strategy == "LIFO":
                batches = batches.order_by('-entry_date')  # Newest first
            elif strategy == "FEFO":
                batches = batches.order_by('expiry_date')  # Nearest expiry first

            for batch in batches:
                if remaining_quantity <= 0:
                    break

                if batch.quantity <= remaining_quantity:
                    # Consume the entire batch
                    total_cost += batch.quantity * batch.new_price
                    total_quantity_used += batch.quantity
                    BatchWithdrawalRecord.objects.create(
                        stock_usage=self,
                        batch=batch,
                        quantity=batch.quantity,
                        cost=batch.quantity * batch.new_price
                    )
                    remaining_quantity -= batch.quantity
                    batch.quantity = 0
                else:
                    # Consume partially from this batch
                    total_cost += remaining_quantity * batch.new_price
                    total_quantity_used += remaining_quantity
                    BatchWithdrawalRecord.objects.create(
                        stock_usage=self,
                        batch=batch,
                        quantity=remaining_quantity,
                        cost=remaining_quantity * batch.new_price
                    )
                    batch.quantity -= remaining_quantity
                    remaining_quantity = 0
                
                batch.save()

        # Calculate weighted average price for the transaction
        if total_quantity_used > 0:
            self.price = total_cost / total_quantity_used
        else:
            self.price = 0

        self.inv_item.save()
        super().save(*args, **kwargs)  # Save the usage record



class BatchWithdrawalRecord(models.Model):
    stock_usage = models.ForeignKey(Stock_Usage, on_delete=models.CASCADE, related_name="withdrawal_records")
    batch = models.ForeignKey(Inv_item_batches, on_delete=models.SET_NULL, null=True, blank=True)  # Batch can be nullable
    quantity = models.DecimalField(max_digits=10, decimal_places=2)
    cost = models.DecimalField(max_digits=10, decimal_places=2)
    code_name = models.CharField(max_length=100, blank=True, null=True, default='Test')  # New field for code name

    def __str__(self):
        return f"Used {self.quantity} from {self.batch or 'Opening Stock'}"

    def save(self, *args, **kwargs):
        if not self.code_name:
            self.code_name = self.generate_code_name()
        super().save(*args, **kwargs)

    def generate_code_name(self):
        # Format: "USAGE-{DATE}-{BATCH_NUMBER or 'OPEN'}"
        date_part = timezone.now().strftime('%Y%m%d')  # Current date in YYYYMMDD format
        if self.batch:
            batch_part = self.batch.batch_number
        else:
            batch_part = 'OPEN'
        return f"USAGE-{date_part}-{batch_part}"
    


class Vendors(models.Model):
    vend_id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    vend_code = models.CharField(max_length=254, unique=True, blank=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, null=False, blank=False)
    inv_cat = models.ForeignKey(Inventory_Category,on_delete=models.CASCADE, null=True, blank=True)
    vend_comname = models.CharField(max_length=254, blank = False, null = False)
    first_name = models.CharField(max_length=254, blank = False, null = False)
    last_name = models.CharField(max_length=300, blank = False, null = False)
    vend_phn = models.BigIntegerField(null=False, blank=False)
    vend_email = models.EmailField(max_length=254, blank = True, null = True)
    address = models.TextField(max_length=5000, blank = True, null = True)
    city = models.CharField(max_length=254, blank = True, null = True)
    state = models.CharField(max_length=254, blank = True, null = True)
    country = models.CharField(max_length=254, blank = True, null = True)
    gstin = models.CharField(max_length=254, blank = True, null = True)
    lisc_no = models.CharField(max_length=254, blank = True, null = True)
    pin = models.BigIntegerField(null=False, blank=False)
    created = models.DateTimeField(auto_now_add=True)
    rating_choice = (
        ('High', 'High'),
        ('Medium', 'Medium'),
        ('Low', 'Low'),
    )
    rating_score = models.CharField(choices=rating_choice, max_length=25, null=True, blank=True)
    test = models.CharField(max_length=50, blank=False, null=False)

    def __str__(self):
        return f'{self.vend_comname}'
    
    def save(self, *args, **kwargs):
        if not self.vend_code:
            self.vend_code = self.generate_vendor_code()
        super().save(*args, **kwargs)

    def generate_vendor_code(self):      
        prefix = "VEN-"
        length = 5
        while True:
            number_part = ''.join(random.choices(string.digits, k=length))
            code = f"{prefix}{self.user.id}-{number_part}"
            if not Vendors.objects.filter(vend_code=code).exists():
                return code



class VendorAIProfile(models.Model):
    
    vendor = models.OneToOneField(Vendors, on_delete=models.CASCADE, related_name='ai_profile')
    
    # Communication Preferences
    COMMUNICATION_CHOICES = [
        ('phone', 'Phone Call'),
        ('email', 'Email'),
        ('whatsapp', 'WhatsApp'),
        ('all', 'All Methods'),
    ]
    preferred_communication = models.CharField(max_length=20, choices=COMMUNICATION_CHOICES, default='phone')
    secondary_communication = models.CharField(max_length=20, choices=COMMUNICATION_CHOICES, blank=True)
    
    # Contact Details for AI
    whatsapp_number = models.CharField(max_length=20, blank=True)
    ai_contact_person = models.CharField(max_length=255, blank=True, help_text="Specific person for AI communication")
    
    # AI Behavior Learning
    typical_response_time_hours = models.IntegerField(default=24)
    preferred_contact_time_start = models.TimeField(default="09:00")
    preferred_contact_time_end = models.TimeField(default="17:00")
    communication_language = models.CharField(max_length=50, default='English')
    
    # Business Patterns
    minimum_order_value = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    payment_terms_days = models.IntegerField(default=30)
    typical_lead_time_days = models.IntegerField(default=7)
    
    # AI Learning Data
    successful_interactions = models.IntegerField(default=0)
    failed_interactions = models.IntegerField(default=0)
    average_quote_response_time = models.FloatField(default=24.0, help_text="Hours")
    
    # Status
    ai_enabled = models.BooleanField(default=True)
    last_ai_contact = models.DateTimeField(null=True, blank=True)
    
    created = models.DateTimeField(auto_now_add=True)
    updated = models.DateTimeField(auto_now=True)
    
    def __str__(self):
        return f"AI Profile - {self.vendor.vend_comname}"
    
    class Meta:
        verbose_name = "Vendor AI Profile"
        verbose_name_plural = "Vendor AI Profiles"


class VendorItemMapping(models.Model):
    vendor = models.ForeignKey(Vendors, on_delete=models.CASCADE)
    inventory_item = models.ForeignKey(Inv_Item, on_delete=models.CASCADE)
    
    # Vendor-specific item details
    vendor_item_code = models.CharField(max_length=100, blank=True)
    vendor_item_name = models.CharField(max_length=255, blank=True)
    minimum_order_quantity = models.DecimalField(max_digits=10, decimal_places=2, default=1)
    standard_unit_price = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    lead_time_days = models.IntegerField(default=7)
    
    # Performance tracking
    reliability_score = models.FloatField(default=5.0, help_text="Out of 10")
    last_supplied_date = models.DateField(null=True, blank=True)
    times_supplied = models.IntegerField(default=0)
    
    is_preferred_vendor = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)
    
    created = models.DateTimeField(auto_now_add=True)
    updated = models.DateTimeField(auto_now=True)
    
    class Meta:
        unique_together = ['vendor', 'inventory_item']
        verbose_name = "Vendor Item Mapping"
        verbose_name_plural = "Vendor Item Mappings"





class Billing_Details(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, null=False, blank=False)
    title = models.CharField(max_length=254, blank=False, null=False)
    address = models.TextField(max_length=5000, blank = True, null = True)
    city = models.CharField(max_length=254, blank = True, null = True)
    state = models.CharField(max_length=254, blank = True, null = True)
    country = models.CharField(max_length=254, blank = True, null = True)
    gstin = models.CharField(max_length=254, blank = True, null = True)
    lisc_no = models.CharField(max_length=254, blank = True, null = True)
    pin = models.BigIntegerField(null=False, blank=False)
    created = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f'{self.title}'

class Shipping_Details(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, null=False, blank=False)
    title = models.CharField(max_length=254, blank=False, null=False)
    address = models.TextField(max_length=5000, blank = True, null = True)
    city = models.CharField(max_length=254, blank = True, null = True)
    state = models.CharField(max_length=254, blank = True, null = True)
    country = models.CharField(max_length=254, blank = True, null = True)
    gstin = models.CharField(max_length=254, blank = True, null = True)
    lisc_no = models.CharField(max_length=254, blank = True, null = True)
    pin = models.BigIntegerField(null=False, blank=False)
    created = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f'{self.title}'

class PO(models.Model):
    po_id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    po_code = models.CharField(max_length=254, unique=True, blank=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, null=False, blank=False)
    sender = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, related_name='po_sender', null=True, blank=True)
    receiver = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='po_receiver', null='Non-User', blank=True)
    vendor = models.ForeignKey(Vendors, on_delete=models.CASCADE, null=False, blank=False)
    total_amount = models.DecimalField(max_digits=15, decimal_places=2, default=0)
    tax_amount = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    final_amount = models.DecimalField(max_digits=15, decimal_places=2, default=0)
    date = models.DateTimeField(default=timezone.now)
    lead_time = models.BigIntegerField(null=False, blank=False, default='0')
    delivery_date = models.DateTimeField(null=True, blank=True)
    prioritychoice = (
        ('High', 'High'),
        ('Medium', 'Medium'),
        ('Low', 'Low'),
    )
    priority = models.CharField(choices=prioritychoice, max_length=25, null=True, blank=True)
    payment_cycle = models.BigIntegerField(null=False, blank=False, default='0')
    title = models.TextField(max_length=5000, blank = True, null = True)
    instructions = models.TextField(max_length=5000, blank = True, null = True)
    attachments = models.FileField(blank=False, null=False)
    fulfillchoice = (
        ('Yes', 'Yes'),
        ('Partial', 'Partial'),
        ('No', 'No'),
        ('Cancelled', 'Cancelled'),
    )
    fulfillment = models.CharField(choices=fulfillchoice, max_length=25, null=True, blank=True)
    test = models.CharField(max_length=50, blank=False, null=False)
    billing_address = models.ForeignKey(Billing_Details, on_delete=models.SET_DEFAULT, null=False, blank=False, default='1')
    shipping_address = models.ForeignKey(Shipping_Details, on_delete=models.SET_DEFAULT, null=False, blank=False, default='1')

    def __str__(self):
        return f'{self.po_code}'
    
    def save(self, *args, **kwargs):
        if not self.po_code:
            self.po_code = self.generate_po_code()
        
        super().save(*args, **kwargs)
    
    def generate_po_code(self):      
        prefix = "PO-"
        length = 5
        while True:
            number_part = ''.join(random.choices(string.digits, k=length))
            code = f"{prefix}{self.user.id}-{number_part}"
            if not PO.objects.filter(po_code=code).exists():
                return code


    
class PO_Invitem(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, null=False, blank=False)
    po = models.ForeignKey(PO, on_delete=models.CASCADE, related_name='items', null = False, blank=False)
    inv_item = models.ForeignKey(Inv_Item, on_delete=models.CASCADE, related_name='po_item', null = False, blank = False)
    quantity = models.DecimalField(max_digits=10, decimal_places=2)
    price = models.DecimalField(max_digits=10, decimal_places=2)
    received_quantity = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True, default=0)
    item_value = models.DecimalField(max_digits=10, decimal_places=2)
    tax_rate = models.FloatField(null = False, blank = False)
    tax_value = models.DecimalField(max_digits=10, decimal_places=2)
    subtotal = models.DecimalField(max_digits=10, decimal_places=2)
    test = models.CharField(max_length=50, blank=False, null=False)
    fulfillchoice = (
        ('Yes', 'Yes'),
        ('Partial', 'Partial'),
        ('No', 'No'),
        ('Cancelled', 'Cancelled'),
    )
    fulfillment = models.CharField(choices=fulfillchoice, max_length=25, null=True, blank=True, default='No')

    def __str__(self):
        return f'{self.inv_item.item_name}'
    
    def save(self, *args, **kwargs):
        quantity = self.quantity if self.quantity is not None else Decimal(0)
        price = self.price if self.price is not None else Decimal(0)
        tax_rate = self.tax_rate if self.tax_rate is not None else 0.0
        tax_rate_decimal = Decimal(tax_rate)
        self.item_value = quantity * price
        self.tax_value = (tax_rate_decimal * self.item_value) / Decimal(100)
        self.subtotal = self.item_value + self.tax_value
        if self.received_quantity >= self.quantity:
            self.fulfillment = 'Yes'
        elif self.received_quantity and self.received_quantity < self.quantity:
            self.fulfillment = 'Partial'
        elif self.received_quantity == 0:
            self.fulfillment = 'No'
        else:
            self.fulfillment = 'Cancelled'
        super(PO_Invitem, self).save(*args, **kwargs)



class Master_requirements(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, null=False, blank=False)
    prod_master = models.ForeignKey(Product_Master,on_delete=models.SET_NULL, null='Nill', blank=True)
    parent_item = models.ForeignKey(Inv_Item, on_delete=models.SET_NULL, null=True, blank=True, related_name='parent_requirements')
    component_item = models.ForeignKey(Inv_Item, on_delete=models.SET_NULL, null=True, blank=True, related_name='component_requirements')
    req_name = models.CharField(max_length=254, blank=False, null = False)
    req_number = models.BigIntegerField(null=False, blank=False, default='1')
    inv_cat = models.ForeignKey(Inventory_Category,on_delete=models.CASCADE, null='Nill', blank=True)
    inv_item = models.ForeignKey(Inv_Item,on_delete=models.CASCADE, null=True, blank=True)
    req_quantity = models.DecimalField(max_digits=10, decimal_places=2, null=False, default=0, blank=False)
    unitchoice = (
        ('Kg', 'Kg'),
        ('Grams', 'Grams'),
        ('No', 'No'),
        ('Mtr', 'Mtr'),
        ('Ltr', 'Ltr'),
        ('Tonne', 'Tonne'),
        ('Metric Tonne', 'Metric Tonne'),
        ('Quintal', 'Quintal'),
        ('Nill', 'Nill'),
    )
    unit = models.CharField(choices=unitchoice, max_length=25, null=True, default='Nill', blank=True)
    created = models.DateTimeField(auto_now_add=True)
    updated = models.DateTimeField(auto_now=True)
    tat = models.BigIntegerField(null=False, blank=False)
    tat_unitchoice = (
        ('Month', 'Months'),
        ('Weeks','Weeks'),
        ('Days','Days'),
        ('Minutes','Minutes'), 
    )
    tat_choice = models.CharField(choices=tat_unitchoice,max_length=20, null=True, blank=True, default='Days')
    rule_capacity = models.DecimalField(max_digits=10, decimal_places=2, null=False, blank=False,default=1)
    rule_unitchoice = (
        ('Kg', 'Kg'),
        ('Grams', 'Grams'),
        ('No', 'No'),
        ('Mtr', 'Mtr'),
        ('Ltr', 'Ltr'),
        ('Tonne', 'Tonne'),
        ('Metric Tonne', 'Metric Tonne'),
        ('Quintal', 'Quintal'),
        ('NA', 'NA'),
    )
    rule_unit = models.CharField(choices=rule_unitchoice, max_length=25, null=True, blank=True, default='NA')
    standard_output = models.DecimalField(max_digits=10, decimal_places=2, null=False, blank=False,default=1)

    from spout.models import Production_WF
    production_stage = models.ForeignKey(
        Production_WF,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='stage_requirements',
        help_text="If set, this material is specific to this stage. If blank, applies to overall product."
    )
    CONSUMPTION_TYPES = (
        ('FIXED', 'Fixed - Same quantity regardless of output'),
        ('VARIABLE', 'Variable - Scales with output quantity'),
    )
    consumption_type = models.CharField(
        max_length=20,
        choices=CONSUMPTION_TYPES,
        default='VARIABLE',
        help_text="Fixed: Setup materials. Variable: Raw materials that scale with production"
    )
    
    semi_finished_prod_master = models.ForeignKey(
        Product_Master,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='used_as_material_in',
        help_text="If this material is a semi-finished good, link to its Product Master for production planning"
    )
    # Wastage calculation
    wastage_percentage = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=0,
        help_text="Expected material wastage percentage (0-100)"
    )
    
    # Material criticality
    is_critical = models.BooleanField(
        default=True,
        help_text="If True, production cannot start without this material"
    )
    
    is_active = models.BooleanField(
        default=True,
        help_text="Set to False to temporarily disable this requirement"
    )

    def __str__(self):
        return f'{self.req_name}'
    
    def save(self, *args, **kwargs):
        if self.inv_item:
            self.req_name = self.inv_item.item_name
            self.inv_cat = self.inv_item.inv_cat
            self.tat = self.inv_item.standard_lead_time
            self.tat_choice = self.inv_item.tat_choice
        super().save(*args, **kwargs)
    
    def calculate_required_quantity(self, output_quantity):
        """
        Calculate material needed for given output quantity
        Uses your existing rule-based logic + adds wastage
        
        Args:
            output_quantity (Decimal): Planned production output
            
        Returns:
            Decimal: Required material quantity (including wastage)
        """
        try:
            from decimal import Decimal
            
            output_quantity = Decimal(str(output_quantity))
            
            # Use your existing rule-based calculation
            if self.standard_output > 0:
                base_qty = output_quantity * (self.req_quantity / self.standard_output)
            else:
                base_qty = output_quantity * self.req_quantity
            
            # Handle consumption type
            if self.consumption_type == 'FIXED':
                # Fixed consumption - use req_quantity as is
                base_qty = self.req_quantity
            
            # Add wastage
            wastage_factor = Decimal('1') + (self.wastage_percentage / Decimal('100'))
            total_qty = base_qty * wastage_factor
            
            return total_qty
            
        except Exception as e:
            print(f"Error calculating required quantity: {e}")
            return Decimal('0')
    
    def calculate_for_capacity_method(self, production_capacity):
        """
        Calculate using your existing 'Capacity' method
        This is what your create_bill_of_materials function uses
        
        Args:
            production_capacity (Decimal): Production capacity
            
        Returns:
            Decimal: Required material quantity
        """
        try:
            from decimal import Decimal
            
            production_capacity = Decimal(str(production_capacity))
            
            # Your existing formula from create_bill_of_materials
            adjusted_quantity = production_capacity / self.rule_capacity * self.req_quantity
            
            # Add wastage
            wastage_factor = Decimal('1') + (self.wastage_percentage / Decimal('100'))
            total_qty = adjusted_quantity * wastage_factor
            
            return total_qty
            
        except Exception as e:
            print(f"Error calculating capacity-based quantity: {e}")
            return Decimal('0')
    
    def check_availability(self, required_quantity=None):
        """
        Check if material is available in inventory
        
        Args:
            required_quantity (Decimal, optional): Quantity to check
            
        Returns:
            dict: Availability information
        """
        try:
            from decimal import Decimal
            
            if not self.inv_item:
                return {
                    'available': False,
                    'error': 'No inventory item linked'
                }
            
            if required_quantity is None:
                required_quantity = self.req_quantity
            else:
                required_quantity = Decimal(str(required_quantity))
            
            current_stock = Decimal(str(self.inv_item.current_stock or 0))
            shortage = max(Decimal('0'), required_quantity - current_stock)
            
            return {
                'available': current_stock >= required_quantity,
                'current_stock': current_stock,
                'required': required_quantity,
                'shortage': shortage,
                'material_name': self.inv_item.item_name if self.inv_item else self.req_name
            }
            
        except Exception as e:
            print(f"Error checking availability: {e}")
            return {
                'available': False,
                'current_stock': Decimal('0'),
                'required': required_quantity or Decimal('0'),
                'shortage': required_quantity or Decimal('0'),
                'material_name': self.req_name
            }
    
    def is_stage_specific(self):
        """Check if this requirement is for a specific stage"""
        return self.production_stage is not None
    
    def is_product_level(self):
        """Check if this requirement is at product level (not stage-specific)"""
        return self.production_stage is None
    
    def is_semi_finished_good(self):
        """Check if this material is a semi-finished good"""
        return self.inv_item and self.inv_item.item_type == 'Semi-Finished Goods'
    
    def can_be_produced(self):
        """Check if this material can be produced (has production master linked)"""
        return self.semi_finished_prod_master is not None

class Req_Code_Manager(models.Model):
    master_requirement = models.OneToOneField(Master_requirements, on_delete=models.CASCADE, related_name='code_name', null=False, blank=False)
    code_name = models.CharField(max_length=100, unique=False, blank=True, null=True)
    created = models.DateTimeField(auto_now_add=True)
    updated = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f'{self.code_name}'

    def save(self, *args, **kwargs):
        if not self.code_name:
            self.code_name = self.generate_code_name()
        super().save(*args, **kwargs)

    def generate_code_name(self):
        char_map = {chr(i + 65): str(i + 1) for i in range(26)}  # A=1, B=2, ..., Z=26
        char_map.update({str(i): str(i) for i in range(10)})     # Map digits to themselves
        base_code = ''.join(
            char_map.get(e.upper(), '0') for e in self.master_requirement.req_name if e.isalnum()
        )
        
        base_code = base_code[:5]

        unique_suffix = str(self.master_requirement.id).zfill(4)
        return f'{self.master_requirement.user.id}-{base_code}-{unique_suffix}'



class Master_order_requirements(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, null=False, blank=False)
    order = models.ForeignKey(Orders, on_delete=models.CASCADE, null='Nill', blank=True)
    prod_master = models.ForeignKey(Product_Master,on_delete=models.CASCADE, null='Nill', blank=True)
    inv_item = models.ForeignKey(Inv_Item, on_delete=models.SET_NULL, null=True, blank=True)
    ord_req_name = models.CharField(max_length=254, blank=False, null = False)
    ord_req_code = models.CharField(max_length=100, unique=False, blank=True, null=True)
    ord_req_number = models.BigIntegerField(null=False, blank=False, default='1')
    inv_cat = models.ForeignKey(Inventory_Category,on_delete=models.CASCADE, null='Nill', blank=True)
    ord_req_quantity = models.DecimalField(max_digits=10, decimal_places=2, null=False, default=0, blank=False)
    unitchoice = (
        ('Kg', 'Kg'),
        ('Grams', 'Grams'),
        ('No', 'No'),
        ('Mtr', 'Mtr'),
        ('Ltr', 'Ltr'),
        ('Tonne', 'Tonne'),
        ('Metric Tonne', 'Metric Tonne'),
        ('Quintal', 'Quintal'),
        ('NA', 'NA'),
    )
    unit = models.CharField(choices=unitchoice, max_length=25, null=True, default='Nill', blank=True)
    actionchoice = (
        ('Pending', 'Pending'),
        ('To Be Ordered','To Be Ordered'),
        ('Ordered','Ordered'),
        ('In-Stock','In-Stock'),
        ('Delayed','Delayed'),
    )
    action = models.CharField(choices=actionchoice, max_length=50, null=True, blank=True, default='Pending')
    created = models.DateTimeField(auto_now_add=True)
    updated = models.DateTimeField(auto_now=True)
    tat = models.BigIntegerField(null=False, blank=False)
    tat_unitchoice = (
        ('Month', 'Months'),
        ('Weeks','Weeks'),
        ('Days','Days'),
        ('Minutes','Minutes'), 
    )
    tat_choice = models.CharField(choices=tat_unitchoice,max_length=20, null=True, blank=True, default='Days')

    def __str__(self):
        return f'{self.ord_req_name}'
    
    def match_inventory_master_item(self, user):
        inv_items = Inv_Item.objects.filter(user=user)
        inv_names = [item.item_name for item in inv_items]
        if not inv_items.exists():
            return None, 0 
        vectorizer = TfidfVectorizer().fit_transform([self.ord_req_name] + inv_names)
        vectors = vectorizer.toarray()
        cosine_sim = cosine_similarity(vectors[0:1], vectors[1:])
        similarity_scores = cosine_sim.flatten()
        most_similar_idx = int(similarity_scores.argmax())
        most_similar_item = inv_items[most_similar_idx]
        return most_similar_item, similarity_scores[most_similar_idx]



class RFQSession(models.Model):
    """Track AI-driven RFQ sessions"""
    session_id = models.UUIDField(default=uuid.uuid4, unique=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, null=False, blank=False)

    # Source of RFQ
    triggered_from_indent = models.BooleanField(default=True)
    source_requirements = models.ManyToManyField(Requirements, blank=True)
    source_master_requirements = models.ManyToManyField(Master_order_requirements, blank=True)
    
    # Session Details
    items_to_procure = models.JSONField(help_text="List of items and quantities needed")
    target_vendors = models.ManyToManyField(Vendors, blank=True, related_name='rfq_sessions')
    
    # Status Tracking
    STATUS_CHOICES = [
        ('initiated', 'Initiated'),
        ('calling_vendors', 'Calling Vendors'),
        ('collecting_quotes', 'Collecting Quotes'),
        ('evaluating_quotes', 'Evaluating Quotes'),
        ('awaiting_approval', 'Awaiting Approval'),
        ('approved', 'Approved'),
        ('po_created', 'PO Created'),
        ('rejected', 'Rejected'),
        ('failed', 'Failed'),
    ]
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='initiated')
    
    # Results
    total_vendors_contacted = models.IntegerField(default=0)
    successful_responses = models.IntegerField(default=0)
    best_quote_value = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    recommended_vendor = models.ForeignKey(Vendors, on_delete=models.SET_NULL, null=True, blank=True, related_name='recommended_sessions')
    
    # Approval Workflow
    requires_approval = models.BooleanField(default=True)
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='approved_rfq_sessions')
    approval_date = models.DateTimeField(null=True, blank=True)
    approval_notes = models.TextField(blank=True)
    rejection_reason = models.TextField(blank=True)
    
    # Generated PO
    generated_po = models.ForeignKey('PO', on_delete=models.SET_NULL, null=True, blank=True)
    
    # Timing
    initiated_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    
    def __str__(self):
        return f"RFQ Session {self.session_id} - {self.status}"
    
    @property
    def duration_hours(self):
        if self.completed_at:
            return (self.completed_at - self.initiated_at).total_seconds() / 3600
        return (timezone.now() - self.initiated_at).total_seconds() / 3600
    
    class Meta:
        verbose_name = "RFQ Session"
        verbose_name_plural = "RFQ Sessions"


class AICallLog(models.Model):
    """Log all AI communication attempts"""
    rfq_session = models.ForeignKey(RFQSession, on_delete=models.CASCADE, related_name='call_logs')
    vendor = models.ForeignKey(Vendors, on_delete=models.CASCADE)
    inventory_item = models.ForeignKey(Inv_Item, on_delete=models.CASCADE)
    
    # Communication Details
    COMMUNICATION_TYPE_CHOICES = [
        ('phone', 'Phone Call'),
        ('email', 'Email'),
        ('whatsapp', 'WhatsApp'),
    ]
    communication_type = models.CharField(max_length=20, choices=COMMUNICATION_TYPE_CHOICES)
    
    # External call provider ID (for phone calls)
    external_call_id = models.CharField(max_length=100, blank=True)
    call_duration_seconds = models.IntegerField(null=True, blank=True)
    
    # Content
    ai_message_sent = models.TextField(help_text="Message sent by AI")
    vendor_response = models.TextField(blank=True, help_text="Response received from vendor")
    call_transcript = models.TextField(blank=True)
    
    # Status
    STATUS_CHOICES = [
        ('pending', 'Pending'),
        ('sent', 'Sent'),
        ('delivered', 'Delivered'),
        ('responded', 'Responded'),
        ('failed', 'Failed'),
        ('no_response', 'No Response'),
    ]
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='pending')
    
    # Results
    quote_received = models.BooleanField(default=False)
    follow_up_required = models.BooleanField(default=False)
    next_follow_up_date = models.DateTimeField(null=True, blank=True)
    
    # Metadata
    sent_at = models.DateTimeField(auto_now_add=True)
    responded_at = models.DateTimeField(null=True, blank=True)
    error_message = models.TextField(blank=True)
    
    def __str__(self):
        return f"{self.communication_type} to {self.vendor.vend_comname} - {self.status}"
    
    class Meta:
        verbose_name = "AI Call Log"
        verbose_name_plural = "AI Call Logs"

    
class VendorQuote(models.Model):
    """Store quotes received from vendors"""
    rfq_session = models.ForeignKey(RFQSession, on_delete=models.CASCADE, related_name='quotes')
    vendor = models.ForeignKey(Vendors, on_delete=models.CASCADE)
    call_log = models.ForeignKey(AICallLog, on_delete=models.CASCADE, related_name='quotes')
    
    # Quote Details
    inventory_item = models.ForeignKey(Inv_Item, on_delete=models.CASCADE)
    quoted_quantity = models.DecimalField(max_digits=10, decimal_places=2)
    unit_price = models.DecimalField(max_digits=10, decimal_places=2)
    total_price = models.DecimalField(max_digits=12, decimal_places=2)
    
    # Terms
    lead_time_days = models.IntegerField()
    payment_terms = models.CharField(max_length=100, default="30 days")
    minimum_order_quantity = models.DecimalField(max_digits=10, decimal_places=2, default=1)
    
    # Validity
    quote_valid_until = models.DateField()
    currency = models.CharField(max_length=10, default='INR')
    
    # Additional Terms
    delivery_terms = models.TextField(blank=True)
    special_conditions = models.TextField(blank=True)
    
    # AI Processing
    confidence_score = models.FloatField(default=0.0, help_text="AI confidence in quote accuracy (0-1)")
    extracted_by_ai = models.BooleanField(default=True)
    requires_human_verification = models.BooleanField(default=False)
    
    # Evaluation
    is_best_price = models.BooleanField(default=False)
    is_best_lead_time = models.BooleanField(default=False)
    is_selected = models.BooleanField(default=False)
    evaluation_score = models.FloatField(default=0.0, help_text="Overall evaluation score")
    
    # Status
    STATUS_CHOICES = [
        ('received', 'Received'),
        ('verified', 'Verified'),
        ('selected', 'Selected'),
        ('rejected', 'Rejected'),
        ('expired', 'Expired'),
    ]
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='received')
    
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    def __str__(self):
        return f"Quote from {self.vendor.vend_comname} - ₹{self.unit_price}/{self.inventory_item.unit}"
    
    @property
    def price_per_unit(self):
        return self.unit_price
    
    @property
    def is_expired(self):
        return timezone.now().date() > self.quote_valid_until
    
    class Meta:
        verbose_name = "Vendor Quote"
        verbose_name_plural = "Vendor Quotes"
        unique_together = ['rfq_session', 'vendor', 'inventory_item']


class RFQApproval(models.Model):
    """Human approval workflow for AI-generated procurement decisions"""
    rfq_session = models.OneToOneField(RFQSession, on_delete=models.CASCADE, related_name='approval')
    
    # Recommendation
    recommended_quotes = models.ManyToManyField(VendorQuote)
    total_recommended_value = models.DecimalField(max_digits=12, decimal_places=2)
    ai_reasoning = models.TextField(help_text="AI explanation for recommendation")
    
    # Human Review
    assigned_to = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='assigned_approvals')
    review_priority = models.CharField(max_length=20, choices=[
        ('low', 'Low'),
        ('medium', 'Medium'),
        ('high', 'High'),
        ('urgent', 'Urgent'),
    ], default='medium')
    
    # Decision
    DECISION_CHOICES = [
        ('pending', 'Pending Review'),
        ('approved', 'Approved'),
        ('rejected', 'Rejected'),
        ('modified', 'Modified'),
    ]
    decision = models.CharField(max_length=20, choices=DECISION_CHOICES, default='pending')
    decision_notes = models.TextField(blank=True)
    modified_quotes = models.ManyToManyField(VendorQuote, blank=True, related_name='modified_approvals')
    
    # Timing
    created_at = models.DateTimeField(auto_now_add=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='made_approvals')
    
    # Workflow
    po_auto_create = models.BooleanField(default=True, help_text="Auto-create PO after approval")
    po_created = models.BooleanField(default=False)
    
    def __str__(self):
        return f"Approval for RFQ {self.rfq_session.session_id} - {self.decision}"
    
    @property
    def review_time_hours(self):
        if self.reviewed_at:
            return (self.reviewed_at - self.created_at).total_seconds() / 3600
        return (timezone.now() - self.created_at).total_seconds() / 3600
    
    class Meta:
        verbose_name = "RFQ Approval"
        verbose_name_plural = "RFQ Approvals"

from spout.models import Production_Plan

class Stock_Commitment(models.Model):
    """
    Tracks which orders have committed (reserved) specific inventory.
    Prevents double-allocation of stock.
    """
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    inv_item = models.ForeignKey(Inv_Item, on_delete=models.CASCADE, related_name='commitments')
    order = models.ForeignKey(Orders, on_delete=models.CASCADE, null=True, blank=True, related_name='stock_commitments')
    
    production_plan = models.ForeignKey(
        Production_Plan,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='stock_commitments',
        help_text="Production plan that committed this stock"
    )

    production_indent = models.ForeignKey(
        'Production_Indent',
        on_delete=models.CASCADE,
        related_name='stock_commitments',
        help_text="Production indent that tracks this commitment"
    )
    
    # Committed quantity
    committed_quantity = models.DecimalField(
        max_digits=15,
        decimal_places=3,
        help_text="Quantity of stock committed/reserved for this order"
    )
    
    # Status
    status_choices = (
        ('Active', 'Active'),  # Stock is currently committed
        ('Released', 'Released'),  # Stock commitment released (production completed/cancelled)
        ('Consumed', 'Consumed'),  # Stock was actually consumed in production
    )
    status = models.CharField(choices=status_choices, max_length=20, default='Active')
    
    # Timestamps
    committed_at = models.DateTimeField(auto_now_add=True)
    released_at = models.DateTimeField(null=True, blank=True)
    
    notes = models.TextField(blank=True, null=True)
    
    class Meta:
        ordering = ['-committed_at']
        verbose_name = 'Stock Commitment'
        verbose_name_plural = 'Stock Commitments'
        indexes = [
            models.Index(fields=['inv_item', 'status']),
            models.Index(fields=['order', 'status']),
            models.Index(fields=['production_plan', 'status']),
        ]
    
    def __str__(self):
        return f"{self.order.order_name} - {self.inv_item.item_name} ({self.committed_quantity})"
    
    def release(self):
        """Release this stock commitment"""
        try:
            self.status = 'Released'
            self.released_at = timezone.now()
            self.save(update_fields=['status', 'released_at'])
            return True
        except Exception as e:
            import logging
            logger = logging.getLogger(__name__)
            logger.error(f"Failed to release commitment {self.id}: {str(e)}")
            return False


class Production_Indent(models.Model):
    """
    Production Indent - The Brain of Efficient Production
    
    This model prevents over-production by:
    1. Calculating exact net requirement (order qty - free stock)
    2. Tracking committed stock to other orders
    3. Respecting buffer stock levels
    4. Logging complete decision-making process
    5. Auto-expiring only when linked production completes
    """
    indent_code = models.CharField(max_length=254, unique=True, blank=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    order = models.ForeignKey(Orders, on_delete=models.CASCADE, null=True, blank=True, related_name='production_indents')
    prod_master = models.ForeignKey(Product_Master, on_delete=models.CASCADE)
    inv_item = models.ForeignKey(
        Inv_Item,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        help_text="Linked inventory item if product is stored as inventory"
    )
    
    # ============ QUANTITY BREAKDOWN ============
    order_quantity = models.DecimalField(
        max_digits=15,
        decimal_places=3,
        help_text="Total quantity from order"
    )
    
    # Available inventory breakdown
    opening_stock = models.DecimalField(
        max_digits=15,
        decimal_places=3,
        default=0,
        help_text="Opening stock in Inv_Item.current_stock"
    )
    batch_stock = models.DecimalField(
        max_digits=15,
        decimal_places=3,
        default=0,
        help_text="Stock in batches (Inv_item_batches)"
    )
    total_available_stock = models.DecimalField(
        max_digits=15,
        decimal_places=3,
        default=0,
        help_text="opening_stock + batch_stock"
    )
    
    # Committed stock (already allocated to other orders)
    committed_stock = models.DecimalField(
        max_digits=15,
        decimal_places=3,
        default=0,
        help_text="Stock committed to other pending/in-progress production plans"
    )
    
    # Buffer stock (safety stock that should not be used)
    buffer_stock = models.DecimalField(
        max_digits=15,
        decimal_places=3,
        default=0,
        help_text="Safety/buffer stock (from min_stock setting). Can be set to 0 by customer."
    )
    
    # Free stock calculation
    free_stock = models.DecimalField(
        max_digits=15,
        decimal_places=3,
        default=0,
        help_text="total_available_stock - committed_stock - buffer_stock"
    )
    
    # Final production requirement (NO PARTIAL FULFILLMENT)
    indent_quantity = models.DecimalField(
        max_digits=15,
        decimal_places=3,
        help_text="Net quantity to produce = order_quantity - free_stock (ALWAYS FULL REQUIREMENT)"
    )
    
    unit = models.CharField(max_length=25)
    
    # ============ COMMITTED STOCK TRACKING ============
    committed_to_orders = models.ManyToManyField(
        Orders,
        through='Stock_Commitment',
        related_name='committed_from_indents',
        blank=True,
        help_text="Orders that have committed stock for this indent's product"
    )
    
    # ============ STATUS TRACKING ============
    status_choices = (
        ('Pending', 'Pending'),  # Indent created, awaiting production plan
        ('Production Scheduled', 'Production Scheduled'),  # Production plan created
        ('In Production', 'In Production'),  # Production started
        ('Completed', 'Completed'),  # Production completed (INDENT EXPIRES HERE)
        ('Cancelled', 'Cancelled'),  # Indent cancelled
        ('Fulfilled from Stock', 'Fulfilled from Stock'),  # Order fulfilled without production
    )
    status = models.CharField(choices=status_choices, max_length=30, default='Pending')

    # ============ LINKED RECORDS ============
    production_plan = models.ForeignKey(
        Production_Plan,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='indent',
        help_text="Production plan created from this indent"
    )
    
    # ============ DECISION LOG ============
    decision_log = models.JSONField(
        default=dict,
        help_text="""Complete calculation log with:
        {
            'timestamp': 'ISO datetime',
            'user': 'username',
            'stock_breakdown': {
                'opening_stock': float,
                'batch_stock': float,
                'total_available': float
            },
            'commitments': [
                {'order': 'order_name', 'quantity': float, 'production_plan': 'plan_id'},
                ...
            ],
            'committed_total': float,
            'buffer_stock': float,
            'buffer_source': 'min_stock setting or custom',
            'free_stock_calculation': 'total_available - committed - buffer',
            'free_stock': float,
            'indent_calculation': 'order_qty - free_stock',
            'indent_quantity': float,
            'can_fulfill_from_stock': boolean,
            'warnings': [...],
            'notes': [...]
        }
        """
    )
    
    # ============ METADATA ============
    created = models.DateTimeField(auto_now_add=True)
    updated = models.DateTimeField(auto_now=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='created_indents'
    )
    
    # Expiry tracking (only expires when production completes)
    is_expired = models.BooleanField(
        default=False,
        help_text="Automatically set to True when linked production_plan status = 'Completed'"
    )
    expired_at = models.DateTimeField(null=True, blank=True)
    
    notes = models.TextField(blank=True, null=True, help_text="Additional notes or remarks")
    
    class Meta:
        ordering = ['-created']
        verbose_name = 'Production Indent'
        verbose_name_plural = 'Production Indents'
        indexes = [
            models.Index(fields=['order', 'status']),
            models.Index(fields=['status', 'created']),
            models.Index(fields=['prod_master', 'status']),
            models.Index(fields=['production_plan']),
            models.Index(fields=['is_expired', 'status']),
        ]
    
    def __str__(self):
        return f"{self.indent_code} - {self.order.order_name} ({self.indent_quantity} {self.unit})"
    
    def save(self, *args, **kwargs):
        if not self.indent_code:
            self.indent_code = self.generate_indent_code()
        
        # Auto-calculate free_stock if not already set
        if self.free_stock == 0 and (self.total_available_stock or self.committed_stock or self.buffer_stock):
            self.free_stock = max(
                Decimal('0'),
                self.total_available_stock - self.committed_stock - self.buffer_stock
            )
        
        super().save(*args, **kwargs)
    
    def generate_indent_code(self):
        """Generate unique indent code: IND-YYMM-XXXX"""
        try:
            from datetime import datetime
            prefix = "IND"
            date_part = datetime.now().strftime("%y%m")
            
            # Get last indent with same prefix
            last_indent = Production_Indent.objects.filter(
                indent_code__startswith=f"{prefix}-{date_part}"
            ).order_by('-indent_code').first()
            
            if last_indent and last_indent.indent_code:
                try:
                    last_number = int(last_indent.indent_code.split('-')[-1])
                    new_number = last_number + 1
                except (ValueError, IndexError):
                    new_number = 1
            else:
                new_number = 1
            
            return f"{prefix}-{date_part}-{new_number:04d}"
        except Exception as e:
            # Fallback to UUID
            import uuid
            return f"IND-{str(uuid.uuid4())[:8].upper()}"
    
    def get_calculation_summary(self):
        """Get human-readable calculation summary"""
        return {
            'indent_code': self.indent_code,
            'order_code': self.order.order_code,
            'order_quantity': float(self.order_quantity),
            'available_breakdown': {
                'opening_stock': float(self.opening_stock),
                'batch_stock': float(self.batch_stock),
                'total': float(self.total_available_stock)
            },
            'committed_stock': float(self.committed_stock),
            'buffer_stock': float(self.buffer_stock),
            'free_stock': float(self.free_stock),
            'indent_quantity': float(self.indent_quantity),
            'calculation': f"{self.order_quantity} (order) - {self.free_stock} (free) = {self.indent_quantity} (produce)",
            'unit': self.unit,
            'status': self.status,
            'can_fulfill_from_stock': self.can_fulfill_from_stock()
        }
    
    def can_fulfill_from_stock(self):
        """Check if order can be fulfilled entirely from existing free stock"""
        return self.free_stock >= self.order_quantity
    
    def mark_production_scheduled(self, production_plan):
        """Update status when production plan is created"""
        try:
            self.production_plan = production_plan
            self.status = 'Production Scheduled'
            self.save(update_fields=['production_plan', 'status', 'updated'])
            
            import logging
            logger = logging.getLogger(__name__)
            logger.info(f"Indent {self.indent_code} marked as Production Scheduled - Plan: {production_plan.plan_id}")
            return True
        except Exception as e:
            import logging
            logger = logging.getLogger(__name__)
            logger.error(f"Failed to mark indent {self.indent_code} as scheduled: {str(e)}")
            return False
    
    def check_and_expire(self):
        """
        Check if linked production plan is completed and expire indent if so.
        This is the ONLY way an indent expires.
        """
        try:
            if self.production_plan and self.production_plan.action == 'Completed':
                self.is_expired = True
                self.expired_at = timezone.now()
                self.status = 'Completed'
                self.save(update_fields=['is_expired', 'expired_at', 'status', 'updated'])
                
                import logging
                logger = logging.getLogger(__name__)
                logger.info(
                    f"Indent {self.indent_code} auto-expired - "
                    f"Production plan {self.production_plan.plan_id} completed"
                )
                return True
            return False
        except Exception as e:
            import logging
            logger = logging.getLogger(__name__)
            logger.error(f"Error checking expiry for indent {self.indent_code}: {str(e)}")
            return False


class Delivery_Order(models.Model):
    do_id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    do_code = models.CharField(max_length=254, unique=True, blank=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, null=False, blank=False)
    sender = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, related_name='do_sender', null=True, blank=True)
    receiver = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='do_receiver', null=True, blank=True)
    order = models.ForeignKey(Orders, on_delete=models.CASCADE, related_name='delivery_orders')
    customer = models.ForeignKey(Customer, on_delete=models.SET_NULL, null=True, blank=True)
    # Denormalized convenience field for single-item DO header display.
    # Source of truth for item-level accounting is Delivery_Order_Item.inv_item.
    inv_item = models.ForeignKey(Inv_Item, on_delete=models.SET_NULL, null=True, blank=True)
    quantity = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    date = models.DateTimeField(default=timezone.now)
    notes = models.TextField(max_length=5000, blank=True, null=True)
    total_amount = models.DecimalField(max_digits=15, decimal_places=2, default=0)
    tax_amount = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    final_amount = models.DecimalField(max_digits=15, decimal_places=2, default=0)
    created = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f'{self.do_code}'

    def save(self, *args, **kwargs):
        if not self.do_code:
            self.do_code = self.generate_do_code()
        super().save(*args, **kwargs)

    def generate_do_code(self):
        prefix = "DO-"
        length = 5
        while True:
            number_part = ''.join(random.choices(string.digits, k=length))
            code = f"{prefix}{self.user.id}-{number_part}"
            if not Delivery_Order.objects.filter(do_code=code).exists():
                return code


class Delivery_Order_Item(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, null=False, blank=False)
    delivery_order = models.ForeignKey(Delivery_Order, on_delete=models.CASCADE, related_name='items')
    inv_item = models.ForeignKey(Inv_Item, on_delete=models.CASCADE, related_name='delivery_items')
    quantity = models.DecimalField(max_digits=10, decimal_places=2)
    price = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    tax_rate = models.FloatField(default=0)
    item_value = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    tax_value = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    subtotal = models.DecimalField(max_digits=10, decimal_places=2, default=0)

    def __str__(self):
        return f'{self.inv_item.item_name}'

    def save(self, *args, **kwargs):
        quantity = self.quantity if self.quantity is not None else Decimal(0)
        price = self.price if self.price is not None else Decimal(0)
        tax_rate = self.tax_rate if self.tax_rate is not None else 0.0
        tax_rate_decimal = Decimal(tax_rate)
        self.item_value = quantity * price
        self.tax_value = (tax_rate_decimal * self.item_value) / Decimal(100)
        self.subtotal = self.item_value + self.tax_value
        super(Delivery_Order_Item, self).save(*args, **kwargs)


class ProcurementRecommendation(models.Model):
    """
    An agent-drafted procurement recommendation awaiting human approval.
    Created by the Procurement Agent (reactive or proactive).
    Never creates a PO automatically — always requires explicit user approval.
    On approval: a Requirements record is created and linked via the requirements FK.
    """

    STATUS_CHOICES = [
        ('draft',    'Draft'),
        ('pending',  'Pending Approval'),
        ('approved', 'Approved'),
        ('rejected', 'Rejected'),
        ('executed', 'Executed'),   # Requirements / PO record created
    ]
    URGENCY_CHOICES = [
        ('critical', 'Critical — Production currently blocked'),
        ('urgent',   'Urgent — Will block production within 7 days'),
        ('planned',  'Planned — Proactive reorder before hitting minimum stock'),
    ]

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='procurement_recommendations'
    )

    # The agent run that produced this recommendation
    agent_log = models.ForeignKey(
        'spout.AgentDecisionLog',
        on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name='procurement_recommendations'
    )

    # The order that triggered this recommendation (null for proactive scans)
    order = models.ForeignKey(
        'Orders',
        on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name='procurement_recommendations'
    )

    inv_item = models.ForeignKey(
        'Inv_Item',
        on_delete=models.CASCADE,
        related_name='procurement_recommendations'
    )

    # Preferred vendor — null if agent couldn't find a mapped vendor
    vendor = models.ForeignKey(
        'Vendors',
        on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name='procurement_recommendations'
    )

    # ── Recommendation details ────────────────────────────────────────
    recommended_qty = models.DecimalField(max_digits=14, decimal_places=3)
    unit = models.CharField(max_length=50)
    urgency = models.CharField(max_length=20, choices=URGENCY_CHOICES)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='pending')

    # Plain-language explanation shown to the approver
    agent_reasoning = models.TextField(
        help_text='Why this vendor was selected and why this quantity was recommended.'
    )

    vendor_lead_time_days = models.IntegerField(null=True, blank=True)
    estimated_arrival = models.DateField(null=True, blank=True)
    estimated_unit_price = models.DecimalField(
        max_digits=14, decimal_places=3, null=True, blank=True
    )

    # ── Approval tracking ────────────────────────────────────────────
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name='approved_procurement_recommendations'
    )
    approved_at = models.DateTimeField(null=True, blank=True)

    # ── Rejection tracking ───────────────────────────────────────────
    rejected_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name='rejected_procurement_recommendations'
    )
    rejection_reason = models.TextField(blank=True)

    # Set when a Requirements record is created after approval
    requirements = models.ForeignKey(
        'Requirements',
        on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name='procurement_recommendations'
    )

    created = models.DateTimeField(auto_now_add=True)
    updated = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created']
        indexes = [
            models.Index(fields=['user', 'status', 'urgency']),
            models.Index(fields=['order']),
            models.Index(fields=['inv_item', 'status']),
        ]
        verbose_name = 'Procurement Recommendation'
        verbose_name_plural = 'Procurement Recommendations'

    def __str__(self):
        return f'[{self.get_urgency_display()}] {self.inv_item} — {self.status}'

    def approve(self, approved_by_user):
        """Mark as approved. Caller is responsible for creating the Requirements record."""
        from django.utils import timezone
        self.status = 'approved'
        self.approved_by = approved_by_user
        self.approved_at = timezone.now()
        self.save(update_fields=['status', 'approved_by', 'approved_at', 'updated'])

    def reject(self, rejected_by_user, reason=''):
        """Mark as rejected with optional reason."""
        from django.utils import timezone
        self.status = 'rejected'
        self.rejected_by = rejected_by_user
        self.rejection_reason = reason
        self.save(update_fields=['status', 'rejected_by', 'rejection_reason', 'updated'])

    def mark_executed(self, requirements_obj):
        """Called after the Requirements record is created on approval."""
        self.status = 'executed'
        self.requirements = requirements_obj
        self.save(update_fields=['status', 'requirements', 'updated'])

