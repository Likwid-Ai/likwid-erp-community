from django.db import models
import uuid
from django.db.models.fields.related import ForeignKey, OneToOneField, ManyToManyField
from datetime import datetime
from django.conf import settings
from django.template.defaultfilters import slugify
import string
import random
from flow.models import Customer, Orders, Vendors
from sklearn.feature_extraction.text import TfidfVectorizer
import numpy as np
from sklearn.metrics.pairwise import cosine_similarity
from datetime import timedelta, date
from django.utils import timezone
from decimal import Decimal
from django.db.models import Count, Q
from flow.models import Product_Category, Product_Master, Vendors, Customer, Orders, Order_WF, ProjectComponent, Projects, ProjectVariation, Master_requirements
from django.core.mail import send_mail
from django.utils.timezone import now




# Create your models here.



class Lead_assign_rule(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, blank=False, null=False)
    rule_choice = (
        ('Round-Robin', 'Round-Robin'),
        ('Work-Load Optimised', 'Work-Load Optimised'),
        ('Performance Optimised', 'Performance Optimised'),
    )
    rule = models.CharField(choices=rule_choice, max_length=150, null=True, blank=True, default='Round-Robin')

    def __str__(self):
        return f'{self.rule}'



class Jackbot(models.Model):
    bot_id = models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, blank=False, null=False)
    website_url = models.URLField(blank=False)
    created_at = models.DateTimeField(auto_now_add=True)
    embed_code = models.TextField(blank=True, null=True)

    def __str__(self):
        return f"{self.user.username}'s Chatbot"
    
    def generate_embed_code(self):
        from django.conf import settings
        base_url = getattr(settings, 'LIKWID_BASE_URL', '').rstrip('/')
        return f"""<script src="{base_url}/chatbot/{self.bot_id}.js"></script>"""

    def save(self, *args, **kwargs):
        self.embed_code = self.generate_embed_code()
        super().save(*args, **kwargs)


class Webhook(models.Model):
    hook_id = models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, blank=False, null=False)
    website_url = models.URLField(blank=False)
    created_at = models.DateTimeField(auto_now_add=True)
    embed_code = models.TextField(blank=True, null=True) 

    def __str__(self):
        return f"{self.user.username}'s Webhook"
    
    def save(self, *args, **kwargs):
        from django.conf import settings
        base_url = getattr(settings, 'LIKWID_BASE_URL', '').rstrip('/')
        self.embed_code = f"""<script src="{base_url}/api/webhook-script/{self.hook_id}/"></script>"""
        super().save(*args, **kwargs)


class IndiaMartWebhook(models.Model):
    im_hook_id = models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, blank=False, null=False)  # Associate webhook with a user
    api_key = models.CharField(max_length=255)  # IndiaMART API Key
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"IndiaMART Webhook for {self.user.username}"



class TradeIndiaWebhook(models.Model):
    webhook_id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, blank=False, null=False)
    api_key = models.CharField(max_length=255, blank=False)  # Store TradeIndia API key
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.user.username}'s TradeIndia API Key"


    


class FacebookToken(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,  blank=False, null=False) 
    page_id = models.CharField(max_length=100, unique=True) 
    access_token = models.TextField() 
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f"{self.user.username} - {self.page_id}"


