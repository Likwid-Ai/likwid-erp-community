from typing import Any
import uuid
from django.db import models
from django.contrib.auth.models import AbstractBaseUser, BaseUserManager, AbstractUser, PermissionsMixin
from django.db.models.fields.related import ForeignKey, OneToOneField, ManyToManyField
from datetime import datetime
from django.conf import settings

from django.template.defaultfilters import slugify
import string
import random


class UserManager(BaseUserManager):
    def create_user(self,username, email, password=None):
        if not email:
            raise ValueError('User must have an email address')

        if not username:
            raise ValueError('User must have an username')

        user = self.model(
            email = self.normalize_email(email),
            username = username,
        )
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_superuser(self, username, email, password=None):
        user = self.create_user(
            email = self.normalize_email(email),
            username = username,
            password = password,
        )
        user.is_admin = True
        user.is_active = True
        user.is_staff = True
        user.is_superadmin = True
        user.save(using=self._db)
        return user


class Role(models.Model):
    name = models.CharField(max_length=50, unique=True)
    admin_role = models.BooleanField(default=False)
    access_flow = models.BooleanField(default=False)
    access_rise = models.BooleanField(default=False)
    access_spout = models.BooleanField(default=False)

    def __str__(self):
        return self.name


class Usersignup(AbstractBaseUser):
    """
    Custom user model with hierarchical structure
    This replaces Django's default User model
    """

    first_name = models.CharField(max_length=50)
    last_name = models.CharField(max_length=50)
    username = models.CharField(max_length=25, unique=True)
    email = models.EmailField(max_length=100,unique=True,null=True)
    password = models.CharField(max_length=128,unique=False)   
    user_passauth = models.CharField(max_length=128,unique=False)
    date_joined = models.DateTimeField(auto_now_add=False, default=datetime.now)
    last_login = models.DateTimeField(auto_now_add=False, default=datetime.now)
    created_date = models.DateTimeField(auto_now_add=False, default=datetime.now)
    modified_date = models.DateTimeField(auto_now=False, default=datetime.now)
    user_type_choices = (
        ('Parent', 'Parent'),
        ('Admin', 'Admin'),
        ('Employee', 'Employee'),
    )
    user_type = models.CharField(max_length=10, choices=user_type_choices, default='Parent')
    is_admin = models.BooleanField(default=False)
    is_staff = models.BooleanField(default=False)
    is_active = models.BooleanField(default=False)
    is_superadmin = models.BooleanField(default=False)
    parent_user = models.ForeignKey('self', null=True, blank=True, on_delete=models.SET_NULL, related_name='sub_users')
    role = models.ForeignKey(Role, null=True, blank=True, on_delete=models.SET_NULL)
    is_paid = models.BooleanField(default=False)  # Whether the user has paid for the current month
    last_payment_date = models.DateTimeField(null=True, blank=True)  # Date of the last payment
    next_payment_due = models.DateTimeField(null=True, blank=True)
    APP_ACCESS_OPTIONS = ['Rise', 'Flow', 'Spout', 'All']
    app_access = models.CharField(max_length=255, blank=True, default='', null=True)


    USERNAME_FIELD = 'email'
    REQUIRED_FIELDS = []

    objects = UserManager()

    def __str__(self):
        return self.email

    def has_perm(self, perm, obj=None):
        return self.is_admin

    def has_module_perms(self, app_label):
        return True

    def save(self, *args, **kwargs):
        if not self.username:
            # Generate a random username if not provided
            random_username = ''.join(random.choices(string.ascii_letters + string.digits, k=8))
            if self.first_name and self.last_name:
                self.username = f"{self.first_name}_{self.last_name}_{random_username}"
        return super().save(*args, **kwargs)

    @property
    def full_name(self):
        return f"{self.first_name} {self.last_name}"

    def add_sub_user(self, user):
        """Add a user as a sub-user of this user"""
        if self.email:
            user.parent_user = self
            user.save()
            return user
        return None
    
    def remove_sub_user(self, user):
        """Remove a user from being a sub-user of this user"""
        if user.parent_user == self:
            user.parent_user = None
            user.save()
            return True
        return False
    
    def get_all_sub_users(self):
        """Get all direct sub-users of this user"""
        return self.sub_users.all()

    def get_all_sub_users_recursive(self):
        """Get all sub-users including nested ones"""
        all_users = list(self.sub_users.all())
        for sub_user in self.sub_users.all():
            all_users.extend(sub_user.get_all_sub_users_recursive())
        return all_users
    
    def is_sub_user(self):
        """Check if this user is a sub-user"""
        return self.parent_user is not None
    
    def get_parent(self):
        """Get the parent user if any"""
        return self.parent_user
    
    def get_root_parent(self):
        """Get the topmost parent user in the hierarchy"""
        if not self.parent_user:
            return self
        current = self
        while current.parent_user:
            current = current.parent_user
        return current
    
    def can_manage_user(self, other_user):
        """Check if this user can manage another user"""
        # Direct sub-user
        if other_user.parent_user == self:
            return True
        
        # Check if it's a sub-user lower in the hierarchy
        current = other_user
        while current.parent_user:
            if current.parent_user == self:
                return True
            current = current.parent_user
        
        return False
    
    def sub_user_count(self):
        """Get the number of direct sub-users"""
        return self.sub_users.count()

    @property
    def app_access_list(self):
        """
        Return app access as a normalized list.
        Stored value may be comma-separated string; convert to list.
        """
        if not self.app_access:
            return []
        if isinstance(self.app_access, (list, tuple, set)):
            return [str(value) for value in self.app_access]
        if isinstance(self.app_access, str):
            return [value.strip() for value in self.app_access.split(',') if value.strip()]
        return []

    def get_app_access_display(self):
        """
        Human readable string for app access.
        """
        apps = self.app_access_list
        if not apps:
            return 'None'
        if any(value.lower() == 'all' for value in apps):
            return 'All'
        return ', '.join(apps)

    def has_app_access(self, app_name):
        """
        Allow access based on app_access value.
        - Parent users always have access to all apps
        - Sub-users with 'All' can access all apps (Rise, Flow, Spout)
        - Sub-users with specific app (Rise/Flow/Spout) can only access that app
        """
        # Parent users have access to all apps
        if self.user_type == 'Parent':
            return True

        apps = [value.lower() for value in self.app_access_list]

        if not apps:
            return False

        if 'all' in apps:
            return True

        return app_name.lower() in apps
    
    def can_delete(self):
        """Only parent users can delete"""
        return self.user_type == 'Parent'

