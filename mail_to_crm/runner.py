"""One run over the captured mail: screen, read, check, pass on, remember.

Each message is stored completely in one transaction or not at all, so a run that stops halfway
leaves nothing behind and the next run goes on from there. The cost of a call is booked before
the call is made. No mail text goes into the log, the run or an error.
"""
from __future__ import annotations

import logging
from collections import Counter
from datetime import timedelta
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.db.models import F, Q, Sum
from django.utils import timezone

from mail_capture.models import MailMessage
from mail_capture.parse import match_key
from mail_to_crm import conf, screening
from mail_to_crm.claude_model import PRICES, REGIONS, ClaudeModel, ModelProblem, highest_cost
from mail_to_crm.handover import HandoverStopped, hand_over
from mail_to_crm.models import MailReadRun, MailReadState
from mail_to_crm.reading import PROMPT_VERSION, SCHEMA, SYSTEM, NotTheShape, check, context_for, model_input
from mail_to_crm.summary import ATTACHMENT, LIMIT, limit_code, remember_named, weight_of, write_summary

logger = logging.getLogger(__name__)

SCAN_CAP = 500  # messages looked at in one run, most of them without the model
PROBLEMS_IN_A_ROW = 3
UNSURE = ('service_unavailable', 'request_refused')  # the service, our account or the message: _Run._unsure
UNSURE_WAIT = timedelta(hours=1)  # before such a message is tried again
TOO_OLD_AT_ONCE = 200  # messages that grew too old, remembered in one run
_LOCK = 'reader'
_LIMITS = frozenset({'per_run', 'daily_messages', 'daily_usd'})
_COUNTERS = {'skipped': 'messages_skipped', 'for_person': 'messages_for_person', 'done': 'messages_done',
             'retry': 'messages_failed', 'gave_up': 'messages_failed', 'too_old': 'messages_for_person'}


def is_limit(code) -> bool:
    """Whether a run ended because a limit was reached, which is no fault."""
    return code in _LIMITS


class NotReady(Exception):
    """The reader may not run. ``problems`` says why, in plain English."""

    def __init__(self, problems):
        super().__init__(' '.join(problems))
        self.problems = problems


class _Stop(Exception):
    def __init__(self, code, outcome='stopped'):
        super().__init__(code)
        self.code, self.outcome = code, outcome


# ------------------------------------------------------------------ which messages


def _loaded():
    return MailMessage.objects.select_related('conversation').prefetch_related(
        'copies__mailbox', 'participants__contact', 'matches', 'conversation__matches')


def candidates(retries_first=0) -> list:
    """IDs of the messages to look at: new ones, then failed ones, then those whose answer may have changed.

    The last two groups start with the one looked at longest ago, so that no message holds up the others.
    ``retries_first``: so many of the failed ones come before the new ones, see _places_for_retries.
    """
    now = timezone.now()
    recent = conf.allowed_mail().filter(sent_at__gte=now - timedelta(days=conf.max_age_days()))
    fresh = recent.filter(mail_read_state__isnull=True)
    failed = recent.filter(mail_read_state__status='retry', mail_read_state__attempts__lt=conf.max_attempts()).exclude(
        mail_read_state__reason__in=UNSURE, mail_read_state__checked_at__gt=now - UNSURE_WAIT)
    waiting = recent.filter(Q(mail_read_state__status='for_person') | Q(
        mail_read_state__status='skipped', mail_read_state__reason='mailbox_not_allowed') | Q(
        mail_read_state__status='skipped', mail_read_state__reason='no_text', body_text__gt='')).exclude(
        Q(mail_read_state__reason__startswith=LIMIT)
        | Q(mail_read_state__reason__startswith=ATTACHMENT)  # these were read and are in the daily summary
        # Without its text the answer cannot change any more (MailMessage.text_expired).
        | Q(mail_read_state__status='for_person', capture_state='body', body_text__isnull=True))
    looked_at, found = 'mail_read_state__checked_at', []
    for rows, order, most in ((failed, looked_at, retries_first), (fresh, 'sent_at', SCAN_CAP), (failed, looked_at, SCAN_CAP),
                              (waiting, looked_at, SCAN_CAP)):
        rows = rows.exclude(pk__in=found[:retries_first]).order_by(order, 'pk').values_list('pk', order).distinct()
        found += [row[0] for row in rows[:min(most, SCAN_CAP - len(found))]]
    return found


