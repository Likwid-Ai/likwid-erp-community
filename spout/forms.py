from django.core.files.base import File
from django.db.models.base import Model 
from django.forms import ModelForm
from django.forms.utils import ErrorList
from django import forms
from .models import Production_WF, Production_Employees, Machinery,Production_Plan, Bill_of_materials, Assign_Resources, Dist_plan, prod_output, Planning_WF, Additional_cost, Quality_Master, Quality_parameter, Machinery_Product_Mapping, Machinery_BOM, MaintenanceRecord, MaintenanceRule, MachineBreakdown
from flow.models import Product_Master, Product_Category, Inv_Item, Orders

#FORMS

#Add Production Workflow Form

class PWF_Stageform(forms.ModelForm):
    class Meta:
        model = Production_WF
        fields = {'inv_item', 'pwf_step', 'pwf_step_number', 'tat', 'tat_choice', 'quality_metric' }

    def __init__(self, *args, **kwargs):
        user = kwargs.pop('user', None)
        super(PWF_Stageform, self).__init__(*args, **kwargs)
        if user:
            self.fields['inv_item'].queryset = Inv_Item.objects.filter(user=user)
            self.fields['quality_metric'].queryset = Quality_parameter.objects.filter(user=user)



class Assign_PWFform(forms.Form):
    existing_master = forms.ModelChoiceField(
        queryset=Product_Master.objects.filter(workflow__isnull=False).distinct(),
        label="Select Existing Product Master"
    )
    def __init__(self, *args, **kwargs):
        user = kwargs.pop('user', None)
        super(Assign_PWFform, self).__init__(*args, **kwargs)
        if user:
            self.fields['existing_master'].queryset = Product_Master.objects.filter(
                user=user,
                workflow__isnull=False
            ).distinct()

class Machine_form(forms.ModelForm):
    class Meta:
        model = Machinery
        fields = {'prod_cat', 'asset_name', 'is_pool', 'total_machines_in_pool', 'capacity_per_machine', 'unit'}
        widgets = {
            'prod_cat': forms.Select(attrs={'class': 'form-control form-control-solid'}),
            'asset_name': forms.TextInput(attrs={'class': 'form-control form-control-solid', 'placeholder': ''}),
            'is_pool': forms.CheckboxInput(attrs={'class': 'form-check-input form-check-input-solid'}),
            'total_machines_in_pool': forms.NumberInput(attrs={'class': 'form-control form-control-solid', 'placeholder': ''}),
            'capacity_per_machine': forms.NumberInput(attrs={'class': 'form-control form-control-solid', 'placeholder': '', 'step': '0.01'}),
            'unit': forms.Select(attrs={'class': 'form-control form-control-solid'}),
        }
    
    def __init__(self, *args, **kwargs):
        user = kwargs.pop('user', None)
        super(Machine_form, self).__init__(*args, **kwargs)
        if user:
            self.fields['prod_cat'].queryset = Product_Category.objects.filter(user=user)
            self.fields['prod_cat'].empty_label = "----------"
            self.fields['unit'].empty_label = "----------"
        
        # Make pool-related fields optional
        self.fields['is_pool'].required = False
        self.fields['total_machines_in_pool'].required = False
        self.fields['capacity_per_machine'].required = False
        
        # Set default values for pool fields
        if not self.instance.pk:  # Only for new instances
            self.fields['total_machines_in_pool'].initial = 1
            self.fields['is_pool'].initial = False


class Pemp_form(forms.ModelForm):
    class Meta:
        model = Production_Employees
        fields = {'emp_name', 'daily_working_hours', 'salary'}