class Leads(models.Model):
    lead_id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,  blank=False, null=False, db_constraint=True, related_name='rise_leads_user')
    first_name = models.CharField(max_length=254, blank = False, null = False)
    last_name = models.CharField(max_length=300, blank = False, null = False)
    company_name = models.CharField(max_length=300, blank = False, null = False)
    phn_num = models.BigIntegerField(null=False, blank=False)
    lead_email = models.EmailField(max_length=254, blank = False, null = False)
    requirement = models.TextField(max_length=5000, blank = True, null = True)
    city = models.CharField(max_length=254, blank = True, null = True)
    state = models.CharField(max_length=254, blank = True, null = True)
    country = models.CharField(max_length=254, blank = True, null = True)

    sourcechoice = (
        ('Direct', 'Direct'),
        ('Website', 'Website'),
        ('Social', 'Social'),
        ('Lead Platform', 'Lead Platorm'),
        ('Reference', 'Reference'),
        ('Events & Exhibitions', 'Events & Exhibitions'),
    )

    source = models.CharField(choices=sourcechoice, max_length=50, null=False, blank=False)
    created = models.DateTimeField(auto_now_add=True)
    bot = models.ForeignKey(Jackbot, on_delete=models.CASCADE, blank = True, null = True)

    def __str__(self):
        return f'{self.company_name}'
    
    class Meta:
        verbose_name = 'Leads'
        verbose_name_plural = 'Leads'
    
    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)

        try:
            rule = Lead_assign_rule.objects.get(user=self.user)
            existing_assignment = Assigment.objects.filter(lead=self).first()  # Check if a lead is already assigned

            if not existing_assignment:  # Only assign if no assignment exists
                if rule.rule == 'Round-Robin':
                    employees = Employees.objects.filter(user=self.user, emp_status='Active').order_by('id')
                    if employees.exists():
                        last_assignment = Assigment.objects.filter(user=self.user).order_by('-timestamp').first()
                        if last_assignment:
                            last_employee_index = list(employees).index(last_assignment.asignee)
                            next_employee = employees[(last_employee_index + 1) % len(employees)]
                        else:
                            next_employee = employees.first()

                        Assigment.objects.create(
                            lead=self,
                            user=self.user,
                            asignee=next_employee,
                            status='New'
                        )

                elif rule.rule == 'Work-Load Optimised':
                    employees = Employees.objects.filter(user=self.user, emp_status='Active').annotate(
                        lead_count=Count('assigment')
                    ).order_by('lead_count')

                    if employees.exists():
                        least_loaded_employee = employees.first()

                        Assigment.objects.create(
                            lead=self,
                            user=self.user,
                            asignee=least_loaded_employee,
                            status='New'
                        )

                elif rule.rule == 'Performance Optimised':
                    employees = Employees.objects.filter(user=self.user, emp_status='Active').annotate(
                        closed_leads=Count('assigment', filter=Q(assigment__status='Closed'))
                    ).order_by('-closed_leads')

                    if employees.exists():
                        best_employee = employees.first() if employees.first().closed_leads > 0 else employees.order_by('id').first()

                        Assigment.objects.create(
                            lead=self,
                            user=self.user,
                            asignee=best_employee,
                            status='New'
                        )

        except Exception as e:
            print(f"Auto-assignment error: {e}")  # Debugging: Log errors




class Employees(models.Model):
    emp_name = models.CharField(max_length=254, blank = True, null = True)
    employee_code = models.CharField(max_length=10, unique=True, blank=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,  blank=False, null=False)
    designation = models.CharField(max_length=254, unique=False, blank=True)
    emp_image = models.ImageField(upload_to='media/users/Employees', default='Media/Default/Default.png', blank=True, null=True)
    emp_status_choices = (
        ('Active', 'Active'),
        ('In-active', 'In-active'),
    )
    emp_status = models.CharField(choices=emp_status_choices, max_length=50, null=True, blank=True, default='Active')

    def __str__(self):
        return f'{self.emp_name}'
    
    def save(self, *args, **kwargs):
        if not self.employee_code:
            self.employee_code = self.generate_employee_code()
        super().save(*args, **kwargs)

    def generate_employee_code(self):
        length = 10
        while True:
            code = ''.join(random.choices(string.ascii_uppercase + string.digits, k=length))
            if not Employees.objects.filter(employee_code=code).exists():
                return code



class Assigment(models.Model):
    lead = models.ForeignKey(Leads, on_delete=models.CASCADE, null=False, blank=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,  blank=False, null=False)
    asignee = models.ForeignKey(Employees, on_delete=models.CASCADE, null=False, blank=False)
    statuschoice = (
        ('New', 'New'),
        ('Open', 'Open'),
        ('Closed', 'Closed'),
        ('Failed', 'Failed'),
    )
    status = models.CharField(choices=statuschoice, max_length=50, null=False, blank=False)
    timestamp = models.DateTimeField(auto_now_add=True)

    
    def __str__(self):
        return f'{self.status}'



