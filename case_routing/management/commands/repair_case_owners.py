"""Give cases of closed or deleted accounts a new owner. Sends nothing; independent of the switches.

    python manage.py repair_case_owners --dry-run
    python manage.py repair_case_owners

Closing or deleting an account does this at once, and so does every send_case_notifications run.
This command is for changes made directly in the database.
"""
from django.core.management.base import BaseCommand, CommandError

from case_routing.services import repair_owners


class Command(BaseCommand):
    help = 'Give open cases whose holder has no active account a new owner.'

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true', help='Show what would change; change nothing.')

    def handle(self, *args, **options):
        report = repair_owners(write=not options['dry_run'])
        for row in report['repaired']:
            self.stdout.write(f"{row['number']}: {row['holder']}")
        count = len(report['repaired'])
        self.stdout.write(f"{count} {'case' if count == 1 else 'cases'} "
                          f"{'would get' if options['dry_run'] else 'got'} a new owner or person behind the agent.")
        if report['errors']:
            raise CommandError('Not repaired: ' + ', '.join(row['number'] for row in report['errors']))