# models.py - Add this new model to your models.py file

class Subscription(models.Model):
    """
    Subscription model to track payment details for Parent users
    """
    SUBSCRIPTION_STATUS = (
        ('active', 'Active'),
        ('expired', 'Expired'),
        ('pending', 'Pending'),
        ('cancelled', 'Cancelled'),
        ('trial', 'Trial'),
    )
    
    PAYMENT_FREQUENCY = (
        ('monthly', 'Monthly'),
        ('annual', 'Annual'),
    )
    
    # Link to parent user
    sub_id = models.UUIDField(
        primary_key=True, 
        default=uuid.uuid4, 
        editable=False
    )
    user = models.OneToOneField(
        Usersignup, 
        on_delete=models.CASCADE, 
        related_name='subscription',
        limit_choices_to={'user_type': 'Parent'}
    )
    
    # Subscription details
    status = models.CharField(max_length=20, choices=SUBSCRIPTION_STATUS, default='pending')
    payment_frequency = models.CharField(max_length=20, choices=PAYMENT_FREQUENCY, default='annual')
    
    # User count and pricing
    total_users_count = models.IntegerField(default=1)  # Including parent
    price_per_user_monthly = models.DecimalField(max_digits=10, decimal_places=2, default=999.00)
    total_amount = models.DecimalField(max_digits=10, decimal_places=2, default=0.00)
    
    # Subscription dates
    start_date = models.DateTimeField(null=True, blank=True)
    end_date = models.DateTimeField(null=True, blank=True)
    trial_end_date = models.DateTimeField(null=True, blank=True)
    
    # PayPal details
    paypal_subscription_id = models.CharField(max_length=255, null=True, blank=True, unique=True)
    paypal_plan_id = models.CharField(max_length=255, null=True, blank=True)
    paypal_payer_id = models.CharField(max_length=255, null=True, blank=True)
    paypal_payer_email = models.EmailField(null=True, blank=True)
    
    # Timestamps
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    last_payment_date = models.DateTimeField(null=True, blank=True)
    next_payment_date = models.DateTimeField(null=True, blank=True)
    
    class Meta:
        db_table = 'subscriptions'
    
    def __str__(self):
        return f"{self.user.email} - {self.status}"
    
    def calculate_total_amount(self):
        """
        Calculate total amount based on number of users
        """
        # Count parent + all sub users
        sub_users_count = Usersignup.objects.filter(parent_user=self.user).count()
        self.total_users_count = 1 + sub_users_count  # 1 for parent
        
        if self.payment_frequency == 'annual':
            self.total_amount = self.total_users_count * self.price_per_user_monthly * 12
        else:
            self.total_amount = self.total_users_count * self.price_per_user_monthly
            
        return self.total_amount
    
    def is_active(self):
        """
        Check if subscription is currently active
        """
        from django.utils import timezone
        now = timezone.now()
        
        if self.status != 'active':
            return False
            
        if self.end_date and self.end_date < now:
            return False
            
        return True
    
    def days_remaining(self):
        """
        Calculate days remaining in subscription
        """
        from django.utils import timezone
        if self.end_date:
            delta = self.end_date - timezone.now()
            return max(0, delta.days)
        return 0
    
    def save(self, *args, **kwargs):
        # Auto-calculate total amount before saving
        self.calculate_total_amount()
        super().save(*args, **kwargs)