class Job_form(forms.ModelForm):
    class Meta:
        model = Production_Plan
        fields = {'inv_item', 'capacity', 'unit', 'date', 'bom_cal', 'prod_type'}
        widgets = {
            'inv_item': forms.Select(attrs={
                'class': 'form-select form-select-solid',
                'data-control': 'select2',
                'data-placeholder': 'Select item',
            }),
            'capacity': forms.NumberInput(attrs={
                'class': 'form-control form-control-solid',
                'step': '0.0001',
                'min': '0',
            }),
            'unit': forms.Select(attrs={
                'class': 'form-select form-select-solid',
                'data-control': 'select2',
                'data-placeholder': 'Select unit',
            }),
            'date': forms.DateInput(attrs={'class': 'form-control form-control-solid', 'type': 'date'}),
            'bom_cal': forms.Select(attrs={'class': 'form-select form-select-solid'}),
            'prod_type': forms.Select(attrs={'class': 'form-select form-select-solid'}),
        }

    def __init__(self, *args, **kwargs):
        user = kwargs.pop('user', None)
        super(Job_form, self).__init__(*args, **kwargs)
        if user:
            self.fields['inv_item'].queryset = Inv_Item.objects.filter(user=user).order_by('item_name')
        self.fields['inv_item'].label = 'Select Item'
        self.fields['inv_item'].empty_label = '----------'
        self.fields['prod_type'].label = 'Select Job Type'
        self.fields['bom_cal'].label = 'Plan Method'
        self.fields['capacity'].label = 'Capacity or Output'
        self.fields['date'].label = 'Date of Production'
        self.fields['unit'].label = 'Units of Production'
        self.fields['unit'].required = False


class BOM_form(forms.ModelForm):
    class Meta:
        model = Bill_of_materials
        fields = {'inv_item', 'req_quantity'}
    
    def __init__(self, *args, **kwargs):
        user = kwargs.pop('user', None)
        super(BOM_form, self).__init__(*args, **kwargs)
        if user:
            self.fields['inv_item'].queryset = Inv_Item.objects.filter(user=user)


class MachineryBOMForm(forms.ModelForm):
    """Form for adding Machinery BOM items - Inventory (machinery parts only), quantity."""
    class Meta:
        model = Machinery_BOM
        fields = ['inv_item', 'quantity']
        widgets = {
            'inv_item': forms.Select(attrs={
                'class': 'form-select form-select-solid',
                'data-control': 'select2',
                'data-placeholder': 'Select inventory item',
                'data-allow-clear': 'true'
            }),
            'quantity': forms.NumberInput(attrs={
                'class': 'form-control form-control-solid',
                'step': '0.0001',
                'min': '0',
                'placeholder': 'Enter required quantity'
            }),
        }

    def __init__(self, *args, **kwargs):
        user = kwargs.pop('user', None)
        super(MachineryBOMForm, self).__init__(*args, **kwargs)
        if user:
            self.fields['inv_item'].queryset = Inv_Item.objects.filter(
                user=user, item_type='Machinery Parts'
            ).order_by('item_name')
            self.fields['inv_item'].required = True
            self.fields['inv_item'].empty_label = "Select inventory item..."
        self.fields['quantity'].required = True


class AssignResourcesForm(forms.ModelForm):
    mach = forms.ModelMultipleChoiceField(
        queryset=Machinery.objects.none(),
        widget=forms.CheckboxSelectMultiple, 
        required=False
    )
    emp = forms.ModelMultipleChoiceField(
        queryset=Production_Employees.objects.none(),
        widget=forms.CheckboxSelectMultiple, 
        required=False
    )
    class Meta:
        model = Assign_Resources
        fields = ['mach', 'emp']

    def __init__(self, *args, **kwargs):
        user = kwargs.pop('user', None)
        super(AssignResourcesForm, self).__init__(*args, **kwargs)

        if user:
            self.fields['mach'].queryset = Machinery.objects.filter(user=user)
            self.fields['emp'].queryset = Production_Employees.objects.filter(user=user)


class Dist_prodform(forms.ModelForm):
    class Meta:
        model = Dist_plan
        fields = {'order', 'qty', 'unit'}

    def __init__(self, *args, **kwargs):
        user = kwargs.pop('user', None)
        prod_plan = kwargs.pop('prod_plan', None)
        super(Dist_prodform, self).__init__(*args, **kwargs)
        if user and prod_plan:
            prod_master = prod_plan.prod_master
            self.fields['order'].queryset = Orders.objects.filter(
                user=user, 
                prod_master=prod_master,
                del_status='Pending',
            )
        elif user:
            self.fields['order'].queryset = Orders.objects.filter(user=user)

class Item_prodform(forms.ModelForm):
    class Meta:
        model = Dist_plan
        fields = {'inv_item', 'qty', 'unit'}

    def __init__(self, *args, **kwargs):
        user = kwargs.pop('user', None)
        super(Item_prodform, self).__init__(*args, **kwargs)
        if user:
            self.fields['inv_item'].queryset = Inv_Item.objects.filter(
                user=user,
                item_type__in=['Finished Goods', 'Semi-Finished Goods']
            )


