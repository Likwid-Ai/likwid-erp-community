from django.db.models.signals import post_save, pre_save
from django.dispatch import receiver
from django.utils import timezone
from .models import Usersignup, AccDetails


def _acc_details_defaults(instance):
    company_name = instance.username or instance.email or 'New Company'
    return {
        'com_name': company_name,
        'com_type': 'Private Limited',
        'com_foundyear': timezone.now().year,
    }

@receiver(post_save, sender=Usersignup)
def post_save_create_profile_receiver(sender, instance, created, **kwargs):
    acc_details, _ = AccDetails.objects.get_or_create(
        user=instance,
        defaults=_acc_details_defaults(instance),
    )
    if not created:
        acc_details.save()


@receiver(post_save, sender=Usersignup)
def pre_save_create_profile_receiver(sender, instance, created, **kwargs):
    if created:
        AccDetails.objects.get_or_create(
            user=instance,
            defaults=_acc_details_defaults(instance),
        )

    




