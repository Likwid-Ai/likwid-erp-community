from django.db import models
import uuid
from django.db.models.fields.related import ForeignKey, OneToOneField, ManyToManyField
from datetime import datetime

from django.template.defaultfilters import slugify
import string
import random
from django.contrib import messages, auth
from datetime import timedelta
from django.utils import timezone
from django.db.models import Sum
from decimal import Decimal
from django.utils.timezone import now
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity
from flow.models import Product_Category, Product_Master, Inv_Item, Orders, Product_Master, Stock_Usage, Inv_item_batches, BatchWithdrawalRecord
from django.conf import settings
# Create your models here.

import logging

logger = logging.getLogger(__name__)

# Create your models here.

class Quality_parameter(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, null=False, blank=False, default=4)
    p_name = models.CharField(max_length=254, blank=False, null = False)
    floor = models.DecimalField(max_digits=10, decimal_places=2, null=True, default=0, blank=True)
    ciel = models.DecimalField(max_digits=10, decimal_places=2, null=True, default=0, blank=True)
    rule_choices = (
        ('Less Than', 'Less Than'),
        ('Between','Between'),
        ('Greater Than','Greater Than'),
        ('Equals','Equals'),
    )
    rule = models.CharField(choices=rule_choices,max_length=20, null=True, blank=True)
    p_unit = models.CharField(max_length=120, blank=False, null = False)
    instruction = models.TextField(max_length=5000, blank = True, null = True)

    def __str__(self):
            return f'{self.p_name}'


class Production_WF(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, null=False, blank=False)
    prod_master = models.ForeignKey(Product_Master,on_delete=models.SET_NULL, null='Nill', blank=True)
    inv_item = models.ForeignKey('flow.Inv_Item', on_delete=models.SET_NULL, null=True, blank=True)
    pwf_step = models.CharField(max_length=254, blank=False, null = False)
    pwf_step_number = models.BigIntegerField(null=False, blank=False)
    actionchoice = (
        ('Pending', 'Pending'),
        ('In Progress','In Progress'),
        ('Completed','Completed'),
        ('Delayed','Delayed'),
        ('Halted','Halted'),
    )
    production_actions = models.CharField(choices=actionchoice, max_length=50, null=True, blank=True)
    tat = models.BigIntegerField(null=True, blank=True, help_text="Turnaround time in hours")
    quality_metric = models.ForeignKey(Quality_parameter, on_delete=models.SET_NULL, null=True, blank=True)
    tat_unitchoice = (
        ('Month', 'Months'),
        ('Weeks','Weeks'),
        ('Days','Days'),
        ('Hours','Hours'),
        ('Minutes','Minutes'),
    )
    tat_choice = models.CharField(choices=tat_unitchoice,max_length=20, null=True, blank=True, default='Hours')
    
    depends_on_stage = models.ForeignKey(
        'self',
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='dependent_stages',
        help_text="Previous stage that must complete first"
    )
    
    auto_start_conditions = models.JSONField(
        default=dict,
        blank=True,
        help_text='Conditions to auto-start: {"materials_available": true, "previous_stage_complete": true}'
    )
    
    auto_complete_conditions = models.JSONField(
        default=dict,
        blank=True,
        help_text='Conditions to auto-complete: {"output_recorded": true, "quality_passed": true}'
    )
    
    stage_description = models.TextField(
        blank=True,
        null=True,
        help_text="Detailed description of this stage"
    )

    def __str__(self):
            return f'{self.pwf_step}'
    
    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        if self.quality_metric:
            Quality_Master.objects.create(
                user=self.user,
                prod_master=self.prod_master,
                prod_stage=self,
                parameter=self.quality_metric
            )
        else:
            pass
    
    def get_assigned_machines(self):
        """Get all machines capable of performing this stage"""
        from .models import Machinery_Product_Mapping  # Import here to avoid circular import
        return Machinery_Product_Mapping.objects.filter(
            prod_wf=self,
            is_active=True
        ).select_related('machinery')
    
    def get_primary_machine(self):
        """Get the primary machine for this stage"""
        from .models import Machinery_Product_Mapping
        return Machinery_Product_Mapping.objects.filter(
            prod_wf=self,
            is_primary=True,
            is_active=True
        ).select_related('machinery').first()
   

#Quality Models
class Quality_Master(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, null=False, blank=False)
    prod_master = models.ForeignKey(Product_Master,on_delete=models.SET_NULL, null='Nill', blank=True)
    inv_item = models.ForeignKey('flow.Inv_Item', on_delete=models.SET_NULL, null=True, blank=True)
    prod_stage = models.ForeignKey(Production_WF, on_delete=models.SET_NULL, null='Nill', blank=True)
    parameter = models.ForeignKey(Quality_parameter, on_delete=models.CASCADE, null=False, blank=False )
    
    def __str__(self):
            return f'{self.parameter}'
     


# Assets Models
    
class Machinery(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, null=False, blank=False)
    prod_cat = models.ForeignKey(Product_Category, on_delete=models.CASCADE, null=False, blank=False)
    asset_name = models.CharField(max_length=254, blank=False, null = False)
    daily_capacity = models.DecimalField(max_digits=10, decimal_places=2, null=False, blank=False,default=0)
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
    unit = models.CharField(choices=unitchoice, max_length=25, null=True, blank=True)
    is_pool = models.BooleanField(
        null=True,
        blank=True,
        help_text="If True, this represents a pool of similar machines"
    )
    
    total_machines_in_pool = models.IntegerField(
        default=1,
        help_text="Total number of machines in pool (e.g., 300)"
    )
    
    capacity_per_machine = models.DecimalField(
        max_digits=10, 
        decimal_places=2,
        null=True,
        blank=True,
        help_text="DAILY capacity per individual machine in pool"
    )
    working_hours_per_day = models.DecimalField(
        max_digits=4, 
        decimal_places=2, 
        default=8.00,
        help_text="Standard working hours per day for this machine (default: 8 hours)"
    )
    created = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        if self.is_pool:
            return f'{self.asset_name} (Pool: {self.total_machines_in_pool} machines)'
        return f'{self.asset_name}'
    
    def save(self, *args, **kwargs):
        """
        Auto-calculate daily_capacity for pools
        For non-pool machines, use capacity_per_machine as daily_capacity if provided
        """
        if self.is_pool and self.capacity_per_machine:
            # Auto-calculate: capacity_per_machine * total_machines_in_pool
            self.daily_capacity = self.capacity_per_machine * self.total_machines_in_pool
        elif not self.is_pool and self.capacity_per_machine:
            # For single machines, capacity_per_machine is the daily_capacity
            self.daily_capacity = self.capacity_per_machine
        super().save(*args, **kwargs)
    
    @property
    def get_pool_info(self):
        """
        Return pool information for display
        """
        if self.is_pool:
            return {
                'is_pool': True,
                'total_machines': self.total_machines_in_pool,
                'capacity_per_machine': self.capacity_per_machine,
                'total_capacity': self.daily_capacity
            }
        return {
            'is_pool': False,
            'total_capacity': self.daily_capacity
        }
    

class Production_Employees(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, null=False, blank=False)
    emp_code = models.CharField(max_length=254, unique=True, blank=True)
    emp_name = models.CharField(max_length=254, blank=False, null = False)
    daily_working_hours = models.DecimalField(max_digits=10, decimal_places=2, null=False, blank=False,default=0)
    salary = models.DecimalField(max_digits=10, decimal_places=2, null=False, blank=False,default=0)
    hourly_rate = models.DecimalField(max_digits=10, decimal_places=2, null=False, blank=False,default=0)
    created = models.DateTimeField(auto_now_add=True)

    def __str__(self):
            return f'{self.emp_name}'
    
    def save(self, *args, **kwargs):
        if not self.user:
            self.user = kwargs.get('user')

        if not self.emp_code:
            self.emp_code = self.generate_pemp_code()

        if self.salary and self.daily_working_hours:
            total_working_hours_in_month = Decimal(self.daily_working_hours) * 26
            if total_working_hours_in_month > 0:
                self.hourly_rate = self.salary / total_working_hours_in_month
            else:
                self.hourly_rate = 0
        
        super().save(*args, **kwargs)

    def generate_pemp_code(self):      
        prefix = "PR-EMP-"
        length = 5
        while True:
            number_part = ''.join(random.choices(string.digits, k=length))
            code = f"{prefix}{self.user.id}-{number_part}"
            if not Production_Employees.objects.filter(emp_code=code).exists():
                return code
            