class Funnel(models.Model):
    lead = models.ForeignKey(Leads, on_delete=models.CASCADE, null=False, blank=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,  blank=False, null=False)
    status = models.ForeignKey(Assigment, on_delete=models.CASCADE, null=True, blank=True)
    
    a1_actionchoice = (
        ('Pending', 'Pending'),
        ('Details Shared', 'Details Shared'),
        ('Meeting Planned', 'Meeting Planned'),
        ('Visit Planned', 'Visit Planned'),
    )
    a1_action = models.CharField(choices=a1_actionchoice, max_length=50, null=True, blank=True)
    a1_clientcomm = models.TextField(max_length=5000, blank = True, null = True)
    a1_comm = models.TextField(max_length=5000, blank = True, null = True)
    
    a1_feedchoice = (
        ('Followup', 'Followup'),
        ('Call Unanswered', 'Call Unanswered'),
        ('Lead Invalid', 'Lead Invalid'),
        ('Not Interested', 'Not Interested'),
    )
    a1_feedback = models.CharField(choices=a1_feedchoice, max_length=50, null=True, blank=True)

    a2_actionchoice = (
        ('Followup', 'Followup'),
        ('Discussion', 'Discussion'),
        ('Pending', 'Pending'),
    )
    a2_action = models.CharField(choices=a2_actionchoice, max_length=50, null=True, blank=True)
    a2_clientcomm = models.TextField(max_length=5000, blank = True, null = True)
    a2_comm = models.TextField(max_length=5000, blank = True, null = True)
    a2_feedchoice = (
        ('Low', 'Low'),
        ('Medium', 'Medium'),
        ('High', 'High'),
        ('Highly Interested', 'Highly Interested'),
    )

    a2_feedback = models.CharField(choices=a2_feedchoice, max_length=50, null=True, blank=True)
    
    a3_actionchoice = (
        ('Followup', 'Followup'),
        ('Discussion', 'Discussion'),
        ('Negotiation', 'Negotiation'),
        ('Offer', 'Offer'),
    )
    a3_action = models.CharField(choices=a3_actionchoice, max_length=50, null=True, blank=True)
    a3_clientcomm = models.TextField(max_length=5000, blank = True, null = True)
    a3_comm = models.TextField(max_length=5000, blank = True, null = True)
    a3_feedchoice = (
        ('Followup', 'Followup'),
        ('Call Unanswered', 'Call Unanswered'),
        ('Lead Invalid', 'Lead Invalid'),
        ('Not Interested', 'Not Interested'),
    )

    a3_feedback = models.CharField(choices=a3_feedchoice, max_length=50, null=True, blank=True)

    a4_purchase = (
        ('Yes', 'Yes'),
        ('No', 'No'),
    )
    a4_action = models.CharField(choices=a4_purchase, max_length=50, null=True, blank=True)
    fov = models.BigIntegerField(null=True, blank=True)
    a4_clientcomm = models.TextField(max_length=5000, blank = True, null = True)
    a4_comm = models.TextField(max_length=5000, blank = True, null = True)
    a4_feedchoice = (
        ('Delivered & Feedback', 'Delivered & Feedback'),
        ('Upsell & Crosssell', 'Upsell & Crosssell'),
        ('Order Pending', 'Order Pending'),
        ('Not Satisfied', 'Not Satisfied'),
    )
    a4_feedback = models.CharField(choices=a4_feedchoice, max_length=50, null=True, blank=True)
    lead_status_choices = (
        ('Awareness', 'Awareness'),
        ('Interest', 'Interest'),
        ('Decision', 'Decision'),
        ('Purchase', 'Purchase'),
        ('Retain', 'Retain')
    )
    funnel_status = models.CharField(choices=lead_status_choices, max_length=50, default='Awareness', null=True, blank=True)

    def save(self, *args, **kwargs):
        if self.a4_feedback:
            self.funnel_status = 'Retain'
        elif self.a4_action:
            self.funnel_status = 'Purchase'
        elif self.a3_feedback:
            self.funnel_status = 'Decision'
        elif self.a2_feedback:
            self.funnel_status = 'Interest'
        elif self.a1_feedback:
            self.funnel_status = 'Awareness'

        super().save(*args, **kwargs)
        try:
            assignment = Assigment.objects.get(lead=self.lead)
            if assignment:
                if self.a4_action == 'Yes':
                    assignment.status = 'Closed'
                elif self.a4_action == 'No':
                    assignment.status = 'Failed'
                assignment.save()
        except Assigment.DoesNotExist:
            pass



    def __str__(self):
        return f'{self.a4_feedback}'

    class Meta:
        verbose_name = 'Funnel'
        verbose_name_plural = 'Funnel'



