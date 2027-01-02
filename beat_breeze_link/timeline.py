"""Shows what changed in Beat Breeze in the history of the linked clients."""
from beat_breeze_link import conf
from beat_breeze_link.models import BeatBreezeEvent
from crm_app import timeline

ACTOR = {'id': None, 'name': 'Beat Breeze', 'kind': 'system'}


class BeatBreezeSource(timeline.RowSource):
    key = 'beat_breeze'
    category = 'beat_breeze'
    model = BeatBreezeEvent
    time_field = 'occurred_at'
    company_path = 'account__links__company'
    search_fields = ('summary', 'account__name')
    select_related = ('account',)
    visibility = (('crm_app.views.CompanyViewSet', 'account__links__company'),)

    def available(self, ctx):
        return conf.enabled() and super().available(ctx)

    def to_event(self, row, ctx):
        return self.event(row, ctx, type=f'beat_breeze_{row.kind}', title=row.summary,
                          actor=ACTOR,
                          extra={'account': row.account.name, 'kind_label': row.get_kind_display()})


def register():
    if timeline.registry.get(BeatBreezeSource.key) is None:
        timeline.registry.register(BeatBreezeSource())
