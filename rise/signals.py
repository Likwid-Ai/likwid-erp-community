from django.db.models.signals import post_save
from django.dispatch import receiver
from .models import Funnel, Leads  # Import your models

@receiver(post_save, sender=Leads)
def create_funnel_for_lead(sender, instance, created, **kwargs):

    if created:  # Only create a Funnel if the Lead is newly created
        Funnel.objects.create(lead=instance, user=instance.user)