"""The version before the sales overview must be able to add a deal to the new table.

During a deploy, and after a rollback, the old code writes to the new schema and does not
name the new columns, so each of them needs a value from the database itself.
"""
from importlib import import_module

import pytest
from django.db import connection, migrations, models

from crm_app.models import Opportunity
from crm_app.tests.factories import CompanyFactory

NEW_COLUMNS = {'deal_kind', 'market', 'zone_count', 'is_partner', 'partner_company_id', 'currency',
               'lost_reason', 'duplicate_of_id', 'next_step'}


@pytest.mark.django_db
def test_the_old_code_can_add_a_deal():
    first = Opportunity.objects.create(company=CompanyFactory(), name='Written by the old code')
    fields = [f for f in Opportunity._meta.concrete_fields if f.column not in NEW_COLUMNS]
    assert len(fields) == len(Opportunity._meta.concrete_fields) - len(NEW_COLUMNS)
    quote, table = connection.ops.quote_name, Opportunity._meta.db_table
    first_id = Opportunity._meta.pk.get_db_prep_value(first.pk, connection)
    new_id = Opportunity._meta.pk.get_db_prep_value(Opportunity().pk, connection)
    names = [quote(f.column) for f in fields]
    values = ['%s' if f.primary_key else quote(f.column) for f in fields]
    with connection.cursor() as cursor:
        cursor.execute(
            f'INSERT INTO {quote(table)} ({", ".join(names)}) SELECT {", ".join(values)} '
            f'FROM {quote(table)} WHERE id = %s', [new_id, first_id])
    added = Opportunity.objects.exclude(pk=first.pk).get()
    assert (added.deal_kind, added.market, added.currency, added.lost_reason, added.next_step) == ('',) * 5
    assert (added.is_partner, added.zone_count, added.duplicate_of_id) == (False, None, None)


def test_every_column_the_migration_adds_is_optional_in_the_database():
    operations = import_module('crm_app.migrations.0110_sales_overview_fields').Migration.operations
    added = [op for op in operations if isinstance(op, migrations.AddField)]
    assert len(added) == len(NEW_COLUMNS)
    assert [op.name for op in added if not op.field.null and op.field.db_default is models.NOT_PROVIDED] == []


def test_a_new_deal_has_plain_values_before_it_is_saved():
    deal = Opportunity()
    assert (deal.deal_kind, deal.market, deal.currency, deal.lost_reason, deal.next_step) == ('',) * 5
    assert deal.is_partner is False