class Production_Plan(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, null=False, blank=False)
    plan_id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    plan_name = models.CharField(max_length=254, null=True, blank=True)
    prod_master = models.ForeignKey(Product_Master,on_delete=models.SET_NULL, null='Nill', blank=True)
    inv_item = models.ForeignKey('flow.Inv_Item', on_delete=models.SET_NULL, null=True, blank=True, related_name='production_plans')
    bom_cal_choice = (
        ('Capacity', 'By Capacity'),
        ('Output', 'By Output')
    )
    bom_cal = models.CharField(
        max_length=10, 
        choices=bom_cal_choice, 
        default='Capacity',
        help_text="Choose 'capacity' for batch calculations or 'output' for material loss calculations"
    )
    capacity = models.DecimalField(max_digits=10, decimal_places=2, null=False, blank=False,default=0)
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
    unit = models.CharField(choices=unitchoice, max_length=25, null=True, blank=True)
    date = models.DateField(default=timezone.now)
    actionchoice = (
        ('Pending', 'Pending'),
        ('In Progress','In Progress'),
        ('Completed','Completed'),
        ('Delayed','Delayed'),
        ('Cancelled','Cancelled'),
    )
    action = models.CharField(choices=actionchoice, max_length=50, default='Pending', null=True, blank=True)
    created = models.DateTimeField(auto_now_add=True)
    updated = models.DateTimeField(auto_now=True)
    production_type_choice = (
        ('Made-to-Order', 'Made-to-Order'),
        ('Made-to-Stock', 'Made-to-Stock'),
    )
    prod_type = models.CharField(choices=production_type_choice, max_length=25, default='Made-to-Order')
    estimated_completion_date = models.DateField(
        null=True, 
        blank=True,
        help_text='Estimated date when production will be completed'
    )
    actual_completion_date = models.DateField(
        null=True, 
        blank=True,
        help_text='Actual date when production was completed'
    )
    estimated_duration_days = models.DecimalField(
        max_digits=10, 
        decimal_places=2, 
        null=True, 
        blank=True,
        default=0,
        help_text='Estimated production duration in days'
    )

    # Machine Assignment Tracking
    total_machines_assigned = models.IntegerField(
        default=0,
        help_text='Total number of machines assigned to this production plan'
    )
    is_scheduled = models.BooleanField(
        default=False,
        help_text='Whether this plan has been scheduled with machines assigned'
    )

    # Metadata and Notes
    scheduling_metadata = models.JSONField(
        default=dict,
        blank=True,
        help_text='Metadata about scheduling: machines, start dates, completion dates, etc.'
    )
    notes = models.TextField(
        blank=True,
        null=True,
        help_text='Additional notes about this production plan'
    )

    allocated_machinery = models.ForeignKey(
        Machinery,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='allocated_production_plans',
        help_text="Machine or Pool allocated for this production"
    )

    machines_allocated_from_pool = models.IntegerField(
        default=0,
        help_text="Number of machines allocated from pool (0 if not a pool or individual machine)"
    )

    is_pool_allocation = models.BooleanField(
        default=False,
        null=True,  # Add this
        blank=True, 
        help_text="True if this plan uses a machine pool"
    )

    pool_allocation_schedule = models.JSONField(
        null=True,
        blank=True,
        help_text="Day-by-day breakdown: [{'day': 1, 'machines_used': 100, 'quantity': 10000}, ...]"
    )

    def __str__(self):
            return f'{self.plan_name}'
    
    def save(self, *args, **kwargs):
        is_new = self.pk is None  # Check if this is a new plan

        if not is_new and self.pk:
            # Get the old instance from database
            try:
                old_instance = Production_Plan.objects.get(pk=self.pk)
                
                # If status changed to Completed and actual_completion_date is not set
                if old_instance.action != 'Completed' and self.action == 'Completed':
                    if not self.actual_completion_date:
                        self.actual_completion_date = timezone.now().date()
                        logger.info(f"Auto-set actual_completion_date for plan {self.plan_id}")
            except Production_Plan.DoesNotExist:
                pass
        
        if not self.plan_name:
            date_str = self.date.strftime('%d-%m-%Y')
            if self.prod_master:
                self.plan_name = f'{self.prod_master.prod_master_name} - {date_str}'

        super().save(*args, **kwargs) 

        last_plans = Production_Plan.objects.filter(prod_master=self.prod_master).exclude(plan_id=self.plan_id).order_by('-created')

        last_plan = None
        for plan in last_plans:
            if Assign_Resources.objects.filter(prod_plan=plan).exists():
                last_plan = plan
                break  

        # Debugging: Print last valid plan details
        print(f"Last valid plan found: {last_plan}") if last_plan else print("No previous plan with assignments found.")

        # Create Planning_WF steps (if they don’t already exist)
        existing_steps = Planning_WF.objects.filter(prod_plan=self)
        new_steps = list(existing_steps) if existing_steps.exists() else []

        if not existing_steps:
            if self.inv_item:
                workflows = Production_WF.objects.filter(inv_item=self.inv_item).order_by('pwf_step_number')
            else:
                workflows = Production_WF.objects.filter(prod_master=self.prod_master).order_by('pwf_step_number')

            for wf in workflows:
                new_step = Planning_WF.objects.create(
                    user=self.user,
                    prod_master=self.prod_master,
                    prod_plan=self,
                    pwf_step=wf.pwf_step,
                    pwf_step_number=wf.pwf_step_number,
                    production_actions='Pending',
                    tat=wf.tat,
                    tat_choice = wf.tat_choice,
                    quality_metric=wf.quality_metric,
                )
                new_steps.append(new_step)
        
        existing_qpms = Quality_prod_param.objects.filter(prod_plan=self)
        new_qpms = list(existing_qpms) if existing_qpms.exists() else []
        
        if not existing_qpms:
             qpms = Quality_Master.objects.filter(prod_master=self.prod_master)
             for param in qpms:
                  prod_param = Quality_prod_param.objects.create(
                       user = self.user,
                       prod_master = self.prod_master,
                       prod_plan = self,
                       p_name = param.parameter.p_name,
                       floor = param.parameter.floor,
                       ciel = param.parameter.ciel,
                       rule = param.parameter.rule,
                       p_unit = param.parameter.p_unit,
                       instruction = param.parameter.instruction,
                       status = 'Pending',
                       
                  )
                  new_qpms.append(prod_param)
        
        # Auto-create Dist_plan for MTS production plans (prod_master and/or inv_item)
        if is_new and self.prod_type == 'Made-to-Stock' and self.capacity > 0 and (
            self.prod_master or self.inv_item
        ):
            try:
                # Check if Dist_plan already exists for this plan
                existing_dist_plan = Dist_plan.objects.filter(prod_plan=self, inv_item__isnull=False).first()
                
                if not existing_dist_plan and self.inv_item and not self.prod_master:
                    # Manual MTS job: output is the selected inventory item (FG or SFG)
                    dist_plan = Dist_plan.objects.create(
                        user=self.user,
                        prod_plan=self,
                        order=None,
                        inv_item=self.inv_item,
                        qty=self.capacity,
                        unit=self.unit or 'No',
                        status='Pending'
                    )
                    logger.info(f"Auto-created Dist_plan for inv_item MTS plan: {self.plan_name}")
                    try:
                        from .functions import create_bom_for_dist_plan
                        create_bom_for_dist_plan(dist_plan)
                    except Exception as bom_error:
                        logger.error(f"Error creating BOM for inv_item MTS Dist_plan: {str(bom_error)}")
                
                elif not existing_dist_plan and self.prod_master:
                    # Find or get inventory item matching the product master
                    # Try to find existing Finished Goods item with matching name
                    inv_item = Inv_Item.objects.filter(
                        user=self.user,
                        item_type='Finished Goods',
                        item_name__iexact=self.prod_master.prod_master_name
                    ).first()
                    
                    # If not found, try to find by similar name or create new one
                    if not inv_item:
                        # Try fuzzy match
                        inv_item = Inv_Item.objects.filter(
                            user=self.user,
                            item_type='Finished Goods'
                        ).filter(item_name__icontains=self.prod_master.prod_master_name[:20]).first()
                    
                    # If still not found, create a new inventory item
                    if not inv_item:
                        inv_item = Inv_Item.objects.create(
                            user=self.user,
                            item_name=self.prod_master.prod_master_name,
                            item_type='Finished Goods',
                            current_stock=0,
                            unit=self.unit or 'No',
                            buying_price=0,
                            prod_plan=self
                        )
                        logger.info(f"Created new Inv_Item for MTS plan: {inv_item.item_name}")
                    
                    # Create Dist_plan for MTS
                    dist_plan = Dist_plan.objects.create(
                        user=self.user,
                        prod_plan=self,
                        order=None,
                        inv_item=inv_item,
                        qty=self.capacity,
                        unit=self.unit or 'No',
                        status='Pending'
                    )
                    
                    logger.info(f"Auto-created Dist_plan for MTS production plan: {self.plan_name}")
                    
                    # Create BOM for the Dist_plan
                    try:
                        from .functions import create_bom_for_dist_plan
                        bom_result = create_bom_for_dist_plan(dist_plan)
                        if bom_result.get('success'):
                            logger.info(f"Auto-created BOM for MTS Dist_plan: {dist_plan.id}")
                    except Exception as bom_error:
                        logger.error(f"Error creating BOM for MTS Dist_plan: {str(bom_error)}")
                        
            except Exception as dist_error:
                logger.error(f"Error auto-creating Dist_plan for MTS plan {self.plan_id}: {str(dist_error)}")
    
    def get_assigned_machines(self):
        """Get all machines assigned to this production plan"""
        from spout.models import Assign_Resources
        
        machine_ids = set()
        assignments = Assign_Resources.objects.filter(
            prod_plan=self
        ).prefetch_related('mach')
        
        for assignment in assignments:
            for machine in assignment.mach.all():
                machine_ids.add(machine.id)
        
        from spout.models import Machinery
        return Machinery.objects.filter(id__in=machine_ids)

    def update_machine_count(self):
        """Update total machine count with pool-aware logic."""
        machines = self.get_assigned_machines()
        assigned_machine_rows = machines.count()

        # For pool allocations, one machine row may represent N allocated machines.
        if self.is_pool_allocation and self.machines_allocated_from_pool:
            self.total_machines_assigned = max(
                int(self.machines_allocated_from_pool),
                int(assigned_machine_rows),
            )
        else:
            self.total_machines_assigned = assigned_machine_rows
        self.is_scheduled = self.total_machines_assigned > 0
        self.save(update_fields=['total_machines_assigned', 'is_scheduled'])
        return self.total_machines_assigned

    def calculate_completion_date(self):
        """Calculate estimated completion date based on Planning_WF stages"""
        from datetime import timedelta
        from decimal import Decimal
        
        if not self.date:
            return None
        
        # Get all Planning_WF stages
        stages = Planning_WF.objects.filter(prod_plan=self).order_by('pwf_step_number')
        
        if not stages.exists():
            return self.date
        
        # Calculate total TAT in hours
        total_hours = Decimal('0')
        for stage in stages:
            if stage.tat and stage.tat_choice:
                if stage.tat_choice == 'Hours':
                    total_hours += Decimal(str(stage.tat))
                elif stage.tat_choice == 'Days':
                    total_hours += Decimal(str(stage.tat)) * Decimal('8')  # 8 hours per day
                elif stage.tat_choice == 'Minutes':
                    total_hours += Decimal(str(stage.tat)) / Decimal('60')
        
        # Convert to days (8 hours per day)
        total_days = (total_hours / Decimal('8')).quantize(Decimal('0.1'))
        
        # Calculate completion date
        completion_date = self.date + timedelta(days=float(total_days))
        
        # Update fields
        self.estimated_duration_days = total_days
        self.estimated_completion_date = completion_date
        self.save(update_fields=['estimated_duration_days', 'estimated_completion_date'])
        
        return completion_date

    def get_orders_mapped(self):
        """Get all orders mapped to this production plan via Dist_plan"""
        from spout.models import Dist_plan
        
        dist_plans = Dist_plan.objects.filter(
            prod_plan=self
        ).select_related('order')
        
        return [dist.order for dist in dist_plans if dist.order]



