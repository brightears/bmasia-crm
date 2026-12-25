"""How many sequence steps have piled up, by age: the look before anyone resumes a sequence job. Only reads."""
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.db.models import Count, Q
from django.utils import timezone

from crm_app.models import ProspectStepExecution, SequenceEnrollment, SequenceStepExecution
from crm_app.services.sequence_steps import OVERDUE_AFTER, interrupted_steps, overdue_steps

AGES = (('up to 7', None, 7), ('8 to 30', 7, 30), ('31 to 90', 30, 90), ('over 90', 90, None))


class Command(BaseCommand):
    help = 'Count overdue sequence steps by age. Reads only: sends nothing and changes nothing.'

    def handle(self, *args, **options):
        now = timezone.now()
        self.stdout.write(f'Read at {timezone.localtime(now):%d %b %Y, %H:%M}. Days since the planned date.')
        for title, model, statuses in (
                ('Email automations', SequenceStepExecution, ('scheduled', 'pending', 'failed')),
                ('Prospect sequences', ProspectStepExecution, ('pending', 'pending_approval', 'failed'))):
            self.stdout.write(f'\n{title}')
            self.stdout.write(f"{'':38}" + ''.join(f'{name:>10}' for name, _, _ in AGES) + f"{'all':>10}")
            for status in statuses:
                for enrolment, condition in (('active', Q(enrollment__status='active')),
                                             ('stopped', ~Q(enrollment__status='active'))):
                    counts = model.objects.filter(condition, status=status, scheduled_for__lte=now).aggregate(
                        **{f'age{n}': Count('pk', filter=self._planned(now, newer, older))
                           for n, (_, newer, older) in enumerate(AGES)}, all=Count('pk'))
                    self.stdout.write(f"{f'{status}, enrolment {enrolment}':38}"
                                      + ''.join(f'{count:>10}' for count in counts.values()))
        silent = SequenceEnrollment.objects.filter(status='active').exclude(
            step_executions__status__in=['scheduled', 'pending']).count()
        self.stdout.write(f'''
Email automations: {overdue_steps().count()} steps are more than {OVERDUE_AFTER.days} days overdue and wait for a person.
Email automations: {interrupted_steps().count()} steps were interrupted while sending and wait for an Admin.
Email automations: {silent} active enrolments have no step planned.''')

    @staticmethod
    def _planned(now, more_than, at_most):
        condition = Q()
        if more_than is not None:
            condition &= Q(scheduled_for__lt=now - timedelta(days=more_than))
        if at_most is not None:
            condition &= Q(scheduled_for__gte=now - timedelta(days=at_most))
        return condition
