from .models import Leads, Employees, Assigment, Funnel, Quote_Item, Quotations, Lead_assign_rule, Manufacturer, Products, Notes, Reminders, Jackbot, Webhook, IndiaMartWebhook, TradeIndiaWebhook
from django.core.files.base import File
from django.db.models.base import Model 
from django.forms import ModelForm
from django.forms.utils import ErrorList
from django import forms
from core.validators import allow_only_images_validator
from flow.models import Customer
from sklearn.feature_extraction.text import TfidfVectorizer
import numpy as np
from sklearn.metrics.pairwise import cosine_similarity
from flow.models import Vendors, Product_Category, Customer, Projects, ProjectVariation, ProjectComponent

#FORMS


class Lead_assign_form(forms.ModelForm):
    class Meta: 
        model = Lead_assign_rule
        fields = {'rule'}


class Leadform(forms.ModelForm):
    first_name = forms.CharField(widget = forms.TextInput(), required=True)
    last_name = forms.CharField(widget = forms.TextInput(), required=True)
    company_name = forms.CharField(widget = forms.TextInput(), required=True)
    lead_email = forms.EmailField()
    class Meta:
        model = Leads
        fields = {'first_name', 'last_name', 'company_name', 'lead_email', 'phn_num', 'source', 'requirement', 'city', 'state', 'country'}


class Empform(forms.ModelForm):
    emp_name = forms.CharField(widget = forms.TextInput(), required=True)
    emp_image = forms.ImageField(widget=forms.FileInput(),validators=[allow_only_images_validator], required=False)
    designation = forms.CharField(widget = forms.TextInput(), required=True)
    class Meta:
        model = Employees
        fields = {'emp_name', 'emp_image', 'designation'}


class Asignform(forms.ModelForm):
    class Meta:
        model = Assigment
        fields = {'asignee', 'status'}

    def __init__(self, *args, **kwargs):
        user = kwargs.pop('user', None)
        super(Asignform, self).__init__(*args, **kwargs)
        if user:
            self.fields['asignee'].queryset = Employees.objects.filter(user=user, emp_status='Active')


class Funnelform(forms.ModelForm):
    class Meta:
        model= Funnel
        fields = {'a1_action', 'a1_clientcomm', 'a1_comm', 'a1_feedback'}
        

class Funnelform1(forms.ModelForm):
    class Meta:
        model = Funnel
        fields = {'a2_action', 'a2_clientcomm', 'a2_comm', 'a2_feedback'}

class Funnelform2(forms.ModelForm):
    class Meta:
        model = Funnel
        fields = {'a3_action', 'a3_clientcomm', 'a3_comm', 'a3_feedback'}

class Funnelform3(forms.ModelForm):
    class Meta:
        model = Funnel
        fields = {'a4_action', 'a4_clientcomm', 'a4_comm', 'fov', 'a4_feedback'}


class Quote_form(forms.ModelForm):
    class Meta:
        model = Quotations
        fields = {'customer', 'lead', 'employee', 'date', 'lead_time', 'title', 'terms', 'attachments'}

    def __init__(self, *args, **kwargs):
        user = kwargs.pop('user', None)
        super().__init__(*args, **kwargs)
            
        self.fields['employee'].required = False
        self.fields['lead'].required = False
        self.fields['customer'].required = False
        self.fields['attachments'].required = False
            
        if user:
            self.fields['employee'].queryset = Employees.objects.filter(user=user)
            self.fields['lead'].queryset = Leads.objects.filter(user=user)
            self.fields['customer'].queryset = Customer.objects.filter(user=user)


class Quo_itemform(forms.ModelForm):
    class Meta:
        model = Quote_Item
        fields = {'item_name', 'quantity', 'price', 'tax_rate', 'item_details', 'product'}

    def __init__(self, *args, **kwargs):
        user = kwargs.pop('user', None)
        super().__init__(*args, **kwargs)

        self.fields['item_name'].required = False
        self.fields['product'].required = False
        self.fields['item_details'].required = False

        if user:
            self.fields['product'].queryset = Products.objects.filter(user=user)


class Product_form(forms.ModelForm):
    class Meta:
        model = Products
        fields = {'category', 'vendor', 'manufacturer', 'prod_name', 'price', 'tax_rate', 'unit', 'description', 'prod_image', 'prod_moq'}

    def __init__(self, *args, **kwargs):
        user = kwargs.pop('user', None)
        super().__init__(*args, **kwargs)

        self.fields['category'].required = False
        self.fields['manufacturer'].required = False
        self.fields['vendor'].required = False
        self.fields['prod_image'].required = False
        self.fields['prod_moq'].required = False
        
        if user:
            self.fields['category'].queryset = Product_Category.objects.filter(user=user)
            self.fields['vendor'].queryset = Vendors.objects.filter(user=user)
            self.fields['manufacturer'].queryset = Manufacturer.objects.filter(user=user)


class Man_form(forms.ModelForm):
    class Meta:
        model = Manufacturer
        fields = {'man_name'}
    
    def __init__(self, *args, **kwargs):
        user = kwargs.pop('user', None)
        super().__init__(*args, **kwargs)

        if user:
            self.fields['man_name'].queryset = Manufacturer.objects.filter(user=user)


class Noteform(forms.ModelForm):
    class Meta:
        model = Notes
        fields = {'priority', 'note_text'}


class Reminder_form(forms.ModelForm):
    class Meta:
        model = Reminders
        fields = {'cust', 'category', 'title', 'description', 'rem_date'}

    def __init__(self, *args, **kwargs):
        user = kwargs.pop('user', None)
        super().__init__(*args, **kwargs)

        self.fields['cust'].required = False
        self.fields['description'].required = False
        self.fields['rem_date'].required = False

        if user:
            self.fields['cust'].queryset = Customer.objects.filter(user=user)


class Botform(forms.ModelForm):
    website_url = forms.URLField(required=True)
    class Meta:
        model = Jackbot
        fields = {'website_url'}



class Webhookform(forms.ModelForm):
    website_url = forms.URLField(required=True)
    class Meta:
        model = Webhook
        fields = {'website_url'}


class IMhookform(forms.ModelForm):
    class Meta:
        model = IndiaMartWebhook
        fields = {'api_key'}

class TIhookform(forms.ModelForm):
    class Meta:
        model = TradeIndiaWebhook
        fields = {'api_key'}



class CPQ_projectform(forms.ModelForm):
    class Meta:
        model = Quotations
        fields = {'customer', 'lead', 'employee', 'date', 'lead_time', 'title', 'terms', 'attachments', 'project', 'project_variation', 'markup_percentage', 'discount_percentage'}

    def __init__(self, *args, **kwargs):
        user = kwargs.pop('user', None)
        super().__init__(*args, **kwargs)
            
        self.fields['employee'].required = False
        self.fields['lead'].required = False
        self.fields['customer'].required = False
        self.fields['attachments'].required = False
            
        if user:
            self.fields['employee'].queryset = Employees.objects.filter(user=user)
            self.fields['lead'].queryset = Leads.objects.filter(user=user)
            self.fields['customer'].queryset = Customer.objects.filter(user=user)
            self.fields['project'].queryset = Projects.objects.filter(user=user)
            self.fields['project_variation'].queryset = ProjectVariation.objects.none()
            
        if 'project' in self.data:
            try:
                project_id = self.data.get('project')
                self.fields['project_variation'].queryset = ProjectVariation.objects.filter(project_id=project_id)
            except (ValueError, TypeError):
                pass
        elif self.instance.pk and self.instance.project:
            self.fields['project_variation'].queryset = ProjectVariation.objects.filter(project=self.instance.project)
            