class Planning_WF(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, null=False, blank=False)
    prod_master = models.ForeignKey(Product_Master,on_delete=models.SET_NULL, null='Nill', blank=True)
    prod_plan = models.ForeignKey(Production_Plan, on_delete=models.CASCADE, null='Nill', blank=True)
    pwf_step = models.CharField(max_length=254, blank=False, null = False)
    pwf_step_number = models.BigIntegerField(null=False, blank=False)
    actionchoice = (
        ('Pending', 'Pending'),
        ('In Progress','In Progress'),
        ('Completed','Completed'),
        ('Delayed','Delayed'),
        ('Halted','Halted'),
    )
    start_time = models.DateTimeField(null=True,default=timezone.now)
    end_time = models.DateTimeField(null=True,default=timezone.now)
    production_actions = models.CharField(choices=actionchoice, max_length=50, null=True, blank=True)
    tat = models.BigIntegerField(null=True, blank=True, help_text="Turnaround time in hours")
    tat_unitchoice = (
        ('Month', 'Months'),
        ('Weeks','Weeks'),
        ('Days','Days'),
        ('Hours','Hours'),
        ('Minutes','Minutes'),
    )
    tat_choice = models.CharField(choices=tat_unitchoice,max_length=20, null=True, blank=True, default='Hours')
    quality_metric = models.ForeignKey(Quality_parameter, on_delete=models.SET_NULL, null=True, blank=True)
    actual_tat = models.DecimalField(max_digits=10,decimal_places=2, null=True, blank=True,default=0.0)
    tat_difference = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True, default=0.0)
    tat_status = models.CharField(max_length=20, null=True, blank=True, default='Unknown')

    def __str__(self):
            return f'{self.pwf_step}'
    
    def get_duration_hours(self):
        if self.start_time and self.end_time:
            duration = self.end_time - self.start_time
            return duration.total_seconds() / 3600  # Convert seconds to hours
        return None
    
    def compare_tat_with_actual(self):
        actual_tat = self.get_duration_hours()  # Assuming this method returns a number or None
        tat = self.tat  # Expected TAT
        
        if actual_tat is None or tat is None:
            self.actual_tat = actual_tat
            self.tat_difference = None
            self.tat_status = 'Unknown'
        else:
            difference = actual_tat - tat
            self.actual_tat = actual_tat
            self.tat_difference = difference
            self.tat_status = 'Delayed' if difference > 0 else 'On Time'

        if self.end_time:
            self.production_actions = 'Completed'
        
        self.save()  # Save the calculated values to the database
        return {
            'actual_tat': self.actual_tat,
            'difference': self.tat_difference,
            'status': self.tat_status
        }


class Quality_prod_param(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, null=False, blank=False, default=4)
    prod_master = models.ForeignKey(Product_Master,on_delete=models.SET_NULL, null='Nill', blank=True)
    prod_plan = models.ForeignKey(Production_Plan,on_delete=models.SET_NULL, null='Nill', blank=True)
    prod_stage = models.ForeignKey(Production_WF, on_delete=models.SET_NULL, null='Nill', blank=True)
    p_name = models.CharField(max_length=254, blank=False, null = False)
    floor = models.DecimalField(max_digits=10, decimal_places=2, null=True, default=0, blank=True)
    ciel = models.DecimalField(max_digits=10, decimal_places=2, null=True, default=0, blank=True)
    rule_choices = (
        ('Less Than', 'Less Than'),
        ('Between','Between'),
        ('Greater Than','Greater Than'),
        ('Equals','Equals'),
    )
    rule = models.CharField(choices=rule_choices,max_length=20, null=True, blank=True)
    p_unit = models.CharField(max_length=120, blank=False, null = False)
    instruction = models.TextField(max_length=5000, blank = True, null = True)
    final_value = models.DecimalField(max_digits=10, decimal_places=2, null=True, default=0, blank=True)
    statuschoice = (
         ('Passed', 'Passed'),
        ('Failed','Failed'),
        ('Pending','Pending'),
    )
    status = models.CharField(choices=statuschoice, max_length=10, null=True, blank=True)

    def __str__(self):
            return f'{self.p_name}'


class Bill_of_materials(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, null=False, blank=False)
    prod_plan = models.ForeignKey(Production_Plan, on_delete=models.CASCADE, null='Nill', blank=True)
    inv_item = models.ForeignKey(Inv_Item, on_delete=models.CASCADE, null='Nill', blank=True)
    req_quantity = models.DecimalField(max_digits=10, decimal_places=2, null=False, blank=False,default=0)
    item_cost = models.DecimalField(max_digits=10, decimal_places=2, null=False, blank=False,default=0)
    item_code = models.CharField(max_length=100, unique=False , blank=True, null=True)
    actionchoice = (
        ('Pending', 'Pending'),
        ('Issued','Issued'),
    )
    action = models.CharField(choices=actionchoice, max_length=50, default='Pending', null=True, blank=True)

    def __str__(self):
            return f'{self.inv_item.item_name}'
    
    def save(self, *args, **kwargs):
        if self.inv_item:
            self.item_cost = self.req_quantity * self.inv_item.buying_price 
        super().save(*args, **kwargs)


class Assign_Resources(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, null=False, blank=False)
    prod_plan = models.ForeignKey(Production_Plan, on_delete=models.CASCADE, null=True, blank=True)
    plan_step = models.ForeignKey(Planning_WF, on_delete=models.CASCADE, null=True, blank=True)
    mach = models.ManyToManyField(Machinery, blank=True)
    emp = models.ManyToManyField(Production_Employees, blank=True)
    prod_cost = models.DecimalField(max_digits=10, decimal_places=2, null=False, blank=False,default=0)

    def __str__(self):
            return f'{self.plan_step.pwf_step}'
    
    def save(self, *args, **kwargs):
        """
        Single INSERT/UPDATE from Model.save. Recompute prod_cost after persist using
        QuerySet.update so we never call save(force_insert=True) twice — get_or_create
        passes force_insert on create; a second super().save(**same_kwargs) can trigger
        a duplicate INSERT on the primary key.
        """
        super().save(*args, **kwargs)
        total_cost = Decimal('0')
        if self.pk and self.plan_step_id:
            try:
                tat = self.plan_step.tat
                if tat is not None:
                    for employee in self.emp.all():
                        total_cost += Decimal(str(tat)) * Decimal(str(employee.hourly_rate))
            except Exception:
                total_cost = Decimal('0')
        if self.pk and total_cost != self.prod_cost:
            Assign_Resources.objects.filter(pk=self.pk).update(prod_cost=total_cost)
            self.prod_cost = total_cost


class Dist_plan(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, null=False, blank=False)
    prod_plan = models.ForeignKey(Production_Plan, on_delete=models.CASCADE, null='Nill', blank=True)
    order = models.ForeignKey(Orders, on_delete=models.CASCADE, null='Nill', blank=True)
    inv_item = models.ForeignKey(Inv_Item, on_delete=models.CASCADE, null=True, blank=True)
    qty = models.DecimalField(max_digits=10, decimal_places=2, null=False, blank=False)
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
    unit = models.CharField(choices=unitchoice, max_length=25, null=True, blank=True)
    statushoice = (
        ('Pending', 'Pending'),
        ('Completed','Completed'),
    )
    status = models.CharField(choices=statushoice, max_length=50, default='Pending', null=True, blank=True)

    def __str__(self):
            if self.order:
                return f'{self.order.order_name}'
            else:
                return f'{self.inv_item.item_name}'