class Output_form(forms.ModelForm):
    class Meta:
        model = prod_output
        fields = {'qty', 'unit', 'pack_number', 'output_description', 'batch_number', 'output_type'}
    
    def __init__(self, *args, **kwargs):
        super(Output_form, self).__init__(*args, **kwargs)

        # Make all fields optional in the form layer; the model-level logic
        # will normalise quantities and defaults so that maintenance and
        # costing always see a consistent output quantity.
        for field in self.fields:
            self.fields[field].required = False

        # Sensible defaults to reduce operator effort and avoid zero-quantity surprises
        self.fields['batch_number'].required = False
        self.fields['output_description'].required = False

        # If pack_number is present but empty, treat it as "1" on the UI so
        # that entering only qty still results in a non-zero output_qty.
        if 'pack_number' in self.fields:
            self.fields['pack_number'].initial = 1

        self.fields['output_type'].widget.attrs.update({
            'class': 'form-control output-type-selector',
            'onchange': 'toggleFields()'
        })
    



class Start_form(forms.ModelForm):
    class Meta:
        model = Planning_WF
        fields = ['start_time']

    def clean_start_time(self):
        data = self.cleaned_data.get('start_time')
        if data == '':
            return None  # Treat empty string as None
        return data

class End_form(forms.ModelForm):
    class Meta:
        model = Planning_WF
        fields = ['end_time']


class Cost_form(forms.ModelForm):
    class Meta:
        model = Additional_cost
        fields = {'cost_name', 'cost_qty', 'unit', 'cost_value'}


class Param_form(forms.ModelForm):
    class Meta:
        model = Quality_parameter
        fields = {'p_name', 'floor', 'ciel', 'rule', 'p_unit', 'instruction'}


class Quality_master_map_form(forms.ModelForm):
    class Meta:
        model = Quality_Master
        fields = {'parameter', 'prod_stage'}

    def __init__(self, *args, **kwargs):
        prod_master = kwargs.pop('prod_master', None)
        user = kwargs.pop('user', None)
        super(Quality_master_map_form, self).__init__(*args, **kwargs)
        if user and prod_master:
            self.fields['parameter'].queryset = Quality_parameter.objects.filter(user=user)
            self.fields['prod_stage'].queryset = Production_WF.objects.filter(user=user, prod_master=prod_master)



class MachineryProductMappingForm(forms.ModelForm):
    class Meta:
        model = Machinery_Product_Mapping
        fields = {
            'machinery',  
            'output_per_day', 
            'efficiency_percentage', 
            'setup_time_minutes', 
            'unit',
            'is_primary'
        }
    
    def __init__(self, *args, **kwargs):
        user = kwargs.pop('user', None)
        prod_master = kwargs.pop('prod_master', None)
        super(MachineryProductMappingForm, self).__init__(*args, **kwargs)
        
        if user:
            # Filter machinery by user
            self.fields['machinery'].queryset = Machinery.objects.filter(user=user)
            
            # If we have a product master, we can further filter by product category
            if prod_master:
                self.fields['machinery'].queryset = self.fields['machinery'].queryset.filter(
                    prod_cat=prod_master.prod_cat
                )
        
        # Make some fields optional
        self.fields['output_per_day'].required = False
        self.fields['efficiency_percentage'].required = False
        self.fields['setup_time_minutes'].required = False
        self.fields['is_primary'].required = False