def _places_for_retries(limits, before) -> int:
    """A fifth of a run, and at least one place, goes to failed messages first. When there is always more new
    mail than the limits allow, a failed one would otherwise grow too old without a second try. As they come
    first in the run, they also get the first places that the daily limit has left.

    None after a run that the service or the account ended: then new mail shows first whether it works again.
    """
    return 0 if before is not None and before.reason in UNSURE else max(1, limits.per_run // 5)


def preview() -> list:
    """What a run would do: (message, status, reason, highest cost or None). Writes nothing and asks no model."""
    rules, rows = screening.current_rules(), []
    model, region = conf.model_name(), conf.region()
    for pk in candidates():
        message = _loaded().filter(pk=pk).first()
        if message is None:
            continue
        screened, cost = screening.screen(message, rules), None
        if screened.status == screening.READ and model in PRICES and region in REGIONS:
            text = model_input(message, screened.company, context_for(message, screened.company, screened.text), screened.text)
            cost = highest_cost(model, region, SYSTEM, text, SCHEMA)
        rows.append((message, screened.status, screened.reason, cost))
    return rows


# ------------------------------------------------------------------ one run at a time


def _start(limits) -> MailReadRun:
    """A new run, or NotReady while another one is going. A run that went silent is closed first."""
    silent = timezone.now() - max(timedelta(minutes=15), timedelta(seconds=4 * limits.timeout))
    MailReadRun.objects.filter(lock=_LOCK, updated_at__lt=silent).update(
        lock=None, outcome='interrupted', reason='went_silent', finished_at=timezone.now())
    try:
        with transaction.atomic():
            return MailReadRun.objects.create(lock=_LOCK, model=conf.model_name(), prompt_version=PROMPT_VERSION)
    except IntegrityError:
        raise NotReady(['Another run is going on right now.']) from None


class _Run:
    def __init__(self, run, user, model, limits):
        self.run, self.user, self.model, self.limits = run, user, model, limits
        self.rules = screening.current_rules()
        self.codes, self.in_a_row = Counter(), 0
        self.suspects, self.answered = [], False
        self.forgotten = []  # messages that _too_old could not remember
        # The last runs that asked the model: one that did not says nothing about the service.
        last = list(MailReadRun.objects.exclude(pk=run.pk).filter(calls__gt=0).order_by('-started_at')[:PROBLEMS_IN_A_ROW])
        before = last[0] if last else None
        down = before is not None and before.reason in UNSURE
        # After a run that ended like this, one more message is enough to see that nothing has changed.
        self.patience = 1 if down else PROBLEMS_IN_A_ROW
        # After several such runs one an hour, or a long outage would use up the daily limit.
        long_down = len(last) == PROBLEMS_IN_A_ROW and all(one.reason in UNSURE for one in last)
        self.still_down = before.reason if long_down and before.updated_at > timezone.now() - UNSURE_WAIT else ''
        self.places_for_retries = _places_for_retries(limits, before)

    # -------------------------------------------------------------- booking

    def _save(self, **more):
        self.run.codes = dict(sorted(self.codes.items()))
        for name, value in more.items():
            setattr(self.run, name, getattr(self.run, name) + value)
        self.run.save(update_fields=[*more, 'codes', 'updated_at'])

    def _still_ours(self):
        """Stops a run that was taken for dead and replaced. Inside a transaction it also keeps others out."""
        rows = MailReadRun.objects.filter(pk=self.run.pk, lock=_LOCK)
        if transaction.get_connection().in_atomic_block:
            rows = rows.select_for_update()
        if not rows.values_list('pk', flat=True):
            raise _Stop('replaced_by_another_run', 'interrupted')

    def _book(self, text) -> Decimal:
        """Reserves the highest cost of one call, or stops at a limit."""
        self._still_ours()
        if self.still_down:
            raise _Stop(self.still_down)
        if self.run.calls >= self.limits.per_run:
            raise _Stop('per_run', 'ok')
        used = MailReadRun.objects.filter(updated_at__gte=timezone.now() - timedelta(hours=24)).aggregate(
            calls=Sum('calls'), cost=Sum('cost_usd'))
        cost = self.model.highest_cost(SYSTEM, text, SCHEMA)
        if (used['calls'] or 0) >= self.limits.daily_messages:
            raise _Stop('daily_messages')
        if cost > self.limits.daily_usd:
            raise HandoverStopped('person', 'dearer_than_daily_limit')  # or it would hold up all mail after it
        if (used['cost'] or 0) + cost > self.limits.daily_usd:
            raise _Stop('daily_usd')
        self._save(calls=1, cost_usd=cost)
        return cost

    def _settle(self, message, status, reason='', attempt=False, count=False, unknown_sender_at=None):
        """Remember where this message stands. The same answer as last time is not counted again, unless ``count``."""
        before = MailReadState.objects.filter(pk=message.pk).first()
        attempts = (before.attempts if before else 0) + (1 if attempt else 0)
        if status == 'retry' and attempts >= conf.max_attempts():
            status = 'gave_up'
        same = before is not None and (before.status, before.reason) == (status, reason[:40])
        told = before is not None and weight_of(reason[:40]) <= before.reported_weight  # or it is listed again
        MailReadState.objects.update_or_create(message_id=message.pk, defaults={
            'status': status, 'reason': reason[:40], 'attempts': attempts, 'checked_at': timezone.now(), 'run': self.run,
            'reported_at': before.reported_at if told else None, 'unknown_sender_at': unknown_sender_at})
        if attempt or count or not same:
            if reason:
                self.codes[reason[:40]] += 1
            self._save(**{_COUNTERS[status]: 1})

    # -------------------------------------------------------------- one message

    def _ask(self, message, screened):
        """The model's answer for one message, booked and paid."""
        context = context_for(message, screened.company, screened.text)
        text = model_input(message, screened.company, context, screened.text)
        booked = self._book(text)
        try:
            answer = self.model.read(SYSTEM, text, SCHEMA)
        except ModelProblem as problem:
            self._save(input_tokens=problem.input_tokens, output_tokens=problem.output_tokens,
                       cost_usd=Decimal(0) if problem.cost is None else problem.cost - booked)
            raise
        self._save(input_tokens=answer.input_tokens, output_tokens=answer.output_tokens, cost_usd=answer.cost - booked)
        self.answered, self.patience = True, PROBLEMS_IN_A_ROW
        self._blame_suspects()
        return check(answer.data, message, screened.company, context, screened)

    def _store(self, message, screened, findings):
        """Pass the findings on and remember it, all or nothing."""
        with transaction.atomic():
            self._still_ours()
            if not MailMessage.objects.select_for_update().filter(pk=message.pk).values_list('pk', flat=True):
                self.codes['purged_meanwhile'] += 1
                return
            fresh = _loaded().get(pk=message.pk)
            now = screening.screen(fresh, screening.current_rules(self.rules.known))
            if now.status != screening.READ:
                self._screened_out(fresh, now)
                return
            if (now.company, now.text, now.known_sender, now.proven) != (
                    screened.company, screened.text, screened.known_sender, screened.proven):
                self.codes['changed_meanwhile'] += 1  # read again next time
                return
            if not conf.enabled():
                raise _Stop('switched_off')
            if conf.account_problems(conf.reader_account()):
                raise _Stop('account_not_allowed')
            limited = not (now.known_sender and now.proven)  # anybody can write a known address as the sender
            letter = screening.attachment_code(fresh, now.parts[2])
            if findings.cases and limited and self._over_the_limit(fresh, now.company):
                if findings.changes:
                    self.codes['limit_held_changes'] += len(findings.changes)
                code = limit_code(findings.cases)
                if letter == 'attachment_contract' and 'contract' not in code:
                    code = 'limit_attachment_contract'
                self._settle(fresh, 'for_person', code)
                return
            passed = hand_over(self.user, fresh, now.company, now, findings, self.run.model)
            self.codes += passed.codes
            self.codes.update({f'dropped_{code}': count for code, count in findings.dropped.items()})
            self._save(**passed.counts, findings_dropped=sum(findings.dropped.values()))
            caused_a_case = passed.counts['cases_opened'] or passed.counts['cases_updated']
            # A case brings somebody to this mail, but perhaps about something else than a cancellation in an attachment.
            if caused_a_case and letter != 'attachment_contract':
                letter = ''
            self._settle(fresh, 'for_person' if letter else 'done', letter or passed.reason,
                         unknown_sender_at=now.company.pk if caused_a_case and limited else None)

    def _over_the_limit(self, message, company) -> bool:
        """Whether senders who are not both known and proven have caused enough cases for one day: this one, or all
        at this company. Another letter case or a +tag makes no other sender."""
        rows = MailReadState.objects.filter(unknown_sender_at__isnull=False,
                                            checked_at__gte=timezone.now() - timedelta(hours=24))
        senders = [match_key(address) for address in rows.values_list('message__from_address', flat=True)]
        return (senders.count(match_key(message.from_address)) >= conf.unknown_per_sender()
                or rows.filter(unknown_sender_at=company.pk).count() >= conf.unknown_per_company())

    def _screened_out(self, message, screened):
        self._settle(message, screened.status, screened.reason)

    def _failed(self, message, code):
        self._settle(message, 'retry', code, attempt=True)
        self.in_a_row += 1
        if self.in_a_row >= PROBLEMS_IN_A_ROW:
            raise _Stop('failed_in_a_row', 'error')

    def _unsure(self, message, code):
        """No answer, and the service, our account or this message can be the reason.

        The message goes to the back of the queue without an attempt and the next one is tried. Once one is
        answered, the messages before it were the reason and get their attempt. When several fail in a
        row it is the service or the account: the run ends and no message is blamed.
        """
        self._settle(message, 'retry', code, count=True)
        self.suspects.append((message.pk, code))
        if len(self.suspects) >= self.patience:
            raise _Stop(code)

    def _blame_suspects(self):
        rows = MailReadState.objects.filter(pk__in=[pk for pk, _ in self.suspects], status='retry')
        rows.update(attempts=F('attempts') + 1)
        rows.filter(attempts__gte=conf.max_attempts()).update(status='gave_up')
        self.suspects = []

    def finish(self):
        """No message is left. The service worked in this run, or nothing shows that it does."""
        if self.suspects and not self.answered:
            raise _Stop(self.suspects[-1][1])
        self._blame_suspects()

    def _settle_too_old(self, pk, checked):
        message = _loaded().filter(pk=pk).first()
        if message is None:
            return
        if not checked:
            self._settle(message, 'too_old', 'too_old_not_checked')
            return
        screened = screening.screen(message, self.rules)
        if screened.status == screening.SKIPPED:
            self._screened_out(message, screened)
        else:
            self._settle(message, 'too_old', screened.reason or 'too_old')

    def _too_old(self):
        """Remember mail nobody read in time, so that the summary names it. No model is asked.

        Mail that was too old already when the reader ran for the first time does not count, and private or
        automatic mail is put aside as always. A message whose check fails is named without it, and one that
        cannot even be remembered is left for the next run: neither costs the others their place.
        """
        age = timedelta(days=conf.max_age_days())
        first = MailReadRun.objects.order_by('started_at').values_list('started_at', flat=True).first()
        rows = conf.allowed_mail().filter(sent_at__gte=first - age, sent_at__lt=timezone.now() - age).filter(
            Q(mail_read_state__isnull=True) | Q(mail_read_state__status='retry'))
        for pk, _ in rows.order_by('sent_at', 'pk').values_list('pk', 'sent_at').distinct()[:TOO_OLD_AT_ONCE]:
            for checked in (True, False):
                codes = Counter(self.codes)
                try:
                    with transaction.atomic():
                        self._settle_too_old(pk, checked)
                    break
                except Exception as error:
                    logger.error('mail_to_crm: message %s, too old to be read, failed with %s', pk, type(error).__name__)
                    self._undone(codes)
            else:
                self.codes['too_old_failed'] += 1
                self.forgotten.append(pk)

    def daily_summary(self):
        """Tell a person about the mail nobody dealt with. A failure here changes nothing else about the run."""
        codes = Counter(self.codes)
        try:
            with transaction.atomic():
                self._still_ours()
                if not conf.enabled() or conf.account_problems(conf.reader_account()):
                    return
                self._too_old()
                told, named = write_summary(self.user, self.run, self.forgotten)
                self.codes.update(told)
        except _Stop:
            self._undone(codes)
        except Exception as error:
            logger.error('mail_to_crm: the daily summary failed with %s', type(error).__name__)
            self._undone(codes)
            self.codes['daily_summary_failed'] += 1
        else:
            failed = remember_named(named)
            if failed:
                self.codes['entry_not_marked'] += failed

    def one(self, pk):
        message = _loaded().filter(pk=pk).first()
        if message is None:
            return
        codes = Counter(self.codes)
        try:
            screened = screening.screen(message, self.rules)
            if screened.status != screening.READ:
                self._screened_out(message, screened)
                return
            self._store(message, screened, self._ask(message, screened))
            self.in_a_row = 0
        except ModelProblem as problem:
            if problem.attempt:
                self._failed(message, problem.code)
            if problem.unsure:
                self._unsure(message, problem.code)
            if problem.stop:
                raise _Stop(problem.code) from None
        except NotTheShape:
            self._failed(message, 'answer_not_usable')
        except HandoverStopped as stopped:
            self._undone(codes)
            if stopped.kind == 'stop':
                raise _Stop(stopped.code) from None
            if stopped.kind == 'retry':
                self._failed(message, stopped.code)
            else:
                self._settle(message, 'skipped' if stopped.kind == 'final' else 'for_person', stopped.code)
        except _Stop:
            self._undone(codes)
            raise
        except Exception as error:
            # The class only: a database error can carry what was being stored.
            logger.error('mail_to_crm: message %s failed with %s', pk, type(error).__name__)
            self._undone(codes)
            self._failed(message, f'error_{type(error).__name__}')

    def _undone(self, codes):
        """After a rollback the counts in memory are ahead of what is stored."""
        self.codes = codes
        self.run.refresh_from_db()


def run(model=None) -> MailReadRun:
    """Read the captured mail once, within the limits. Raises NotReady when it may not run."""
    problems = conf.problems()
    if problems:
        raise NotReady(problems)
    limits, user = conf.limits(), conf.reader_account()
    model = model or ClaudeModel(conf.model_name(), conf.api_key(), conf.region(), limits.timeout)
    row = _start(limits)
    outcome, reason, going = 'interrupted', 'interrupted', None
    try:
        going = _Run(row, user, model, limits)
        for pk in candidates(going.places_for_retries):
            going.one(pk)
        going.finish()
        outcome, reason = 'ok', ''
    except _Stop as stop:
        outcome, reason = stop.outcome, stop.code
        if is_limit(reason) and going.answered:
            going.finish()
    except Exception as error:
        logger.error('mail_to_crm: the run failed with %s', type(error).__name__)
        outcome, reason = 'error', f'error_{type(error).__name__}'[:40]
    finally:
        if going is not None and outcome != 'interrupted':
            going.daily_summary()
        MailReadRun.objects.filter(pk=row.pk, lock=_LOCK).update(
            lock=None, outcome=outcome, reason=reason, finished_at=timezone.now(), updated_at=timezone.now(),
            codes=dict(sorted(going.codes.items())) if going else {})
    row.refresh_from_db()
    return row


def try_again() -> int:
    """Give the messages that failed too often another chance. Returns how many."""
    return MailReadState.objects.filter(status='gave_up').update(status='retry', reason='', attempts=0)