# class prod_output(models.Model):
#     user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, null=False, blank=False)
#     dist_plan = models.ForeignKey(Dist_plan, on_delete=models.CASCADE, null='Nill', blank=True)
#     prod_plan = models.ForeignKey(Production_Plan, on_delete=models.CASCADE, null='Nill', blank=True)
#     qty = models.DecimalField(max_digits=10, decimal_places=2, null=False, blank=False)
#     unitchoice = (
#         ('Kg', 'Kg'),
#         ('Grams', 'Grams'),
#         ('No', 'No'),
#         ('Mtr', 'Mtr'),
#         ('Ltr', 'Ltr'),
#         ('Tonne', 'Tonne'),
#         ('Metric Tonne', 'Metric Tonne'),
#         ('Quintal', 'Quintal'),
#         ('NA', 'NA'),
#     )
#     unit = models.CharField(choices=unitchoice, max_length=25, null=True, blank=True)
#     pack_type_choice = (
#         ('Carton', 'Carton'),
#         ('Bag', 'Bag'),
#         ('Roll', 'Roll'),
#     )
#     pack_type = models.CharField(choices=pack_type_choice, max_length=25, null=True, blank=True)
#     pack_number = models.DecimalField(max_digits=10, decimal_places=2, null=False, blank=False,default=0)
#     output_qty = models.DecimalField(max_digits=20, decimal_places=2, null=False, blank=False,default=0)
#     output_description = models.TextField(max_length=5000, blank = True, null = True)
#     output_status_choice = (
#         ('Incomplete', 'Incomplete'),
#         ('Complete', 'Complete'),
#     )
#     output_status = models.CharField(choices=output_status_choice, max_length=25, null=True, blank=True)
#     batch_number = models.CharField(max_length=50, unique=False, blank=True,null=True)
#     entry_date = models.DateField(auto_now_add=True, blank=True, null=True)
#     expiry_date = models.DateField(null=True, blank=True)
#     inv_item = models.ForeignKey(Inv_Item, on_delete=models.CASCADE, null=True, blank=True)  # New field
    
#     # Output type to distinguish between MTO and MTS
#     output_type_choice = (
#         ('Made-to-Order', 'Made-to-Order'),
#         ('Made-to-Stock', 'Made-to-Stock'),
#     )
#     output_type = models.CharField(choices=output_type_choice, max_length=25, default='Made-to-Order')


#     def __str__(self):
#         if self.output_type == 'Made-to-Order':
#             return f"Output for {self.dist_plan} - {self.qty} {self.unit}"
#         else:
#             return f"Output for {self.inv_item} - {self.qty} {self.unit}"
    
#     def save(self, *args, **kwargs):
#         """
#         Persist production output with a robust, unambiguous quantity:
#         - If pack_number is provided and > 0, treat output_qty as packs * qty
#         - Otherwise, default to output_qty = qty so that maintenance and costing
#           logic always see a meaningful value without relying on packing data.
#         """
#         if self.qty is not None:
#             effective_packs = self.pack_number if self.pack_number not in (None, 0) else 1
#             self.output_qty = effective_packs * self.qty

#         # Ensure prod_plan is always populated when a Dist_plan exists so that
#         # downstream queries (maintenance, costing, dashboards) can traverse
#         # Dist_plan -> Production_Plan -> prod_output reliably.
#         if self.dist_plan:
#             self.prod_plan = self.dist_plan.prod_plan

#             # If unit is missing on the output, inherit it from the distribution plan
#             if not self.unit and getattr(self.dist_plan, "unit", None):
#                 self.unit = self.dist_plan.unit

#         super().save(*args, **kwargs)

#         from.functions import output_unit_cost
        
#         if self.dist_plan:
#             unit_cost = output_unit_cost(self.dist_plan.prod_plan, self.user)
#             inv_item = None

#             if self.output_type == 'Made-to-Order' and self.dist_plan.order:
#                 inv_item = self.dist_plan.order.inv_item
#                 if not inv_item:
#                     inv_item = Inv_Item.objects.create(
#                         user=self.user,
#                         item_name=self.dist_plan.order.order_name,
#                         item_type='Finished Goods',
#                         current_stock=0,
#                         unit=self.unit,
#                         prod_plan=self.prod_plan
#                     )
#                 inv_item.save()
#             elif self.output_type == 'Made-to-Stock' and self.dist_plan.inv_item:
#                 inv_item = self.dist_plan.inv_item

#             if inv_item is not None:
#                 Inv_item_batches.objects.create(
#                     inv_item=inv_item,
#                     batch_number=self.batch_number,
#                     quantity=self.output_qty,
#                     expiry_date=self.expiry_date,
#                     new_price=unit_cost,
#                     prod_plan=self.prod_plan
#                 )

#             from .functions import update_all_related_batch_prices
#             updated_count = update_all_related_batch_prices(self.prod_plan, unit_cost)
#             print(f"Updated {updated_count} batches with new unit cost: {unit_cost}")

#         if self.dist_plan:
#             total_output_qty = prod_output.objects.filter(dist_plan=self.dist_plan).aggregate(Sum('output_qty'))['output_qty__sum'] or 0
#             dist_plan_qty = self.dist_plan.qty if self.dist_plan else 0
#             if total_output_qty >= dist_plan_qty:
#                 prod_output.objects.filter(dist_plan=self.dist_plan).update(output_status='Complete')
#                 self.dist_plan.status = 'Completed'
#                 self.dist_plan.save()
#             else:
#                 prod_output.objects.filter(dist_plan=self.dist_plan).update(output_status='Incomplete')
#                 self.dist_plan.status = 'Pending'
#                 self.dist_plan.save()
        
#         if self.prod_plan:
#             from .functions import update_production_and_order_statuses
#             new_status = update_production_and_order_statuses(self.prod_plan)
#             print(f"Updated {new_status} batches with new unit cost")
            
"""
================================================================================
CORRECTED prod_output MODEL with Instant Maintenance Trigger
================================================================================

Replace the prod_output class in your Spout/models.py with this code.

Find the line: class prod_output(models.Model):
Replace the ENTIRE class (from 'class prod_output' until the next 'class' definition)
================================================================================
"""