class PWF_Stage_With_Machinery_Form(forms.ModelForm):
    """
    Combined form: Workflow stage + Machinery selection with output details
    """
    # Machinery selection with Select2 widget
    machinery = forms.ModelMultipleChoiceField(
        queryset=Machinery.objects.none(),
        widget=forms.SelectMultiple(attrs={
            'class': 'form-select form-select-solid',
            'data-control': 'select2',
            'data-placeholder': 'Select machinery...',
            'data-allow-clear': 'true'
        }),
        required=False,
        label="Select Machinery"
    )
    
    # Output details (applied to all selected machinery)
    output_per_hour = forms.DecimalField(
        max_digits=10,
        decimal_places=2,
        required=False,
        widget=forms.NumberInput(attrs={
            'placeholder': '0.00',
            'class': 'form-control form-control-sm form-control-solid'
        }),
        label="Output per Hour"
    )
    
    output_per_day = forms.DecimalField(
        max_digits=10,
        decimal_places=2,
        required=False,
        widget=forms.NumberInput(attrs={
            'placeholder': '0.00',
            'class': 'form-control form-control-sm form-control-solid'
        }),
        label="Output per Day"
    )
    
    efficiency_percentage = forms.DecimalField(
        max_digits=5,
        decimal_places=2,
        required=False,
        initial=100.00,
        widget=forms.NumberInput(attrs={
            'placeholder': '100.00',
            'class': 'form-control form-control-sm form-control-solid'
        }),
        label="Efficiency %"
    )
    
    setup_time_minutes = forms.IntegerField(
        required=False,
        initial=0,
        widget=forms.NumberInput(attrs={
            'placeholder': '0',
            'class': 'form-control form-control-sm form-control-solid'
        }),
        label="Setup Time (min)"
    )
    
    output_unit = forms.CharField(
        max_length=50,
        required=False,
        widget=forms.TextInput(attrs={
            'placeholder': 'Pcs, Kg, Ltr',
            'class': 'form-control form-control-sm form-control-solid'
        }),
        label="Unit"
    )
    
    class Meta:
        model = Production_WF
        fields = ['pwf_step', 'pwf_step_number', 'tat', 'tat_choice', 'quality_metric']
        widgets = {
            'pwf_step': forms.TextInput(attrs={'class': 'form-control form-control-sm'}),
            'pwf_step_number': forms.NumberInput(attrs={'class': 'form-control form-control-sm'}),
            'tat': forms.NumberInput(attrs={'class': 'form-control form-control-sm'}),
            'tat_choice': forms.Select(attrs={'class': 'form-select form-select-sm'}),
            'quality_metric': forms.Select(attrs={'class': 'form-select form-select-sm'}),
        }
    
    def __init__(self, *args, **kwargs):
        user = kwargs.pop('user', None)
        prod_master = kwargs.pop('prod_master', None)
        super(PWF_Stage_With_Machinery_Form, self).__init__(*args, **kwargs)
        
        if user:
            self.fields['quality_metric'].queryset = Quality_parameter.objects.filter(user=user)
            self.fields['quality_metric'].empty_label = "Select..."
            
            # Filter machinery by product category
            if prod_master:
                self.fields['machinery'].queryset = Machinery.objects.filter(
                    user=user,
                    prod_cat=prod_master.prod_cat
                ).order_by('asset_name')
            else:
                self.fields['machinery'].queryset = Machinery.objects.filter(
                    user=user
                ).order_by('asset_name')


class MaintenanceRecordForm(forms.ModelForm):
    """Form for scheduling manual maintenance"""
    class Meta:
        model = MaintenanceRecord
        fields = [
            'title', 'description', 'maintenance_type', 
            'scheduled_date', 'estimated_duration_hours', 'estimated_cost'
        ]
        widgets = {
            'title': forms.TextInput(attrs={
                'class': 'form-control form-control-solid',
                'placeholder': 'e.g., Quarterly Lubrication'
            }),
            'description': forms.Textarea(attrs={
                'class': 'form-control form-control-solid',
                'rows': 3,
                'placeholder': 'Describe the maintenance task...'
            }),
            'maintenance_type': forms.Select(attrs={
                'class': 'form-select form-select-solid'
            }),
            'scheduled_date': forms.DateInput(attrs={
                'class': 'form-control form-control-solid',
                'type': 'date'
            }),
            'estimated_duration_hours': forms.NumberInput(attrs={
                'class': 'form-control form-control-solid',
                'step': '0.5',
                'min': '0',
                'placeholder': '4.0'
            }),
            'estimated_cost': forms.NumberInput(attrs={
                'class': 'form-control form-control-solid',
                'step': '0.01',
                'min': '0',
                'placeholder': '0.00'
            }),
        }
    
    def __init__(self, *args, **kwargs):
        user = kwargs.pop('user', None)
        machinery = kwargs.pop('machinery', None)
        super(MaintenanceRecordForm, self).__init__(*args, **kwargs)
        
        # Set required fields
        self.fields['title'].required = True
        self.fields['scheduled_date'].required = True
        self.fields['maintenance_type'].required = True