class Quotations(models.Model):
    quo_id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    quo_code = models.CharField(max_length=254, unique=True, blank=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, null=False, blank=False, related_name='rise_quotations_user')
    sender = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, related_name='quo_sender', null=True, blank=True)
    receiver = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='quo_receiver', null='Non-User', blank=True)
    customer = models.ForeignKey(Customer, on_delete=models.CASCADE, null=True, blank=True)
    lead = models.ForeignKey(Leads, on_delete=models.CASCADE, null=True, blank=True)
    employee = models.ForeignKey(Employees, on_delete=models.CASCADE, null=True, blank=True, default=1)
    total_amount = models.DecimalField(max_digits=15, decimal_places=2, default=0)
    tax_amount = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    final_amount = models.DecimalField(max_digits=15, decimal_places=2, default=0)
    date = models.DateTimeField(default=timezone.now)
    lead_time = models.BigIntegerField(null=False, blank=False, default='0')
    delivery_date = models.DateTimeField(null=True, blank=True)
    title = models.TextField(max_length=5000, blank = True, null = True)
    terms = models.TextField(max_length=5000, blank = True, null = True)
    attachments = models.FileField(blank=False, null=False)
    statuschoice = (
        ('Converted', 'Converted'),
        ('Partial', 'Partial'),
        ('Pending', 'Pending'),
        ('Cancelled', 'Cancelled'),
    )
    status = models.CharField(choices=statuschoice, max_length=25, null=True, blank=True)
    project = models.ForeignKey(Projects, on_delete=models.CASCADE, null=True, blank=True, related_name='quote_project')
    project_variation = models.ForeignKey(ProjectVariation, on_delete=models.CASCADE, null=True, blank=True, related_name='quotations')
    markup_percentage = models.DecimalField(max_digits=8, decimal_places=2, default=0, null=True, blank=True)
    discount_percentage = models.DecimalField(max_digits=8, decimal_places=2, default=0, null=True, blank=True)
    base_cost = models.DecimalField(max_digits=15, decimal_places=2, default=0, null=True, blank=True)
    

    def __str__(self):
        return f'{self.quo_code}'
    
    def save(self, *args, **kwargs):
        if not self.quo_code:
            self.quo_code = self.generate_quo_code()
        super().save(*args, **kwargs)
    
    def generate_quo_code(self):      
        prefix = "QUO-"
        length = 5
        while True:
            number_part = ''.join(random.choices(string.digits, k=length))
            code = f"{prefix}{self.user.id}-{number_part}"
            if not Quotations.objects.filter(quo_code=code).exists():
                return code



