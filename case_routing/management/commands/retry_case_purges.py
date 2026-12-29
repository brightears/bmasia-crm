"""Finish the clean-ups of case evidence after a mail purge that failed or were interrupted.

    python manage.py retry_case_purges --dry-run
    python manage.py retry_case_purges

Prints counts only. Ends with an error while any of them still fails. Nothing starts this by itself; every
later mail purge tries some of them again too.
"""
from collections import Counter

from django.core.management.base import BaseCommand, CommandError

from case_routing.models import UnfinishedPurge
from case_routing.purge import retry_unfinished


class Command(BaseCommand):
    help = 'Finish the clean-ups of case evidence after a mail purge that failed or were interrupted.'

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true', help='Only count what is open; change nothing.')

    def handle(self, *args, **options):
        counts = {'failed': 0}
        if not options['dry_run']:
            counts = retry_unfinished()
            self.stdout.write(' '.join(f'{name}={count}' for name, count in counts.items()))
        errors = Counter(UnfinishedPurge.objects.values_list('last_error', flat=True))
        self.stdout.write(f'open={sum(errors.values())}')
        for name, count in sorted(errors.items()):
            self.stdout.write(f'  {name or "interrupted or being done now"}={count}')
        if counts['failed']:
            raise CommandError(f'{counts["failed"]} clean-ups failed again and stay open.')