class MaintenanceRuleForm(forms.ModelForm):
    """Form for creating automated maintenance rules"""
    class Meta:
        model = MaintenanceRule
        fields = [
            'rule_name',
            'description',
            'is_recurring',
            'recurrence_type',
            'recurrence_interval',
            'usage_unit',
            'maintenance_type',
            'estimated_duration_hours',
            'estimated_cost',
            'auto_schedule_days_ahead',
        ]
        widgets = {
            'rule_name': forms.TextInput(attrs={
                'class': 'form-control form-control-solid',
                'placeholder': 'e.g., Quarterly Lubrication'
            }),
            'description': forms.Textarea(attrs={
                'class': 'form-control form-control-solid',
                'rows': 3,
                'placeholder': 'Describe the maintenance rule...'
            }),
            'is_recurring': forms.CheckboxInput(attrs={
                'class': 'form-check-input'
            }),
            'recurrence_type': forms.Select(attrs={
                'class': 'form-select form-select-solid'
            }),
            'recurrence_interval': forms.NumberInput(attrs={
                'class': 'form-control form-control-solid',
                'step': '0.1',
                'min': '0.1',
                'placeholder': '3.0'
            }),
            'usage_unit': forms.Select(attrs={
                'class': 'form-select form-select-solid'
            }),
            'maintenance_type': forms.Select(attrs={
                'class': 'form-select form-select-solid'
            }),
            'estimated_duration_hours': forms.NumberInput(attrs={
                'class': 'form-control form-control-solid',
                'step': '0.5',
                'min': '0',
                'placeholder': '4.0'
            }),
            'estimated_cost': forms.NumberInput(attrs={
                'class': 'form-control form-control-solid',
                'step': '0.01',
                'min': '0',
                'placeholder': '0.00'
            }),
            'auto_schedule_days_ahead': forms.NumberInput(attrs={
                'class': 'form-control form-control-solid',
                'step': '0.1',
                'min': '0',
                'placeholder': '14.0'
            }),
        }
    
    def __init__(self, *args, **kwargs):
        user = kwargs.pop('user', None)
        machinery = kwargs.pop('machinery', None)
        super(MaintenanceRuleForm, self).__init__(*args, **kwargs)
        
        self.fields['rule_name'].required = True
        self.fields['recurrence_type'].required = True
        self.fields['recurrence_interval'].required = True
        self.fields['maintenance_type'].required = True
        
        # Auto-populate usage_unit from machinery's unit
        if machinery and machinery.unit:
            # Map machinery unit to usage_unit choices
            unit_mapping = {
                'Kg': 'kg',
                'Grams': 'kg',  # Default to kg, user can change
                'No': 'units',
                'Mtr': 'meters',
                'Ltr': 'liters',
                'Tonne': 'tons',
                'Metric Tonne': 'tons',
                'Quintal': 'kg',  # Default to kg
            }
            default_unit = unit_mapping.get(machinery.unit, 'kg')
            self.fields['usage_unit'].initial = default_unit
            
            # Also set helpful placeholder text
            self.fields['recurrence_interval'].widget.attrs['placeholder'] = f'e.g., {machinery.daily_capacity or 10000}'

    def clean(self):
        """
        Additional validation for output-based recurrence.
        For recurrence_type == 'output', the interval represents the
        production quantity threshold (e.g. 10000) and a usage_unit is required.
        """
        cleaned_data = super().clean()
        recurrence_type = cleaned_data.get('recurrence_type')
        recurrence_interval = cleaned_data.get('recurrence_interval')
        usage_unit = cleaned_data.get('usage_unit')

        if recurrence_type == 'output':
            if recurrence_interval is None or float(recurrence_interval) <= 0:
                self.add_error(
                    'recurrence_interval',
                    'Please enter a positive output threshold (e.g., 10000).'
                )
            if not usage_unit:
                self.add_error(
                    'usage_unit',
                    'Please select an output unit for usage-based maintenance.'
                )

        return cleaned_data


