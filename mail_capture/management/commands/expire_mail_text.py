"""Remove the text of captured mail that is older than CAPTURE_BODY_RETENTION_DAYS. Headers and links stay.

    python manage.py expire_mail_text --dry-run
    python manage.py expire_mail_text

It works while capture is switched off, and makes no Gmail call. Full copies of the text in other apps go too.
A capture run removes up to 500 messages' text by itself when it starts; nothing else starts this. Prints counts only.
Ends with an error, and deletes nothing, when the setting cannot be read.
"""
from django.core.management.base import BaseCommand, CommandError

from mail_capture import conf
from mail_capture.purge import expire_bodies, messages_with_old_text


class Command(BaseCommand):
    help = 'Remove the text of captured mail that is older than CAPTURE_BODY_RETENTION_DAYS.'

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true', help='Only count; change nothing.')

    def handle(self, *args, **options):
        if conf.body_retention_problem():
            raise CommandError(conf.body_retention_problem())
        days = conf.body_retention_days()
        if not days:
            self.stdout.write('CAPTURE_BODY_RETENTION_DAYS is empty or 0: text is kept. Nothing was deleted.')
            return
        self.stdout.write(f'retention_days={days}')
        if not options['dry_run']:
            counts = expire_bodies(actor='job:expire_mail_text')
            self.stdout.write(' '.join(f'{name}={count}' for name, count in counts.items()))
        # Not 0 after a run: these were in use at that moment. The next run takes them.
        self.stdout.write(f'open={messages_with_old_text().count()}')
