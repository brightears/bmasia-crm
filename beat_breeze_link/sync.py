"""Takes one part of Beat Breeze's hourly report. It can change nothing but the tables of this app."""
from __future__ import annotations

from django.db import transaction
from django.utils import timezone

from beat_breeze_link import changes, compare
from beat_breeze_link.models import BeatBreezeAccount, BeatBreezeEvent, BeatBreezeSyncState
from beat_breeze_link.payload import Run


class OutOfOrder(Exception):
    """A part of an older run, or one that leaves a gap. Beat Breeze starts again with part 1."""


def _check_order(state, run: Run) -> None:
    if state.run == run.id:
        if run.parts != state.parts or run.part > state.parts_received + 1:
            raise OutOfOrder
        state.parts_received = max(state.parts_received, run.part)
        return
    if run.part != 1 or (state.run_generated_at and run.generated_at <= state.run_generated_at):
        raise OutOfOrder
    state.run, state.run_generated_at, state.parts, state.parts_received = run.id, run.generated_at, run.parts, 1


def _store(state, run, rows):
    known = {row.pk: row for row in BeatBreezeAccount.objects.filter(pk__in=[row['id'] for row in rows])}
    events, accounts = [], []
    for row in rows:
        account = known.get(row['id'])
        found = []
        if account is None:
            account = BeatBreezeAccount(id=row['id'])
            kind, text = changes.new_account(row)
            found.append((kind, text, row['signed_up_at'] if kind == 'signed_up' else run.generated_at))
        else:
            if account.gone_at:
                found.append(('back', 'Beat Breeze reports this account again', run.generated_at))
            before = {name: getattr(account, name) for name in row}
            found += [(*change, run.generated_at) for change in changes.between(before, row)]
        for name, value in row.items():
            setattr(account, name, value)
        account.gone_at, account.last_run, account.last_seen_at = None, run.id, run.generated_at
        account.save()
        accounts.append(account)
        if state.baseline_at:
            events += [BeatBreezeEvent(account=account, kind=kind, summary=text[:400], occurred_at=when)
                       for kind, text, when in found]
    BeatBreezeEvent.objects.bulk_create(events)
    return accounts


def _finish(state, run):
    """All parts are here: what is missing from them is no longer a client account in Beat Breeze."""
    gone = list(BeatBreezeAccount.objects.filter(gone_at=None).exclude(last_run=run.id))
    BeatBreezeAccount.objects.filter(pk__in=[row.pk for row in gone]).update(gone_at=run.generated_at)
    if state.baseline_at:
        BeatBreezeEvent.objects.bulk_create([
            BeatBreezeEvent(account=row, kind='gone', occurred_at=run.generated_at,
                            summary='Closed or no longer a client account in Beat Breeze') for row in gone])
    state.baseline_at = state.baseline_at or run.generated_at
    state.completed_at = timezone.now()


def receive(run: Run, rows: list[dict]) -> tuple[list[dict], bool]:
    """Returns the CRM's side of each account, and whether the run is complete."""
    with transaction.atomic():
        BeatBreezeSyncState.objects.get_or_create(pk=BeatBreezeSyncState.ROW)
        state = BeatBreezeSyncState.objects.select_for_update().get(pk=BeatBreezeSyncState.ROW)
        already_complete = state.run == run.id and state.parts_received == state.parts
        _check_order(state, run)
        accounts = _store(state, run, rows)
        complete = state.parts_received == state.parts
        if complete and not already_complete:
            _finish(state, run)
        state.save()
    sides = compare.crm_sides(accounts)
    return [{'id': str(row.pk), 'crm': compare.answer(row, sides.get(row.pk))} for row in accounts], complete