class CompleteMaintenanceForm(forms.ModelForm):
    """Form for marking maintenance as completed - Production level"""
    class Meta:
        model = MaintenanceRecord
        fields = [
            'completed_date', 'actual_duration_hours', 
            'actual_cost', 'technician_name', 'notes'
        ]
        widgets = {
            'completed_date': forms.DateInput(attrs={
                'class': 'form-control form-control-solid',
                'type': 'date'
            }),
            'actual_duration_hours': forms.NumberInput(attrs={
                'class': 'form-control form-control-solid',
                'step': '0.5',
                'min': '0',
                'placeholder': 'Enter actual duration in hours'
            }),
            'actual_cost': forms.NumberInput(attrs={
                'class': 'form-control form-control-solid',
                'step': '0.01',
                'min': '0',
                'placeholder': 'Enter actual cost'
            }),
            'technician_name': forms.TextInput(attrs={
                'class': 'form-control form-control-solid',
                'placeholder': 'Enter technician name'
            }),
            'notes': forms.Textarea(attrs={
                'class': 'form-control form-control-solid',
                'rows': 4,
                'placeholder': 'Enter any notes about the maintenance work performed...'
            }),
        }
    
    def __init__(self, *args, **kwargs):
        super(CompleteMaintenanceForm, self).__init__(*args, **kwargs)
        # Make all fields optional for flexibility
        self.fields['completed_date'].required = False
        self.fields['actual_duration_hours'].required = False
        self.fields['actual_cost'].required = False
        self.fields['technician_name'].required = False
        self.fields['notes'].required = False


# =============================================================================
# MACHINE BREAKDOWN FORMS - Production Level Implementation
# =============================================================================

class RecordBreakdownForm(forms.ModelForm):
    """
    Form for recording a new machine breakdown - Production level
    
    Industry-standard breakdown recording includes:
    - Immediate capture of failure details
    - Severity classification for prioritization
    - Initial root cause hypothesis
    """
    class Meta:
        model = MachineBreakdown
        fields = [
            'title', 'description', 'reported_at', 'severity',
            'breakdown_type', 'root_cause', 'affected_component',
            'reported_by', 'units_lost', 'production_loss_estimate'
        ]
        widgets = {
            'title': forms.TextInput(attrs={
                'class': 'form-control form-control-solid',
                'placeholder': 'Brief description (e.g., Motor bearing failure)',
                'required': True
            }),
            'description': forms.Textarea(attrs={
                'class': 'form-control form-control-solid',
                'rows': 4,
                'placeholder': 'Detailed description of breakdown symptoms, observations, and circumstances...'
            }),
            'reported_at': forms.DateTimeInput(attrs={
                'class': 'form-control form-control-solid',
                'type': 'datetime-local'
            }),
            'severity': forms.Select(attrs={
                'class': 'form-select form-select-solid',
                'data-control': 'select2',
                'data-placeholder': 'Select severity level'
            }),
            'breakdown_type': forms.Select(attrs={
                'class': 'form-select form-select-solid',
                'data-control': 'select2'
            }),
            'root_cause': forms.Select(attrs={
                'class': 'form-select form-select-solid',
                'data-control': 'select2',
                'data-placeholder': 'Select initial root cause'
            }),
            'affected_component': forms.TextInput(attrs={
                'class': 'form-control form-control-solid',
                'placeholder': 'e.g., Spindle motor, Hydraulic pump, PLC module'
            }),
            'reported_by': forms.TextInput(attrs={
                'class': 'form-control form-control-solid',
                'placeholder': 'Name of person reporting'
            }),
            'units_lost': forms.NumberInput(attrs={
                'class': 'form-control form-control-solid',
                'step': '0.01',
                'min': '0',
                'placeholder': 'Estimated units lost'
            }),
            'production_loss_estimate': forms.NumberInput(attrs={
                'class': 'form-control form-control-solid',
                'step': '0.01',
                'min': '0',
                'placeholder': 'Estimated production loss value'
            }),
        }
    
    def __init__(self, *args, **kwargs):
        self.user = kwargs.pop('user', None)
        self.machinery = kwargs.pop('machinery', None)
        super(RecordBreakdownForm, self).__init__(*args, **kwargs)
        
        # Required fields
        self.fields['title'].required = True
        self.fields['reported_at'].required = True
        self.fields['severity'].required = True
        
        # Optional fields
        self.fields['description'].required = False
        self.fields['breakdown_type'].required = False
        self.fields['root_cause'].required = False
        self.fields['affected_component'].required = False
        self.fields['reported_by'].required = False
        self.fields['units_lost'].required = False
        self.fields['production_loss_estimate'].required = False