class Manufacturer(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    man_name = models.CharField(max_length=254, blank = False, null = False)

    def __str__(self):
        return f'{self.man_name}'



class Products(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, null=False, blank=False)
    category = models.ForeignKey(Product_Category, on_delete=models.SET_NULL, null='Nill', blank=True)
    vendor = models.ForeignKey(Vendors, on_delete=models.SET_NULL, null='Nill', blank=True)
    manufacturer = models.ForeignKey(Manufacturer, on_delete=models.SET_NULL, null=True, blank=True)
    prod_name = models.CharField(max_length=254, blank = False, null = False)
    created = models.DateTimeField(auto_now_add=True)
    modified = models.DateTimeField(auto_now=True)
    price = models.DecimalField(max_digits=10, decimal_places=2, null=False, blank=False,default=0)
    tax_rate = models.FloatField(null = False, blank = False)
    unitchoice = (
        ('Kg', 'Kg'),
        ('No', 'No'),
        ('Mtr', 'Mtr'),
        ('Ltr', 'Ltr'),
        ('Tonne', 'Tonne'),
        ('Metric Tonne', 'Metric Tonne'),
        ('Quintal', 'Quintal'),
        ('Nill', 'Nill'),
    )
    unit = models.CharField(choices=unitchoice, max_length=25, null=True, blank=True)
    description = models.TextField()
    prod_image = models.ImageField(upload_to='media/users/Post-Media', blank=True, null=True)
    prod_moq = models.DecimalField(max_digits=10, decimal_places=2, null=False, blank=False,default=0)

    def __str__(self):
        return f'{self.prod_name}'



class Quote_Item(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, null=False, blank=False, related_name='quote_items_user')
    quo = models.ForeignKey(Quotations, on_delete=models.CASCADE, related_name='quo_items', null = False, blank=False)
    product = models.ForeignKey(Products, on_delete=models.CASCADE, related_name='prod_items',null = True, blank=True)
    item_name = models.CharField(max_length=250, blank=False, null=False)
    item_details = models.TextField(default='', blank=True, null=True)
    quantity = models.DecimalField(max_digits=10, decimal_places=2)
    price = models.DecimalField(max_digits=10, decimal_places=2)
    item_value = models.DecimalField(max_digits=10, decimal_places=2)
    tax_rate = models.FloatField(null = False, blank = False)
    tax_value = models.DecimalField(max_digits=10, decimal_places=2)
    subtotal = models.DecimalField(max_digits=10, decimal_places=2)
    project_component = models.ForeignKey(ProjectComponent, on_delete=models.SET_NULL, null=True, blank=True, related_name='quote_items')


    def __str__(self):
        return f'{self.item_name}'
    
    def save(self, *args, **kwargs):
        quantity = self.quantity if self.quantity is not None else Decimal(0)
        price = self.price if self.price is not None else Decimal(0)
        tax_rate = self.tax_rate if self.tax_rate is not None else 0.0
        tax_rate_decimal = Decimal(tax_rate)
        self.item_value = quantity * price
        self.tax_value = (tax_rate_decimal * self.item_value) / Decimal(100)
        self.subtotal = self.item_value + self.tax_value
        super(Quote_Item, self).save(*args, **kwargs)



class Notes(models.Model):
    lead = models.ForeignKey(Leads, on_delete=models.CASCADE, null=False, blank=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, null=False, blank=False)
    prioritychoices = (
        ('High', 'High'),
        ('Medium', 'Medium'),
        ('Low', 'Low'),
    )
    priority = models.CharField(choices=prioritychoices, max_length=50, null=False, blank=False)
    note_text = models.TextField()
    created = models.DateField(auto_now_add=True)

    def __str__(self):
        return f'{self.note_text}'
    


class Reminders(models.Model):
    lead = models.ForeignKey(Leads, on_delete=models.CASCADE, null=False, blank=False)
    cust = models.ForeignKey(Customer, on_delete=models.CASCADE, null=True, blank=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, null=False, blank=False)
    categorychoices = (
        ('Followup-Call', 'Followup-Call'),
        ('Followup-Email', 'Followup-Email'),
        ('Meeting', 'Meeting'),
        ('Customer Visit', 'Customer Visit'),
        ('Demo Planned', 'Demo Planned'),
    )
    category = models.CharField(choices=categorychoices, max_length=50, null=False, blank=False)
    title = models.CharField(max_length=250, blank=False, null=False)
    description = models.TextField(null=True, blank=True)
    rem_date = models.DateTimeField(blank=False, null=False)
    created = models.DateField(auto_now_add=True)
    statuschoices = (
        ('Upcoming', 'Upcoming'),
        ('Completed', 'Completed'),
    )
    status = models.CharField(choices=statuschoices, max_length=50, null=True, blank=True, default='Upcoming')

    def __str__(self):
        return f'{self.title}'



class Support_ticket(models.Model):
    ticket_id = models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, blank=False, null=False, related_name='support_ticket_user')
    cust = models.ForeignKey(Customer, on_delete=models.CASCADE, blank=True, null=True)
    order = models.ForeignKey(Orders, on_delete=models.CASCADE, blank=True, null=True)
    emp = models.ForeignKey(Employees, on_delete=models.CASCADE, blank=True, null=True)
    sourcechoice = (
        ('Customer Portal', 'Customer Portal'),
        ('Email', 'Email'),
        ('Phone', 'Phone'),
    )
    source = models.CharField(choices=sourcechoice, max_length=50, null=True, blank=True, default='Customer Portal')
    statuschoice = (
        ('Open', 'Open'),
        ('Inprogress', 'Inprogress'),
        ('Closed', 'Closed'),
    )
    status = models.CharField(choices=statuschoice, max_length=50, null=True, blank=True, default='Open')
    typechoice = (
        ('Order Status', 'Order Status'),
        ('Accounts Related', 'Accounts Related'),
        ('New Order', 'New Order'),
        ('Other', 'Other'),
    )
    ticket_type = models.CharField(choices=typechoice, max_length=50, null=True, blank=True)
    escalationchoice = (
        ('High', 'High'),
        ('Medium', 'Medium'),
    )
    escalation = models.CharField(choices=escalationchoice, max_length=50, null=True, blank=True)
    created = models.DateTimeField(auto_now_add=True)
    end_date = models.DateTimeField(null=True, blank=True)
    ticket_message = models.TextField(max_length=5000, blank = True, null = True)

    def __str__(self):
        return f'{self.ticket_id}'
    