class prod_output(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, null=False, blank=False)
    dist_plan = models.ForeignKey(Dist_plan, on_delete=models.CASCADE, null='Nill', blank=True)
    prod_plan = models.ForeignKey(Production_Plan, on_delete=models.CASCADE, null='Nill', blank=True)
    qty = models.DecimalField(max_digits=10, decimal_places=2, null=False, blank=False)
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
    unit = models.CharField(choices=unitchoice, max_length=25, null=True, blank=True)
    pack_type_choice = (
        ('Carton', 'Carton'),
        ('Bag', 'Bag'),
        ('Roll', 'Roll'),
    )
    pack_type = models.CharField(choices=pack_type_choice, max_length=25, null=True, blank=True)
    pack_number = models.DecimalField(max_digits=10, decimal_places=2, null=False, blank=False,default=0)
    output_qty = models.DecimalField(max_digits=20, decimal_places=2, null=False, blank=False,default=0)
    output_description = models.TextField(max_length=5000, blank = True, null = True)
    output_status_choice = (
        ('Incomplete', 'Incomplete'),
        ('Complete', 'Complete'),
    )
    output_status = models.CharField(choices=output_status_choice, max_length=25, null=True, blank=True)
    batch_number = models.CharField(max_length=50, unique=False, blank=True,null=True)
    # Date-only stamp for backward compatibility and reporting
    entry_date = models.DateField(auto_now_add=True, blank=True, null=True)
    # High‑resolution timestamp for industry‑grade usage tracking
    # (used by maintenance to split output before/after completion precisely)
    entry_datetime = models.DateTimeField(auto_now_add=True, blank=True, null=True, db_index=True)
    expiry_date = models.DateField(null=True, blank=True)
    inv_item = models.ForeignKey(Inv_Item, on_delete=models.CASCADE, null=True, blank=True)
    
    # Output type to distinguish between MTO and MTS
    output_type_choice = (
        ('Made-to-Order', 'Made-to-Order'),
        ('Made-to-Stock', 'Made-to-Stock'),
    )
    output_type = models.CharField(choices=output_type_choice, max_length=25, default='Made-to-Order')


    def __str__(self):
        if self.output_type == 'Made-to-Order':
            return f"Output for {self.dist_plan} - {self.qty} {self.unit}"
        else:
            return f"Output for {self.inv_item} - {self.qty} {self.unit}"
    
    def save(self, *args, **kwargs):
        """
        Persist production output with a robust, unambiguous quantity:
        - If pack_number is provided and > 0, treat output_qty as packs * qty
        - Otherwise, default to output_qty = qty so that maintenance and costing
          logic always see a meaningful value without relying on packing data.
        
        ALSO: Triggers instant maintenance check when usage threshold is reached!
        """
        if self.qty is not None:
            effective_packs = self.pack_number if self.pack_number not in (None, 0) else 1
            self.output_qty = effective_packs * self.qty

        # Ensure prod_plan is always populated when a Dist_plan exists so that
        # downstream queries (maintenance, costing, dashboards) can traverse
        # Dist_plan -> Production_Plan -> prod_output reliably.
        if self.dist_plan:
            self.prod_plan = self.dist_plan.prod_plan

            # If unit is missing on the output, inherit it from the distribution plan
            if not self.unit and getattr(self.dist_plan, "unit", None):
                self.unit = self.dist_plan.unit

        super().save(*args, **kwargs)

        from.functions import output_unit_cost
        
        if self.dist_plan:
            unit_cost = output_unit_cost(self.dist_plan.prod_plan, self.user)
            inv_item = None

            if self.output_type == 'Made-to-Order' and self.dist_plan.order:
                inv_item = self.dist_plan.order.inv_item
                if not inv_item:
                    inv_item = Inv_Item.objects.create(
                        user=self.user,
                        item_name=self.dist_plan.order.order_name,
                        item_type='Finished Goods',
                        current_stock=0,
                        unit=self.unit,
                        prod_plan=self.prod_plan
                    )
                inv_item.save()
            elif self.output_type == 'Made-to-Stock' and self.dist_plan.inv_item:
                inv_item = self.dist_plan.inv_item

            if inv_item is not None:
                Inv_item_batches.objects.create(
                    inv_item=inv_item,
                    batch_number=self.batch_number,
                    quantity=self.output_qty,
                    expiry_date=self.expiry_date,
                    new_price=unit_cost,
                    prod_plan=self.prod_plan
                )

            from .functions import update_all_related_batch_prices
            updated_count = update_all_related_batch_prices(self.prod_plan, unit_cost)
            print(f"Updated {updated_count} batches with new unit cost: {unit_cost}")

        if self.dist_plan:
            total_output_qty = prod_output.objects.filter(dist_plan=self.dist_plan).aggregate(Sum('output_qty'))['output_qty__sum'] or 0
            dist_plan_qty = self.dist_plan.qty if self.dist_plan else 0
            if total_output_qty >= dist_plan_qty:
                prod_output.objects.filter(dist_plan=self.dist_plan).update(output_status='Complete')
                self.dist_plan.status = 'Completed'
                self.dist_plan.save()
            else:
                prod_output.objects.filter(dist_plan=self.dist_plan).update(output_status='Incomplete')
                self.dist_plan.status = 'Pending'
                self.dist_plan.save()
        
        if self.prod_plan:
            from .functions import update_production_and_order_statuses
            new_status = update_production_and_order_statuses(self.prod_plan)
            print(f"Updated {new_status} batches with new unit cost")
        
        # =====================================================================
        # INSTANT MAINTENANCE TRIGGER
        # Check if any usage-based maintenance rules are triggered
        # =====================================================================
        self._check_and_trigger_usage_based_maintenance()

    def _check_and_trigger_usage_based_maintenance(self):
        """
        Check if this output triggers any usage-based maintenance rules.
        Called automatically after each prod_output is saved.
        
        This enables INSTANT maintenance creation when threshold is reached,
        similar to time-based triggers but for production output.
        """
        try:
            from .maintenance_service import MaintenanceAutomationService
            
            # Get the machinery associated with this output's production plan
            if not self.prod_plan:
                return
            
            machinery = None
            
            # Check allocated_machinery first
            if self.prod_plan.allocated_machinery:
                machinery = self.prod_plan.allocated_machinery
            else:
                # Check via assign_resources
                assign_resource = self.prod_plan.assign_resources.first()
                if assign_resource and assign_resource.mach:
                    machinery = assign_resource.mach
            
            if not machinery:
                return
            
            # Find all active output-based rules for this machinery
            output_rules = MaintenanceRule.objects.filter(
                machinery=machinery,
                user=self.user,
                recurrence_type='output',
                is_active=True,
                is_recurring=True,
            )
            
            if not output_rules.exists():
                return
            
            # Check each rule and trigger maintenance if threshold reached
            service = MaintenanceAutomationService(self.user)
            
            for rule in output_rules:
                try:
                    # Generate maintenance if threshold is reached
                    maintenance = service._generate_output_based_maintenance(rule)
                    
                    if maintenance:
                        print(f"✅ Auto-generated maintenance '{maintenance.title}' for {machinery.asset_name}")
                except Exception as rule_error:
                    print(f"Warning: Failed to check maintenance rule {rule.id}: {rule_error}")
                    
        except Exception as e:
            # Don't let maintenance check failure break the output save
            print(f"Warning: Maintenance trigger check failed: {e}")
class Additional_cost(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, null=False, blank=False)
    prod_plan = models.ForeignKey(Production_Plan, on_delete=models.CASCADE, null='Nill', blank=True)
    cost_name = models.CharField(max_length=254, blank=False, null = False)
    cost_qty = models.DecimalField(max_digits=20, decimal_places=2, null=False, blank=False,default=0)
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
    unit = models.CharField(choices=unitchoice, max_length=25, null=True, blank=True)
    cost_value = models.DecimalField(max_digits=20, decimal_places=2, null=False, blank=False,default=0)
    total_value = models.DecimalField(max_digits=20, decimal_places=2, null=False, blank=False,default=0)
    
    def __str__(self):
            return f'{self.cost_name}'
    
    def save(self, *args, **kwargs):
        if self.cost_qty and self.cost_value:
            self.total_value = self.cost_value*self.cost_qty
        super().save(*args, **kwargs)


class ProductionBatchUsage(models.Model):
    prod_plan = models.ForeignKey(Production_Plan, on_delete=models.CASCADE, related_name='batch_usages')
    withdrawal_record = models.ForeignKey(BatchWithdrawalRecord, on_delete=models.CASCADE, related_name='production_usages')
    
    class Meta:
        unique_together = ['prod_plan', 'withdrawal_record']
        verbose_name = "Production Batch Usage"
        verbose_name_plural = "Production Batch Usages"
    
    def __str__(self):
        return f"Usage of {self.withdrawal_record} for {self.prod_plan}"