class ResolveBreakdownForm(forms.ModelForm):
    """
    Form for resolving/completing a breakdown record - Production level
    
    Captures all resolution details for:
    - MTTR (Mean Time To Repair) calculation
    - Cost tracking
    - Root cause documentation
    - Preventive action planning
    """
    class Meta:
        model = MachineBreakdown
        fields = [
            'resolved_at', 'root_cause', 'root_cause_details',
            'resolution_summary', 'affected_component',
            'parts_cost', 'labor_cost', 'production_loss_estimate',
            'units_lost', 'technician_assigned',
            'preventive_action', 'follow_up_required', 'follow_up_date'
        ]
        widgets = {
            'resolved_at': forms.DateTimeInput(attrs={
                'class': 'form-control form-control-solid',
                'type': 'datetime-local'
            }),
            'root_cause': forms.Select(attrs={
                'class': 'form-select form-select-solid',
                'data-control': 'select2',
                'data-placeholder': 'Select confirmed root cause'
            }),
            'root_cause_details': forms.Textarea(attrs={
                'class': 'form-control form-control-solid',
                'rows': 3,
                'placeholder': 'Detailed root cause analysis findings...'
            }),
            'resolution_summary': forms.Textarea(attrs={
                'class': 'form-control form-control-solid',
                'rows': 4,
                'placeholder': 'Summary of repair actions taken, parts replaced, adjustments made...'
            }),
            'affected_component': forms.TextInput(attrs={
                'class': 'form-control form-control-solid',
                'placeholder': 'Confirm the affected component'
            }),
            'parts_cost': forms.NumberInput(attrs={
                'class': 'form-control form-control-solid',
                'step': '0.01',
                'min': '0',
                'placeholder': 'Cost of spare parts used'
            }),
            'labor_cost': forms.NumberInput(attrs={
                'class': 'form-control form-control-solid',
                'step': '0.01',
                'min': '0',
                'placeholder': 'Labor cost for repairs'
            }),
            'production_loss_estimate': forms.NumberInput(attrs={
                'class': 'form-control form-control-solid',
                'step': '0.01',
                'min': '0',
                'placeholder': 'Final production loss estimate'
            }),
            'units_lost': forms.NumberInput(attrs={
                'class': 'form-control form-control-solid',
                'step': '0.01',
                'min': '0',
                'placeholder': 'Final units lost count'
            }),
            'technician_assigned': forms.TextInput(attrs={
                'class': 'form-control form-control-solid',
                'placeholder': 'Technician/team who performed repairs'
            }),
            'preventive_action': forms.Textarea(attrs={
                'class': 'form-control form-control-solid',
                'rows': 3,
                'placeholder': 'Recommended preventive measures to avoid recurrence...'
            }),
            'follow_up_required': forms.CheckboxInput(attrs={
                'class': 'form-check-input'
            }),
            'follow_up_date': forms.DateInput(attrs={
                'class': 'form-control form-control-solid',
                'type': 'date'
            }),
        }
    
    def __init__(self, *args, **kwargs):
        super(ResolveBreakdownForm, self).__init__(*args, **kwargs)
        
        # Required for resolution
        self.fields['resolved_at'].required = True
        self.fields['root_cause'].required = True
        self.fields['resolution_summary'].required = True
        
        # Optional fields
        self.fields['root_cause_details'].required = False
        self.fields['affected_component'].required = False
        self.fields['parts_cost'].required = False
        self.fields['labor_cost'].required = False
        self.fields['production_loss_estimate'].required = False
        self.fields['units_lost'].required = False
        self.fields['technician_assigned'].required = False
        self.fields['preventive_action'].required = False
        self.fields['follow_up_required'].required = False
        self.fields['follow_up_date'].required = False


class UpdateBreakdownStatusForm(forms.ModelForm):
    """
    Quick form for updating breakdown status - Production level
    Used for acknowledgement and status transitions
    """
    class Meta:
        model = MachineBreakdown
        fields = ['status', 'technician_assigned']
        widgets = {
            'status': forms.Select(attrs={
                'class': 'form-select form-select-solid'
            }),
            'technician_assigned': forms.TextInput(attrs={
                'class': 'form-control form-control-solid',
                'placeholder': 'Assign technician/team'
            }),
        }
    
    def __init__(self, *args, **kwargs):
        super(UpdateBreakdownStatusForm, self).__init__(*args, **kwargs)
        self.fields['status'].required = True
        self.fields['technician_assigned'].required = False