# ---------------------------------------------------------------
class Company(models.Model):
    STAGE_CHOICES = [
        ('Cold', 'cold'),
        ('Warm', 'warm'),
        ('Lead', 'lead'),
        ('Customer', 'customer'),
    ]

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='companies'
    )
    name = models.CharField(max_length=255)
    website = models.CharField(max_length=255, blank=True, null=True)
    industry = models.CharField(max_length=100)
    email = models.EmailField()
    phone = models.CharField(max_length=50, blank=True, null=True)
    address = models.TextField(blank=True, null=True)
    stage = models.CharField(max_length=20, choices=STAGE_CHOICES, default='Cold')
    contacts_count = models.IntegerField(default=0)
    deal_value = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name_plural = "Companies"
        ordering = ['-created_at']

    def __str__(self):
        return self.name


# Contact Model for managing unverified leads and contacts
class Contact(models.Model):
    STATUS_CHOICES = [
        ('Unverified', 'Unverified'),
        ('Pending', 'Pending'),
        ('Verified', 'Verified'),
    ]

    SOURCE_CHOICES = [
        ('Trade Show', 'Trade Show'),
        ('Website Form', 'Website Form'),
        ('Referral', 'Referral'),
        ('LinkedIn', 'LinkedIn'),
        ('Cold Email', 'Cold Email'),
        ('Other', 'Other'),
    ]

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='contacts'
    )
    name = models.CharField(max_length=255)
    email = models.EmailField()
    company = models.CharField(max_length=255, blank=True, null=True)
    phone = models.CharField(max_length=50, blank=True, null=True)
    source = models.CharField(max_length=100, choices=SOURCE_CHOICES, blank=True, null=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='Unverified')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name_plural = "Contacts"
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.name} - {self.email}"


# Email Campaign Model
class EmailCampaign(models.Model):
    TYPE_CHOICES = [
        ('Cold Outreach', 'Cold Outreach'),
        ('Follow-up', 'Follow-up'),
        ('Newsletter', 'Newsletter'),
        ('Promotion', 'Promotion'),
        ('Event', 'Event'),
        ('Other', 'Other'),
    ]

    STATUS_CHOICES = [
        ('Draft', 'Draft'),
        ('Scheduled', 'Scheduled'),
        ('Active', 'Active'),
        ('Completed', 'Completed'),
        ('Paused', 'Paused'),
    ]

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='email_campaigns'
    )
    name = models.CharField(max_length=255)
    campaign_type = models.CharField(max_length=50, choices=TYPE_CHOICES)
    subject = models.CharField(max_length=500)
    content = models.TextField()
    logo = models.ImageField(
        upload_to='email_campaigns/logos/', 
        blank=True, 
        null=True, 
        help_text="Logo image file to upload"
    )
    logo_url = models.URLField(max_length=2500, blank=True, null=True, help_text="URL of the logo image to display at the top")
    hyperlink_url = models.URLField(max_length=500, blank=True, null=True, help_text="URL for the hyperlink at the bottom")
    hyperlink_text = models.CharField(max_length=255, blank=True, null=True, help_text="Text to display for the hyperlink")
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='Draft')
    recipients_count = models.IntegerField(default=0)
    sent_count = models.IntegerField(default=0)
    opens_count = models.IntegerField(default=0)
    clicks_count = models.IntegerField(default=0)
    replies_count = models.IntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name_plural = "Email Campaigns"
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.name} - {self.campaign_type}"
    
    def get_logo_url(self):
        """Returns the logo URL - prefers uploaded file over URL field"""
        try:
            if self.logo:
                return self.logo.url
        except (ValueError, AttributeError):
            pass
        return self.logo_url or ''

    @property
    def open_rate(self):
        if self.sent_count > 0:
            return round((self.opens_count / self.sent_count) * 100, 2)
        return 0

    @property
    def click_rate(self):
        if self.sent_count > 0:
            return round((self.clicks_count / self.sent_count) * 100, 2)
        return 0

    @property
    def reply_rate(self):
        if self.sent_count > 0:
            return round((self.replies_count / self.sent_count) * 100, 2)
        return 0