class Machinery_Product_Mapping(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    prod_master = models.ForeignKey(
        Product_Master,
        on_delete=models.CASCADE,
        related_name='machinery_mappings',
        null=True,
        blank=True,
    )
    inv_item = models.ForeignKey('flow.Inv_Item', on_delete=models.SET_NULL, null=True, blank=True)
    machinery = models.ForeignKey(Machinery, on_delete=models.CASCADE, related_name='product_mappings')
    prod_wf = models.ForeignKey('Production_WF', on_delete=models.CASCADE, null=True, blank=True, 
                                related_name='stage_machinery',
                                help_text="If set, this mapping is specific to this workflow stage")
    
    # Output capacity for this specific machine-product combination
    output_per_hour = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    output_per_day = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    
    # Efficiency tracking
    efficiency_percentage = models.DecimalField(max_digits=5, decimal_places=2, default=100.00, 
                                               help_text="Machine efficiency for this product (0-100%)")
    
    # Time tracking
    setup_time_minutes = models.IntegerField(default=0, help_text="Setup time in minutes")
    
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
    unit = models.CharField(choices=unitchoice, max_length=25, default='No')
    
    is_primary = models.BooleanField(default=True, help_text="Primary machine for this stage/product")
    is_active = models.BooleanField(default=True)
    created = models.DateTimeField(auto_now_add=True)
    updated = models.DateTimeField(auto_now=True)
    
    class Meta:
        constraints = [
            # Legacy PM-based uniqueness: one machine mapping per PM-stage combo.
            models.UniqueConstraint(
                fields=['prod_master', 'machinery', 'prod_wf'],
                condition=models.Q(prod_master__isnull=False),
                name='spout_mpm_uq_prod_master_machine_stage',
            ),
            # Item-first uniqueness: one machine mapping per item-stage combo.
            models.UniqueConstraint(
                fields=['inv_item', 'machinery', 'prod_wf'],
                condition=models.Q(inv_item__isnull=False),
                name='spout_mpm_uq_inv_item_machine_stage',
            ),
            # Safety: at least one parent key must be present.
            models.CheckConstraint(
                condition=models.Q(prod_master__isnull=False) | models.Q(inv_item__isnull=False),
                name='spout_mpm_prod_or_item_required',
            ),
        ]
        verbose_name = "Machinery Product Mapping"
        verbose_name_plural = "Machinery Product Mappings"
    
    def __str__(self):
        if self.prod_wf:
            return f"{self.machinery.asset_name} - {self.prod_master.prod_master_name} (Stage: {self.prod_wf.pwf_step})"
        return f"{self.machinery.asset_name} - {self.prod_master.prod_master_name}"
    
    def get_daily_output(self):
        """
        Get daily output (PRIMARY method)
        Returns output_per_day directly
        """
        if self.output_per_day:
            return self.output_per_day
        elif self.output_per_hour:
            # Fallback: calculate from hourly
            working_hours = self.machinery.working_hours_per_day if hasattr(self.machinery, 'working_hours_per_day') else Decimal('8.00')
            return self.output_per_hour * working_hours
        return Decimal('0')
    
    def get_hourly_output(self):
        """Calculate hourly output based on daily if not set"""
        if self.output_per_hour:
            return self.output_per_hour
        elif self.output_per_day and self.machinery.working_hours_per_day:
            return self.output_per_day / self.machinery.working_hours_per_day
        elif self.output_per_day:
            return self.output_per_day / 8  # Assuming 8-hour workday
        return 0
    
    def calculate_production_days(self, required_quantity):
        """Calculate production days and return a dict of scheduling values."""
        import math
        if not self.output_per_day or self.output_per_day <= 0:
            return {'error': 'No daily output rate defined for this machine-product mapping'}

        quantity = Decimal(str(required_quantity))
        output_per_day = self.output_per_day
        days_needed = quantity / output_per_day

        efficiency_factor = (self.efficiency_percentage or Decimal('100')) / Decimal('100')
        if efficiency_factor > 0:
            efficiency_adjusted_days = days_needed / efficiency_factor
        else:
            efficiency_adjusted_days = days_needed

        try:
            working_hours = (
                self.machinery.working_hours_per_day
                if self.machinery_id and self.machinery.working_hours_per_day
                else Decimal('8')
            )
        except Exception:
            working_hours = Decimal('8')

        setup_days = Decimal('0')
        if self.setup_time_minutes and self.setup_time_minutes > 0:
            setup_hours = Decimal(str(self.setup_time_minutes)) / Decimal('60')
            setup_days = setup_hours / working_hours

        total_days = math.ceil(float(efficiency_adjusted_days)) + math.ceil(float(setup_days))

        return {
            'days_needed': days_needed,
            'efficiency_adjusted_days': efficiency_adjusted_days,
            'setup_days': setup_days,
            'total_days': total_days,
            'working_hours_per_day': working_hours,
            'daily_output': output_per_day,
        }


class Machinery_BOM(models.Model):
    """
    Bill of Materials for Machinery - Spare Parts Management
    Stores spare parts, consumables, and durable components for machinery
    """
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, null=False, blank=False)
    machinery = models.ForeignKey(Machinery, on_delete=models.CASCADE, related_name='bom_items')
    
    # Part identification
    part_name = models.CharField(max_length=255, null=False, blank=False, help_text="Name of the spare part")
    part_number = models.CharField(max_length=100, null=True, blank=True, help_text="Manufacturer part number")
    
    # Part classification
    PART_TYPE_CHOICES = (
        ('Consumable', 'Consumable'),
        ('Durable', 'Durable'),
        ('Critical', 'Critical'),
    )
    part_type = models.CharField(max_length=20, choices=PART_TYPE_CHOICES, default='Consumable')
    
    PART_CATEGORY_CHOICES = (
        ('Mechanical', 'Mechanical'),
        ('Electrical', 'Electrical'),
        ('Hydraulic', 'Hydraulic'),
        ('Pneumatic', 'Pneumatic'),
        ('Electronic', 'Electronic'),
        ('Other', 'Other'),
    )
    category = models.CharField(max_length=50, choices=PART_CATEGORY_CHOICES, default='Mechanical')
    
    # Quantity and pricing
    quantity = models.DecimalField(max_digits=10, decimal_places=2, default=1, help_text="Required quantity")
    unit_price = models.DecimalField(max_digits=10, decimal_places=2, default=0, help_text="Unit price (calculated)")
    
    # Inventory tracking
    current_stock = models.DecimalField(max_digits=10, decimal_places=2, default=0, help_text="Current stock level")
    minimum_stock = models.DecimalField(max_digits=10, decimal_places=2, default=0, help_text="Minimum stock level before reorder")
    
    # Lead time and lifecycle
    lead_time_days = models.IntegerField(default=0, help_text="Lead time in days for procurement")
    life_expectancy_days = models.IntegerField(null=True, blank=True, help_text="Expected life in days (for consumables)")
    
    # Optional link to inventory item
    inv_item = models.ForeignKey(
        'flow.Inv_Item', 
        on_delete=models.SET_NULL, 
        null=True, 
        blank=True,
        help_text="Link to inventory item if exists"
    )
    
    # Metadata
    is_active = models.BooleanField(default=True)
    notes = models.TextField(blank=True, null=True, help_text="Additional notes about this part")
    created = models.DateTimeField(auto_now_add=True)
    updated = models.DateTimeField(auto_now=True)
    
    class Meta:
        verbose_name = "Machinery BOM Item"
        verbose_name_plural = "Machinery BOM Items"
        ordering = ['part_name']
        indexes = [
            models.Index(fields=['machinery', 'is_active']),
            models.Index(fields=['part_type', 'category']),
        ]
    
    def __str__(self):
        return f"{self.part_name} - {self.machinery.asset_name}"
    
    @property
    def total_cost(self):
        """Calculate total cost (quantity * unit_price)"""
        return self.quantity * self.unit_price
    
    @property
    def is_low_stock(self):
        """Check if stock is below minimum"""
        return self.current_stock < self.minimum_stock
    
    def calculate_unit_price(self):
        """
        Calculate unit price (cost per unit) for the BOM item - Production optimized
        Priority: buying_price > inv_cost/current_stock > latest batch price > 0
        """
        from decimal import Decimal
        
        if not self.inv_item:
            return Decimal('0.00')
        
        # Priority 1: Use buying_price directly (already per unit cost)
        buying_price = Decimal(str(self.inv_item.buying_price or 0))
        if buying_price > 0:
            return buying_price
        
        # Priority 2: Calculate from total inventory cost divided by current stock
        if self.inv_item.current_stock > 0 and self.inv_item.inv_cost > 0:
            calculated_price = Decimal(str(self.inv_item.inv_cost)) / Decimal(str(self.inv_item.current_stock))
            if calculated_price > 0:
                return calculated_price
        
        # Priority 3: Use the most recent batch price (if available)
        try:
            from flow.models import Inv_item_batches
            latest_batch = Inv_item_batches.objects.filter(
                inv_item=self.inv_item,
                quantity__gt=0
            ).order_by('-id').first()
            
            if latest_batch and latest_batch.new_price:
                return Decimal(str(latest_batch.new_price))
        except Exception:
            # Silently handle import or query errors
            pass
        
        # Fallback: Return 0 if no price can be determined
        return Decimal('0.00')
    
    def save(self, *args, **kwargs):
        """
        Auto-update stock and calculate unit_price from linked inventory item - Production optimized
        """
        if self.inv_item:
            # Always sync current_stock from inventory item
            self.current_stock = self.inv_item.current_stock or 0
            # Calculate unit_price using the dedicated function
            self.unit_price = self.calculate_unit_price()
        
        super().save(*args, **kwargs)

    def is_stage_specific(self):
        """Check if this mapping is for a specific stage"""
        return self.prod_wf is not None
    
    def is_product_level(self):
        """Check if this mapping is at product level (not stage-specific)"""
        return self.prod_wf is None


class MaintenanceRule(models.Model):
    """
    Automated maintenance rule templates - Production level optimized
    Defines recurring maintenance patterns that auto-generate MaintenanceRecord entries
    """
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, null=False, blank=False)
    machinery = models.ForeignKey(Machinery, on_delete=models.CASCADE, related_name='maintenance_rules')
    
    # Rule identification
    rule_name = models.CharField(max_length=255, help_text="e.g., 'Quarterly Lubrication', 'Annual Inspection'")
    description = models.TextField(blank=True, null=True)
    
    # Automation settings
    is_active = models.BooleanField(default=True, help_text="If False, rule won't auto-generate maintenance")
    is_recurring = models.BooleanField(default=True, help_text="Whether this rule creates recurring maintenance")
    
    # Recurrence pattern - time-based
    recurrence_type = models.CharField(
        max_length=20,
        choices=[
            ('days', 'Every X Days'),
            ('weeks', 'Every X Weeks'),
            ('months', 'Every X Months'),
            ('hours', 'Every X Operating Hours'),
            ('output', 'Every X Output Units'),
        ],
        default='months',
        help_text="Type of recurrence interval"
    )
    recurrence_interval = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=3.00,
        help_text="Interval value (e.g., 3.5 for 'every 3.5 months', supports float)"
    )
    
    # Maintenance details (template values)
    maintenance_type = models.CharField(
        max_length=20,
        choices=[
            ('Preventive', 'Preventive'),
            ('Corrective', 'Corrective'),
            ('Inspection', 'Inspection'),
        ],
        default='Preventive'
    )
    estimated_duration_hours = models.DecimalField(
        max_digits=5, 
        decimal_places=2, 
        default=4.00,
        help_text="Estimated maintenance duration in hours"
    )
    estimated_cost = models.DecimalField(
        max_digits=10, 
        decimal_places=2, 
        default=0.00,
        help_text="Estimated maintenance cost"
    )
    
    # Auto-scheduling behavior
    auto_schedule_days_ahead = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=14.00,
        help_text="Time before due date to auto-schedule maintenance. For 'hours' recurrence, this is in hours; otherwise in days (0 = on due date, supports float)"
    )
    
    # Enable usage-based maintenance (in addition to time-based)
    usage_based_enabled = models.BooleanField(
        default=False,
        verbose_name="Enable Usage-Based Trigger",
        help_text="Trigger maintenance based on production quantity (kg/units produced)"
    )
    
    # Usage threshold - when to trigger maintenance
    usage_threshold = models.DecimalField(
        max_digits=12, 
        decimal_places=2, 
        null=True, 
        blank=True,
        verbose_name="Usage Threshold",
        help_text="Trigger maintenance when this production amount is reached"
    )
    
    # Unit of measurement for usage tracking
    USAGE_UNIT_CHOICES = [
        ('kg', 'Kilograms (kg)'),
        ('units', 'Units/Pieces'),
        ('tons', 'Metric Tons'),
        ('liters', 'Liters'),
        ('meters', 'Meters'),
    ]
    usage_unit = models.CharField(
        max_length=20, 
        choices=USAGE_UNIT_CHOICES, 
        default='kg',
        verbose_name="Usage Unit",
        help_text="Unit of measurement for tracking production"
    )
    
    # Track cumulative usage since last maintenance
    usage_since_last_maintenance = models.DecimalField(
        max_digits=12, 
        decimal_places=2, 
        default=0,
        verbose_name="Current Usage",
        help_text="Cumulative production since last maintenance completion"
    )
    
    # Timestamp of last usage sync
    last_usage_sync = models.DateTimeField(
        null=True, 
        blank=True,
        verbose_name="Last Usage Sync",
        help_text="Last time usage was calculated from production data"
    )

    # Metadata
    created = models.DateTimeField(auto_now_add=True)
    updated = models.DateTimeField(auto_now=True)
    last_generated = models.DateTimeField(null=True, blank=True, help_text="Last time this rule generated a maintenance record")
    
    class Meta:
        verbose_name = "Maintenance Rule"
        verbose_name_plural = "Maintenance Rules"
        ordering = ['-created']
        indexes = [
            models.Index(fields=['user', 'machinery', 'is_active']),
            models.Index(fields=['is_active', 'is_recurring']),
        ]
    
    def __str__(self):
        return f"{self.rule_name} - {self.machinery.asset_name}"


