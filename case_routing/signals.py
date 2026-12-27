"""People change cases on the ticket page; the case follows its ticket."""
from django.db.models.signals import post_save
from django.dispatch import receiver

from crm_app.models import Ticket


@receiver(post_save, sender=Ticket, dispatch_uid='case_routing_follow_ticket')
def ticket_saved(sender, instance, created, raw=False, **kwargs):
    if created or raw:
        return
    from case_routing.services import follow_ticket
    follow_ticket(instance)
