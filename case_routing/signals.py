"""People change cases on the ticket page, and accounts are closed; the case follows."""
from django.contrib.auth import get_user_model
from django.db.models.signals import post_delete, post_save, pre_save
from django.dispatch import receiver

from crm_app.models import Ticket

_HOLDER_FIELDS = {'assigned_to', 'assigned_to_id', 'assigned_team', 'category'}


@receiver(pre_save, sender=Ticket, dispatch_uid='case_routing_keep_handover')
def ticket_saving(sender, instance, raw=False, update_fields=None, **kwargs):
    """A copy read before a handover and saved after it must not give the case back."""
    if raw or instance._state.adding or instance.updated_at is None:
        return
    if update_fields is not None and not _HOLDER_FIELDS & set(update_fields):
        return
    from case_routing.models import RoutedCase
    now = (RoutedCase.objects.filter(ticket_id=instance.pk, assigned_at__gt=instance.updated_at,
                                     ticket__updated_at__gt=instance.updated_at)
           .values_list('ticket__assigned_to_id', 'ticket__assigned_team', 'ticket__category').first())
    if now:
        instance.assigned_to_id, instance.assigned_team, instance.category = now


@receiver(post_save, sender=Ticket, dispatch_uid='case_routing_follow_ticket')
def ticket_saved(sender, instance, created, raw=False, **kwargs):
    if created or raw:
        return
    from case_routing.services import follow_ticket
    follow_ticket(instance)


@receiver(post_save, sender=get_user_model(), dispatch_uid='case_routing_account_closed')
def account_saved(sender, instance, created, raw=False, **kwargs):
    if created or raw or instance.is_active:
        return
    from case_routing.services import repair_owners
    repair_owners(account=instance)


@receiver(post_delete, sender=get_user_model(), dispatch_uid='case_routing_account_deleted')
def account_deleted(sender, instance, **kwargs):
    from case_routing.services import repair_owners
    repair_owners(orphaned=True)