class MachineBreakdown(models.Model):
    """
    Machine Breakdown Records - Production Level Implementation
    
    Tracks unplanned machinery failures/breakdowns with full lifecycle:
    - Reported -> Acknowledged -> In Progress -> Resolved
    
    Industry-standard breakdown tracking includes:
    - Root Cause Analysis (RCA) categories
    - Mean Time To Repair (MTTR) tracking
    - Production impact assessment
    - Spare parts consumption tracking
    - Recurring breakdown pattern detection
    """
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, null=False, blank=False)
    machinery = models.ForeignKey(Machinery, on_delete=models.CASCADE, related_name='breakdowns')
    
    # Breakdown identification
    breakdown_id = models.CharField(
        max_length=50,
        unique=True,
        editable=False,
        help_text="Auto-generated unique breakdown reference ID"
    )
    title = models.CharField(max_length=255, help_text="Brief description of the breakdown")
    description = models.TextField(
        blank=True, 
        null=True,
        help_text="Detailed description of the breakdown symptoms and observations"
    )
    
    # Timing information
    reported_at = models.DateTimeField(
        help_text="When the breakdown was first reported/detected"
    )
    acknowledged_at = models.DateTimeField(
        null=True, 
        blank=True,
        help_text="When maintenance team acknowledged the breakdown"
    )
    repair_started_at = models.DateTimeField(
        null=True, 
        blank=True,
        help_text="When repair work actually started"
    )
    resolved_at = models.DateTimeField(
        null=True, 
        blank=True,
        help_text="When the machine was restored to operational status"
    )
    
    # Status tracking
    STATUS_CHOICES = [
        ('Reported', 'Reported'),
        ('Acknowledged', 'Acknowledged'),
        ('In Progress', 'In Progress'),
        ('Resolved', 'Resolved'),
        ('Cancelled', 'Cancelled'),
    ]
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default='Reported'
    )
    
    # Severity/Priority classification (Industry standard)
    SEVERITY_CHOICES = [
        ('Critical', 'Critical - Complete production stoppage'),
        ('High', 'High - Major production impact'),
        ('Medium', 'Medium - Partial production impact'),
        ('Low', 'Low - Minor/no production impact'),
    ]
    severity = models.CharField(
        max_length=20,
        choices=SEVERITY_CHOICES,
        default='Medium',
        help_text="Impact severity on production"
    )
    
    # Root Cause Analysis (RCA) - Industry standard categories
    ROOT_CAUSE_CHOICES = [
        ('Mechanical Failure', 'Mechanical Failure'),
        ('Electrical Failure', 'Electrical Failure'),
        ('Hydraulic/Pneumatic', 'Hydraulic/Pneumatic Failure'),
        ('Software/PLC', 'Software/PLC Error'),
        ('Sensor/Instrumentation', 'Sensor/Instrumentation Failure'),
        ('Wear and Tear', 'Normal Wear and Tear'),
        ('Operator Error', 'Operator Error'),
        ('Raw Material Issue', 'Raw Material Issue'),
        ('External Factor', 'External Factor (Power, Environment)'),
        ('Lubrication', 'Lubrication Failure'),
        ('Overheating', 'Overheating'),
        ('Vibration/Alignment', 'Vibration/Alignment Issue'),
        ('Contamination', 'Contamination/Foreign Object'),
        ('Unknown', 'Unknown/Under Investigation'),
        ('Other', 'Other'),
    ]
    root_cause = models.CharField(
        max_length=50,
        choices=ROOT_CAUSE_CHOICES,
        default='Unknown',
        help_text="Primary root cause category"
    )
    root_cause_details = models.TextField(
        blank=True,
        null=True,
        help_text="Detailed root cause analysis findings"
    )
    
    # Breakdown type classification
    BREAKDOWN_TYPE_CHOICES = [
        ('Unplanned', 'Unplanned Breakdown'),
        ('Recurrent', 'Recurrent/Chronic Issue'),
        ('Quality', 'Quality-related Stoppage'),
        ('Safety', 'Safety-related Stoppage'),
    ]
    breakdown_type = models.CharField(
        max_length=20,
        choices=BREAKDOWN_TYPE_CHOICES,
        default='Unplanned'
    )
    
    # Affected component (for component-level tracking)
    affected_component = models.CharField(
        max_length=255,
        blank=True,
        null=True,
        help_text="Specific component/part that failed (e.g., 'Spindle bearing', 'Motor drive')"
    )
    
    # Financial impact
    repair_cost = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0.00,
        help_text="Total repair cost including labor and parts"
    )
    parts_cost = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0.00,
        help_text="Cost of spare parts used"
    )
    labor_cost = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0.00,
        help_text="Labor cost for repairs"
    )
    production_loss_estimate = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0.00,
        help_text="Estimated production value lost during downtime"
    )
    
    # Production impact
    units_lost = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0.00,
        help_text="Estimated units of production lost"
    )
    affected_orders = models.ManyToManyField(
        'Production_Plan',
        blank=True,
        related_name='related_breakdowns',
        help_text="Production orders affected by this breakdown"
    )
    
    # Resolution details
    resolution_summary = models.TextField(
        blank=True,
        null=True,
        help_text="Summary of repair actions taken"
    )
    parts_replaced = models.JSONField(
        blank=True,
        null=True,
        help_text="List of parts replaced: [{'part_name': 'x', 'quantity': 1, 'cost': 100}]"
    )
    
    # Personnel
    reported_by = models.CharField(
        max_length=255,
        blank=True,
        null=True,
        help_text="Name of person who reported the breakdown"
    )
    technician_assigned = models.CharField(
        max_length=255,
        blank=True,
        null=True,
        help_text="Technician/team assigned to repair"
    )
    
    # Preventive action
    preventive_action = models.TextField(
        blank=True,
        null=True,
        help_text="Recommended preventive measures to avoid recurrence"
    )
    follow_up_required = models.BooleanField(
        default=False,
        help_text="Flag if follow-up inspection/action is needed"
    )
    follow_up_date = models.DateField(
        null=True,
        blank=True,
        help_text="Scheduled follow-up date"
    )
    
    # Metadata
    created = models.DateTimeField(auto_now_add=True)
    updated = models.DateTimeField(auto_now=True)
    
    class Meta:
        verbose_name = "Machine Breakdown"
        verbose_name_plural = "Machine Breakdowns"
        ordering = ['-reported_at', '-created']
        indexes = [
            models.Index(fields=['user', 'machinery', 'status']),
            models.Index(fields=['reported_at', 'status']),
            models.Index(fields=['severity', 'status']),
            models.Index(fields=['root_cause', 'machinery']),
            models.Index(fields=['breakdown_id']),
        ]
    
    def __str__(self):
        return f"{self.breakdown_id} - {self.machinery.asset_name} ({self.status})"
    
    def save(self, *args, **kwargs):
        """Auto-generate breakdown_id and calculate costs"""
        if not self.breakdown_id:
            self.breakdown_id = self._generate_breakdown_id()
        
        # Auto-calculate total repair cost
        self.repair_cost = (self.parts_cost or 0) + (self.labor_cost or 0)
        
        super().save(*args, **kwargs)
    
    def _generate_breakdown_id(self):
        """Generate unique breakdown ID: BD-YYYYMM-XXXXX"""
        from django.utils import timezone
        import random
        import string
        
        prefix = "BD"
        date_part = timezone.now().strftime("%Y%m")
        
        while True:
            random_part = ''.join(random.choices(string.digits, k=5))
            breakdown_id = f"{prefix}-{date_part}-{random_part}"
            if not MachineBreakdown.objects.filter(breakdown_id=breakdown_id).exists():
                return breakdown_id
    
    @property
    def downtime_hours(self):
        """Calculate total downtime in hours"""
        if self.resolved_at and self.reported_at:
            delta = self.resolved_at - self.reported_at
            return round(delta.total_seconds() / 3600, 2)
        elif self.reported_at:
            from django.utils import timezone
            delta = timezone.now() - self.reported_at
            return round(delta.total_seconds() / 3600, 2)
        return 0
    
    @property
    def mttr_hours(self):
        """
        Mean Time To Repair (MTTR) - Industry KPI
        Time from repair start to resolution
        """
        if self.resolved_at and self.repair_started_at:
            delta = self.resolved_at - self.repair_started_at
            return round(delta.total_seconds() / 3600, 2)
        return None
    
    @property
    def response_time_hours(self):
        """Time from report to acknowledgement - Industry KPI"""
        if self.acknowledged_at and self.reported_at:
            delta = self.acknowledged_at - self.reported_at
            return round(delta.total_seconds() / 3600, 2)
        return None
    
    @property
    def total_cost(self):
        """Total financial impact"""
        return (self.repair_cost or 0) + (self.production_loss_estimate or 0)
    
    @property
    def is_active(self):
        """Check if breakdown is still active (not resolved/cancelled)"""
        return self.status not in ['Resolved', 'Cancelled']
    
    @classmethod
    def get_machinery_breakdown_stats(cls, machinery, user, days=365):
        """Get breakdown statistics for a machinery asset"""
        from django.utils import timezone
        from django.db.models import Sum, Avg, Count
        from datetime import timedelta
        
        cutoff_date = timezone.now() - timedelta(days=days)
        
        breakdowns = cls.objects.filter(
            machinery=machinery,
            user=user,
            reported_at__gte=cutoff_date
        )
        
        stats = breakdowns.aggregate(
            total_count=Count('id'),
            total_downtime=Sum('id'),  # Will calculate separately
            total_repair_cost=Sum('repair_cost'),
            total_parts_cost=Sum('parts_cost'),
            total_labor_cost=Sum('labor_cost'),
            total_production_loss=Sum('production_loss_estimate'),
            avg_repair_cost=Avg('repair_cost'),
        )
        
        # Calculate actual downtime
        resolved_breakdowns = breakdowns.filter(status='Resolved')
        total_downtime = 0
        for bd in resolved_breakdowns:
            if bd.downtime_hours:
                total_downtime += bd.downtime_hours
        
        # Count by severity
        severity_counts = dict(breakdowns.values_list('severity').annotate(count=Count('id')))
        
        # Count by root cause
        root_cause_counts = dict(
            breakdowns.values_list('root_cause').annotate(count=Count('id'))
        )
        
        return {
            'total_breakdowns': stats['total_count'] or 0,
            'total_downtime_hours': round(total_downtime, 2),
            'total_repair_cost': stats['total_repair_cost'] or 0,
            'total_parts_cost': stats['total_parts_cost'] or 0,
            'total_labor_cost': stats['total_labor_cost'] or 0,
            'total_production_loss': stats['total_production_loss'] or 0,
            'avg_repair_cost': round(stats['avg_repair_cost'] or 0, 2),
            'severity_counts': severity_counts,
            'root_cause_counts': root_cause_counts,
            'active_breakdowns': breakdowns.filter(status__in=['Reported', 'Acknowledged', 'In Progress']).count(),
        }