# Email Template Model
class EmailTemplate(models.Model):
    TYPE_CHOICES = [
        ('Cold Outreach', 'Cold Outreach'),
        ('Follow-up', 'Follow-up'),
        ('Newsletter', 'Newsletter'),
        ('Promotion', 'Promotion'),
        ('Event', 'Event'),
        ('Other', 'Other'),
    ]

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='email_templates',
        null=True,
        blank=True
    )
    name = models.CharField(max_length=255)
    template_type = models.CharField(max_length=50, choices=TYPE_CHOICES)
    subject = models.CharField(max_length=500)
    content = models.TextField()
    logo = models.ImageField(upload_to='email_templates/logos/', blank=True, null=True, help_text="Logo image file to upload")
    logo_url = models.URLField(max_length=2500, blank=True, null=True, help_text="URL of the logo image (alternative to file upload)")
    hyperlink_url = models.URLField(max_length=500, blank=True, null=True, help_text="URL for the hyperlink at the bottom")
    hyperlink_text = models.CharField(max_length=255, blank=True, null=True, help_text="Text to display for the hyperlink")
    
    def get_logo_url(self):
        """Returns the logo URL from file upload or URL field"""
        try:
            if self.logo:
                return self.logo.url
        except (ValueError, AttributeError):
            pass
        return self.logo_url or ''
    is_shared = models.BooleanField(default=False, help_text="If True, template is available to all users")
    usage_count = models.IntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name_plural = "Email Templates"
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.name} - {self.template_type}"

    def increment_usage(self):
        """Increment usage count when template is used"""
        self.usage_count += 1
        self.save(update_fields=['usage_count'])


# Email Tracking Model - tracks individual email opens and replies
class EmailTracking(models.Model):
    campaign = models.ForeignKey(
        EmailCampaign,
        on_delete=models.CASCADE,
        related_name='tracked_emails'
    )
    email = models.EmailField(blank=True, null=True)
    campaign = models.ForeignKey(EmailCampaign, on_delete=models.CASCADE) #line2
    tracking_token = models.CharField(max_length=64, unique=True, db_index=True)
    contact_name = models.CharField(max_length=255, blank=True, null=True)  # ✅ ADD THIS
    opened = models.BooleanField(default=False)
    opened_at = models.DateTimeField(null=True, blank=True)
    replied = models.BooleanField(default=False)
    replied_at = models.DateTimeField(null=True, blank=True)
    clicked = models.BooleanField(default=False)
    clicked_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name_plural = "Email Tracking"
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['tracking_token']),
            models.Index(fields=['campaign', 'email']),
        ]

    def __str__(self):
        return f"{self.email} - {self.campaign.name}"

    def mark_opened(self):
        """Mark email as opened"""
        if not self.opened:
            self.opened = True
            self.opened_at = timezone.now()
            self.save(update_fields=['opened', 'opened_at', 'updated_at'])
            
            # Update campaign opens_count
            self.campaign.opens_count = EmailTracking.objects.filter(
                campaign=self.campaign,
                opened=True
            ).count()
            self.campaign.save(update_fields=['opens_count', 'updated_at'])

    def mark_replied(self):
        """Mark email as replied"""
        if not self.replied:
            self.replied = True
            self.replied_at = timezone.now()
            self.save(update_fields=['replied', 'replied_at', 'updated_at'])
            
            # Update campaign replies_count
            self.campaign.replies_count = EmailTracking.objects.filter(
                campaign=self.campaign,
                replied=True
            ).count()
            self.campaign.save(update_fields=['replies_count', 'updated_at'])












    


    