# Also create a Payment History model to track all payments
class PaymentHistory(models.Model):
    """
    Track all payment transactions
    """
    PAYMENT_STATUS = (
        ('completed', 'Completed'),
        ('pending', 'Pending'),
        ('failed', 'Failed'),
        ('refunded', 'Refunded'),
    )
    
    subscription = models.ForeignKey(
        Subscription, 
        on_delete=models.CASCADE, 
        related_name='payment_history'
    )
    
    # Payment details
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    currency = models.CharField(max_length=3, default='INR')
    status = models.CharField(max_length=20, choices=PAYMENT_STATUS)
    
    # PayPal transaction details
    paypal_transaction_id = models.CharField(max_length=255, unique=True)
    paypal_invoice_id = models.CharField(max_length=255, null=True, blank=True)
    payment_method = models.CharField(max_length=50, default='PayPal')
    
    # Additional info
    description = models.TextField(null=True, blank=True)
    user_count_at_payment = models.IntegerField()  # Store user count at time of payment
    
    # Timestamps
    created_at = models.DateTimeField(auto_now_add=True)
    
    class Meta:
        db_table = 'payment_history'
        ordering = ['-created_at']
    
    def __str__(self):
        return f"{self.subscription.user.email} - {self.amount} - {self.status}"



class Primary_Industry(models.Model):
    prim_ind=models.CharField(max_length=200, unique=True, null=False)
    prim_description=models.TextField(max_length=2000, null=False)
    industry_size=models.CharField(max_length=200, null=True, blank=True)
    number=models.BigIntegerField(blank = True, null = True)
    growth=models.IntegerField(blank = True,null = True)
    slug=models.SlugField(max_length=200, unique=True, null=False)

    def __str__(self):
        return f'{self.prim_ind}'
    
    def save(self, *args, **kwargs):
        self.slug = slugify(self.prim_ind)
        super().save(*args, **kwargs)


class Secondary(models.Model):
    sec_industry= models.CharField(max_length=200, unique=True, null=False)
    prim_ind= models.ForeignKey(Primary_Industry, on_delete=models.CASCADE, blank=True)
    sec_des= models.TextField(max_length=2000, null=False)
    slug=models.SlugField(max_length=200, unique=True, null=False)
    
    def __str__(self):
        return f'{self.sec_industry}'
    
    def save(self, *args, **kwargs):
        self.slug = slugify(self.sec_industry)
        super().save(*args, **kwargs)


class Sector(models.Model):
    sector = models.CharField(max_length=200, unique=True, null=False)

    def __str__(self):
        return f'{self.sector}'


class Company_Details(models.Model):
    """
    Model to store company details
    """
    comp_id = models.UUIDField(
        primary_key=True, 
        default=uuid.uuid4, 
        editable=False
    )
    user = models.ForeignKey(Usersignup, on_delete=models.CASCADE, blank=True, null=True)
    name = models.CharField(max_length=100, unique=True)
    typechoices = (
        ('Private Limited', 'Private Limited'),
        ('Public', 'Public'),
        ('Delaware Corp.', 'Delaware Corp.'),
        ('Government', 'Government'),
        ('Non-Profit', 'Non-Profit'),
        ('LLP', 'LLP'),
        ('Sole Proprietorship', 'Sole Proprietorship'),
    )
    type = models.CharField(max_length=100, choices=typechoices, blank=True, null=True)
    found_year = models.IntegerField(blank=True, null=True)
    com_phone = models.CharField(max_length=15, blank=True, null=True)
    description = models.TextField(max_length=2000, blank=True, null=True)
    industry = models.ForeignKey(Primary_Industry, on_delete=models.CASCADE, blank=True, null=True)
    sector = models.ForeignKey(Sector, on_delete=models.CASCADE, blank=True, null=True)
    website = models.URLField(max_length=200, blank=True, null=True)
    gstin = models.CharField(max_length=15, null = True)
    pan = models.CharField(max_length=15, null = True)
    tan = models.CharField(max_length=30, null = True)
    logo = models.ImageField(upload_to='media/users/Profile-Pictures', blank=True, null=True)

    created_at = models.DateField(auto_now_add=True)
    updated_at = models.DateField(auto_now=True)
    
    def __str__(self):
        return self.name





