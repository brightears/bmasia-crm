"""Read captured mail and pass on what it means for the CRM. Nothing starts this by itself.

    python manage.py read_captured_mail --dry-run    # which messages would be read, and why others not
    python manage.py read_captured_mail              # needs MAIL_TO_CRM_ENABLED and every setting next to it
    python manage.py read_captured_mail --try-again  # the same, with the messages that failed too often

The dry run asks no model and writes nothing; it works while the reader is switched off. The output
names messages by their ID in the CRM: no address, subject or text.
"""
from collections import Counter

from django.core.management.base import BaseCommand, CommandError

from mail_to_crm import conf, runner


class Command(BaseCommand):
    help = 'Read captured mail with a language model and pass the findings on as changes and cases.'

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true', help='Show what would be read; ask no model, change nothing.')
        parser.add_argument('--try-again', action='store_true', help='Also take the messages that failed too often.')

    def handle(self, *args, **options):
        if options['dry_run']:
            self._preview()
            return
        if not conf.enabled():
            self.stdout.write('Reading mail is switched off (MAIL_TO_CRM_ENABLED). Nothing was read.')
            return
        try:
            if options['try_again'] and not conf.problems():
                self.stdout.write(f'Messages to try again: {runner.try_again()}')
            run = runner.run()
        except runner.NotReady as error:
            raise CommandError('Nothing was read. ' + ' '.join(error.problems)) from None
        self._report(run)
        wrong = []
        if run.outcome not in ('ok', 'stopped') or (run.outcome == 'stopped' and not runner.is_limit(run.reason)):
            wrong.append(f'The run ended early: {run.reason}.')
        if run.codes.get('daily_summary_failed'):
            wrong.append('The daily summary could not be written; the next run tries again.')
        if run.codes.get('too_old_failed'):
            wrong.append(f"{run.codes['too_old_failed']} messages were not read in time and could not be remembered; "
                         'the next run tries again.')
        if wrong:
            raise CommandError(' '.join(wrong))

    def _preview(self):
        problems = conf.problems()
        for problem in problems:
            self.stdout.write(f'Not ready: {problem}')
        self._notices()
        rows = runner.preview()
        for message, status, reason, _ in rows:
            words = {'read': 'would be read', 'skipped': 'never read', 'for_person': 'needs a person'}[status]
            self.stdout.write(f'{message.pk}: {words}{f" ({reason})" if reason else ""}')
        counts = Counter(status for _, status, _, _ in rows)
        self.stdout.write(f"{counts['read']} would be read, {counts['skipped']} never read, "
                          f"{counts['for_person']} need a person.")
        costs = [cost for *_, cost in rows if cost is not None]
        if costs:
            self.stdout.write(f'At most {sum(costs):.2f} US dollars for these; usually much less.')
        self.stdout.write('Dry run: no model was asked and nothing was written.')

    def _notices(self):
        for notice in conf.notices():
            self.stdout.write(f'Note: {notice}')

    def _report(self, run):
        self._notices()
        self.stdout.write(
            f'{run.messages_done} read, {run.messages_skipped} never read, {run.messages_for_person} need a person, '
            f'{run.messages_failed} failed.')
        self.stdout.write(
            f'Changes: {run.changes_applied} applied, {run.changes_waiting} waiting, {run.changes_refused} refused. '
            f'Cases: {run.cases_opened} opened, {run.cases_updated} added to. Findings thrown away: {run.findings_dropped}.')
        self.stdout.write(f'{run.calls} calls, {run.input_tokens} tokens in, {run.output_tokens} out, '
                          f'{run.cost_usd:.4f} US dollars.')
        if run.reason:
            self.stdout.write(f'Ended at: {run.reason}.')
        for code, count in run.codes.items():
            self.stdout.write(f'  {code}: {count}')
