"""Email people about cases that wait for them. Nothing runs this by itself yet.

    python manage.py send_case_notifications --dry-run   # what would go out; writes and sends nothing
    python manage.py send_case_notifications             # needs CASE_NOTIFICATIONS_ENABLED

The output names CRM usernames and case numbers only, no addresses and no case text.
"""
from django.core.management.base import BaseCommand, CommandError

from case_routing.notifications import run


class Command(BaseCommand):
    help = 'Email people about cases that wait for them (one email per person, with quiet days).'

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true', help='Show what would be sent; change nothing.')

    def handle(self, *args, **options):
        report = run(dry_run=options['dry_run'])
        if not report['enabled']:
            self.stdout.write('Case notifications are switched off (CASE_NOTIFICATIONS_ENABLED).')
            if not options['dry_run']:
                self.stdout.write('Nothing was sent.')
                return
        for heading, rows in (('Email', report['emails']), ('Held back', report['held']),
                              ('Cannot be told', report['blocked'])):
            for row in rows:
                cases = ', '.join(f"{case['number']} ({case['kind']})" for case in row['cases'])
                self.stdout.write(f"{heading}: {row['person']}: {cases}: {row.get('why') or row['status']}")
        word = 'would be sent' if options['dry_run'] else 'handled'
        self.stdout.write(f"{len(report['emails'])} emails {word}, {len(report['held'])} people held back, "
                          f"{len(report['blocked'])} people cannot be told.")
        failed = [row for row in report['emails'] if row['status'] in ('failed', 'unconfirmed')]
        if failed:
            raise CommandError(f'{len(failed)} emails were not confirmed as sent.')