class AccDetails(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, blank=True, null=True)
    com_name = models.CharField(max_length=100,null = True)
    com_type = models.CharField(max_length=100, null = True)
    com_foundyear = models.IntegerField(blank = False, null = True)
    com_revenue = models.CharField(max_length=100, null = True)
    com_phone = models.BigIntegerField(blank = False, unique=True,null = True)
    com_website = models.CharField(max_length = 100,null = True)
    com_des_long = models.TextField(max_length=1000,null = True)
    com_des_short = models.TextField(max_length=200,null = True)
    com_gstin = models.CharField(max_length=15, null = True)
    com_pan = models.CharField(max_length=15, null = True)
    com_tan = models.CharField(max_length=30, null = True)
    created_at = models.DateTimeField(auto_now_add=True)
    modified_at = models.DateTimeField(auto_now=True)
    acc_slug = models.SlugField(max_length=200, unique=True, null=False)

    def __str__(self):
        return f'{self.com_name, self.com_type, self.com_foundyear, self.com_revenue, self.com_phone, self.com_website}'
    
    def save(self, *args, **kwargs):
        self.acc_slug = slugify(self.com_type + self.com_name + str(self.com_foundyear))
        super().save(*args, **kwargs)
    


class Profile_Details(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, blank=True, null=True)
    profile_picture = models.ImageField(upload_to='media/users/Profile-Pictures', default='Media/Default/Default Profile Picture.png', blank=True, null=True)
    profile_text = models.CharField(max_length=200, default="", blank=True, unique=False, null=True)
    cover_picture = models.ImageField(upload_to='media/users/Cover-Pictures', default='Media/Default/Default.png', blank=True, null=True)
    cover_text = models.CharField(max_length=200, default="", blank=True, unique=False, null=True)
    post_picture = models.ImageField(upload_to='media/users/Post-Media', blank=True, null=True)
    isUploadProfilePic = models.BooleanField(default=False)
    isUploadCoverPic = models.BooleanField(default=False)
    updated = models.DateTimeField(auto_now=True)
    created = models.DateTimeField(auto_now_add=True)
    profile_slug = models.SlugField(max_length=200, default="",null=False)

    class Meta:
        ordering=['-user']
        verbose_name = 'Profile_Details'
        verbose_name_plural = 'Profile_Details'

    def __str__(self):
        return f'{self.profile_text, self.cover_text}'


class Service(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.CASCADE, related_name='user_serv', blank=True)
    serv_description = models.TextField(max_length=150)
    serv_name = models.CharField(max_length=100)
    serv_target_clients = models.TextField(max_length=100, blank = False, null = True)
    serv_keyword = models.TextField(max_length=100)
    serv_image = models.ImageField(upload_to='media/users/Post-Media', blank=True, null=True)
    updated = models.DateTimeField(auto_now=True)
    created = models.DateTimeField(auto_now=True)
    serv_slug = models.SlugField(max_length=200, default="",null=False)

    class Meta:
        verbose_name = 'Service'
        verbose_name_plural = 'Services'

    def __str__(self):
        return f'{self.serv_description, self.serv_name, self.serv_target_clients, self.serv_keyword}'
    
    def save(self, *args, **kwargs):
        self.serv_slug = slugify(self.user.username +self.serv_name)
        super().save(*args, **kwargs)



class Product(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL,related_name='user_prod', on_delete=models.CASCADE, blank=True)
    prod_name = models.CharField(max_length=100)
    prod_description = models.TextField(max_length=150)
    prod_MOQ = models.CharField(max_length=100)
    prod_price = models.CharField(max_length=100)
    prod_image = models.ImageField(upload_to='media/users/Post-Media', blank=True, null=True)
    updated = models.DateTimeField(auto_now=True)
    created = models.DateTimeField(auto_now=True)
    product_slug = models.SlugField(max_length=200, default="",null=False)
    
    class Meta:
        verbose_name = 'Product'
        verbose_name_plural = 'Products'

    def __str__(self):
        return f'{self.prod_name, self.prod_description, self.prod_MOQ, self.prod_price}'
    
    def save(self, *args, **kwargs):
        self.product_slug = slugify(self.user.username+self.prod_name)
        super().save(*args, **kwargs)


