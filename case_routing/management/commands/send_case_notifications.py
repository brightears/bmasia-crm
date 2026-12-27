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
        dry_run = options['dry_run']
        report = run(dry_run=dry_run)
        for row in report['errors']:
            self.stdout.write(f"Left out: {row['number']}: {row['error']}")
        if not report['enabled']:
            self.stdout.write('Case notifications are switched off (CASE_NOTIFICATIONS_ENABLED).')
            if not dry_run:
                self.stdout.write('Nothing was sent.')
                return
        if report['problem']:
            raise CommandError(report['problem'])
        if report['busy']:
            self.stdout.write('Another run is sending right now; this one stopped.')
        for heading, rows in (('Email', report['emails']), ('Held back', report['held']),
                              ('Cannot be told', report['blocked'])):
            for row in rows:
                cases = ', '.join(f"{case['number']} ({case['kind']})" for case in row['cases'])
                self.stdout.write(f"{heading}: {row['person']}: {cases}: {row.get('why') or row['status']}")
        self.stdout.write(f"Emails {'that would be sent' if dry_run else 'handled'}: {len(report['emails'])}. "
                          f"People held back: {len(report['held'])}. "
                          f"People who cannot be told: {len(report['blocked'])}.")
        wrong = []
        if report['mail_server']:
            wrong.append(f"the mail server could not be used ({report['mail_server']}); a later run sends the rest")
        lost = [row for row in report['emails'] if row['status'] in ('failed', 'unconfirmed')]
        if lost:
            wrong.append(f'emails not confirmed as sent: {len(lost)}')
        if report['errors']:
            wrong.append(f"cases left out: {len(report['errors'])}")
        if wrong:
            raise CommandError('; '.join(wrong))