class MaintenanceRecord(models.Model):
    """
    Actual maintenance records - Production level optimized
    Can be manually created or auto-generated from MaintenanceRule
    """
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, null=False, blank=False)
    machinery = models.ForeignKey(Machinery, on_delete=models.CASCADE, related_name='maintenance_records')
    
    # Link to rule if auto-generated
    rule = models.ForeignKey(
        MaintenanceRule, 
        on_delete=models.SET_NULL, 
        null=True, 
        blank=True,
        related_name='generated_records',
        help_text="Maintenance rule that generated this record (if applicable)"
    )
    
    # Maintenance details
    title = models.CharField(max_length=255, help_text="Maintenance task title")
    description = models.TextField(blank=True, null=True)
    maintenance_type = models.CharField(
        max_length=20,
        choices=[
            ('Preventive', 'Preventive'),
            ('Corrective', 'Corrective'),
            ('Inspection', 'Inspection'),
        ],
        default='Preventive'
    )
    
    # Scheduling
    scheduled_date = models.DateField(help_text="When maintenance is scheduled")
    estimated_duration_hours = models.DecimalField(
        max_digits=5, 
        decimal_places=2, 
        null=True, 
        blank=True,
        default=4.00,
        help_text="Estimated maintenance duration in hours"
    )
    estimated_cost = models.DecimalField(
        max_digits=10, 
        decimal_places=2, 
        null=True, 
        blank=True,
        default=0.00,
        help_text="Estimated maintenance cost"
    )
    status = models.CharField(
        max_length=20,
        choices=[
            ('Scheduled', 'Scheduled'),
            ('In Progress', 'In Progress'),
            ('Completed', 'Completed'),
            ('Cancelled', 'Cancelled'),
            ('Overdue', 'Overdue'),
        ],
        default='Scheduled'
    )
    
    # Completion details (filled when completed)
    # Date is kept for reporting; completed_at provides precise timestamp
    completed_date = models.DateField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True, db_index=True)
    actual_duration_hours = models.DecimalField(
        max_digits=5, 
        decimal_places=2, 
        null=True, 
        blank=True,
        help_text="Actual maintenance duration"
    )
    actual_cost = models.DecimalField(
        max_digits=10, 
        decimal_places=2, 
        null=True, 
        blank=True,
        help_text="Actual maintenance cost"
    )
    technician_name = models.CharField(max_length=255, blank=True, null=True)
    notes = models.TextField(blank=True, null=True, help_text="Post-maintenance notes")
    
    # Metadata
    is_auto_generated = models.BooleanField(
        default=False,
        help_text="True if generated automatically from a rule"
    )
    created = models.DateTimeField(auto_now_add=True)
    updated = models.DateTimeField(auto_now=True)
    
    class Meta:
        verbose_name = "Maintenance Record"
        verbose_name_plural = "Maintenance Records"
        ordering = ['-scheduled_date', '-created']
        indexes = [
            models.Index(fields=['user', 'machinery', 'status']),
            models.Index(fields=['scheduled_date', 'status']),
            models.Index(fields=['status', 'is_auto_generated']),
        ]
    
    def __str__(self):
        return f"{self.title} - {self.machinery.asset_name} ({self.scheduled_date})"
    
    @property
    def is_overdue(self):
        """Check if scheduled maintenance is overdue"""
        if self.status in ['Completed', 'Cancelled']:
            return False
        from django.utils import timezone
        return self.scheduled_date < timezone.now().date()
    
    def save(self, *args, **kwargs):
        """Auto-update status to Overdue if past scheduled date"""
        if self.status not in ['Completed', 'Cancelled']:
            from django.utils import timezone
            if self.scheduled_date < timezone.now().date():
                self.status = 'Overdue'
        super().save(*args, **kwargs)


class AgentDecisionLog(models.Model):
    """
    Immutable audit trail for every Production Agent and Procurement Agent run.
    Both agents write here. Single source of truth for all AI decisions in the system.
    """

    AGENT_CHOICES = [
        ('production',   'Production Agent'),
        ('procurement',  'Procurement Agent'),
    ]
    STATUS_CHOICES = [
        ('running',          'Running'),
        ('completed',        'Completed'),
        ('failed',           'Failed'),
        ('pending_approval', 'Pending User Approval'),
    ]

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='agent_decision_logs'
    )
    agent = models.CharField(max_length=20, choices=AGENT_CHOICES)

    # Linked order — null for proactive procurement scans (no specific order)
    order = models.ForeignKey(
        'flow.Orders',
        on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name='agent_logs'
    )

    # What triggered this run
    trigger = models.CharField(
        max_length=100,
        help_text='e.g. order_created, low_stock_scan, manual_scan, stock_received'
    )

    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default='running'
    )

    # One-line outcome shown inline on the order detail page
    summary = models.TextField(blank=True)

    # Full Claude chain-of-thought — every reasoning step
    reasoning = models.TextField(blank=True)

    # Ordered list of tool calls: [{tool, input, output, timestamp_ms}, ...]
    tool_calls = models.JSONField(default=list)

    # Structured decision output: {procurement:[...], scheduling:{...}, sfg_decisions:[...]}
    decisions = models.JSONField(default=dict)

    # Snapshot of order state + stock state at the exact time of this run
    input_snapshot = models.JSONField(default=dict)

    created = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created']
        indexes = [
            models.Index(fields=['user', 'agent', 'status']),
            models.Index(fields=['order']),
        ]
        verbose_name = 'Agent Decision Log'
        verbose_name_plural = 'Agent Decision Logs'

    def __str__(self):
        return f'[{self.get_agent_display()}] {self.trigger} — {self.status} ({self.created:%Y-%m-%d %H:%M})'

    def mark_completed(self, summary='', decisions=None):
        """Convenience method to close a log entry."""
        from django.utils import timezone
        self.status = 'completed'
        self.summary = summary
        if decisions:
            self.decisions = decisions
        self.completed_at = timezone.now()
        self.save(update_fields=['status', 'summary', 'decisions', 'completed_at'])

    def mark_failed(self, error_message):
        """Mark run as failed with error detail."""
        from django.utils import timezone
        self.status = 'failed'
        self.summary = f'Failed: {error_message}'
        self.completed_at = timezone.now()
        self.save(update_fields=['status', 'summary', 'completed_at'])

    def append_tool_call(self, tool_name, tool_input, tool_output):
        """Append a tool call record to the log."""
        import time
        self.tool_calls.append({
            'tool': tool_name,
            'input': tool_input,
            'output': tool_output,
            'timestamp_ms': int(time.time() * 1000),
        })
        self.save(update_fields=['tool_calls'])