class Articles(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.CASCADE, blank=False, null=True)
    title = models.CharField(max_length=200)
    introduction = models.TextField()
    body = models.TextField()
    closure = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)
    article_image= models.ImageField(upload_to='media/users/Post-Media')
    article_slug = models.SlugField(max_length=200, unique=True, null=False)


    class Meta:
        verbose_name = 'Article'
        verbose_name_plural = 'Articles'

    def __str__(self):
        return f'{self.title, self.introduction, self.body, self.closure}'
    
    def save(self, *args, **kwargs):
        self.article_slug = slugify(self.user.username+self.title)
        super().save(*args, **kwargs)
    


class User_Industry(models.Model):
    user= models.OneToOneField(settings.AUTH_USER_MODEL,on_delete=models.CASCADE, blank=False, null=True)
    com_prim_ind= models.ForeignKey(Primary_Industry, on_delete=models.CASCADE, blank=True, null=True)
    com_seb_ind= models.ForeignKey(Secondary, on_delete=models.CASCADE, blank=True)
    com_sector= models.ForeignKey(Sector, on_delete=models.CASCADE, blank=True, null=True)

    def __str__(self):
        return f'{self.user.username}'


class AgentSettings(models.Model):
    """
    Per-account global configuration for both Production Agent and Procurement Agent.
    One record per parent user (account owner). Scoped by get_effective_user().
    Both agents are disabled by default — accounts opt in when ready.
    """

    # ── Semi-Finished Goods sourcing decision ────────────────────────────
    SFG_SOURCING_CHOICES = [
        ('always_make',   'Always Make (never buy externally)'),
        ('always_buy',    'Always Buy Externally'),
        ('agent_decides', 'Agent Decides (compares lead time vs production time)'),
        ('always_ask',    'Always Ask User'),
    ]
    sfg_sourcing_mode = models.CharField(
        max_length=20,
        choices=SFG_SOURCING_CHOICES,
        default='always_ask',
        help_text='How to handle semi-finished goods shortages during production planning.'
    )

    # ── Production sequencing strategy ──────────────────────────────────
    SEQUENCING_CHOICES = [
        ('fifo',     'FIFO — First In, First Out (strict order by receipt date)'),
        ('priority', 'Priority — Delivery urgency + customer value + order value'),
        ('batch',    'Batch — Consolidate similar orders to maximise run size'),
        ('hybrid',   'Hybrid — FIFO within priority tiers'),
    ]
    production_sequencing_mode = models.CharField(
        max_length=20,
        choices=SEQUENCING_CHOICES,
        default='priority',
        help_text='How the Production Agent sequences and allocates orders to machines.'
    )

    # ── Batch mode controls ──────────────────────────────────────────────
    batch_wait_window_days = models.IntegerField(
        default=3,
        help_text='Maximum days the agent will hold an order waiting for similar orders to fill a batch.'
    )
    min_batch_fill_pct = models.IntegerField(
        default=70,
        help_text='Minimum batch fill percentage (0-100) before the agent consolidates and schedules. Below this threshold with delivery pressure: escalates to user.'
    )

    # ── Procurement Agent controls ───────────────────────────────────────
    procurement_proactive_mode = models.BooleanField(
        default=True,
        help_text='If enabled, the daily GAE cron scan runs automatically. If disabled, only manual triggers work.'
    )
    procurement_horizon_days = models.IntegerField(
        default=30,
        help_text='How many days ahead to project stock levels and raise proactive procurement alerts.'
    )

    # ── Feature flags (both agents off by default) ───────────────────────
    production_agent_enabled = models.BooleanField(
        default=False,
        help_text='Enable the Production Agent for this account. If disabled, the hardcoded scheduler runs as before.'
    )
    procurement_agent_enabled = models.BooleanField(
        default=False,
        help_text='Enable the Procurement Agent for this account. If disabled, no recommendations are generated.'
    )

    # ── Ownership ────────────────────────────────────────────────────────
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='agent_settings'
    )

    created = models.DateTimeField(auto_now_add=True)
    updated = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Agent Settings'
        verbose_name_plural = 'Agent Settings'

    def __str__(self):
        return f'AgentSettings — {self.user.username}'

    













    













    





