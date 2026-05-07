from django.contrib import admin
from .models import Assign_Resources

# Register your models here.

class Resources_Admin(admin.ModelAdmin):
    list_display=('user', 'prod_plan', 'plan_step', 'prod_cost')

admin.site.register(Assign_Resources,Resources_Admin)


