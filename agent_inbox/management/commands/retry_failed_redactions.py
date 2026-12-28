"""Finish the clean-ups after a mail purge that failed or were interrupted.

Prints counts only. Ends with an error while any of them still fails.
"""
from collections import Counter

from django.core.management.base import BaseCommand, CommandError

from agent_inbox.models import UnfinishedRedaction
from agent_inbox.redaction import retry_unfinished


class Command(BaseCommand):
    help = 'Finish the clean-ups after a mail purge that failed or were interrupted.'

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true', help='Only count what is open; change nothing.')

    def handle(self, *args, **options):
        if not options['dry_run']:
            counts = retry_unfinished()
            self.stdout.write(' '.join(f'{name}={count}' for name, count in counts.items()))
        errors = Counter(UnfinishedRedaction.objects.values_list('last_error', flat=True))
        self.stdout.write(f'open={sum(errors.values())}')
        for name, count in sorted(errors.items()):
            self.stdout.write(f'  {name or "interrupted or being done now"}={count}')
        if not options['dry_run'] and counts['failed']:
            raise CommandError(f'{counts["failed"]} clean-ups failed again and stay open.')
