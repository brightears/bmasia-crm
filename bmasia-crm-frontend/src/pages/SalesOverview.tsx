import React, { useEffect, useState } from 'react';
import { Alert, Box, Button, MenuItem, Skeleton, Tab, Tabs, TextField, Typography } from '@mui/material';
import { FileDownloadOutlined } from '@mui/icons-material';
import { useSearchParams } from 'react-router-dom';
import { PageHeader, SectionCard } from '../components/ui';
import { INDUSTRIES } from '../components/CompanyForm';
import BarRows from '../components/sales/BarRows';
import CountingNotes from '../components/sales/CountingNotes';
import { lateText } from '../components/sales/chartColors';
import DealRows from '../components/sales/DealRows';
import DealsLink from '../components/sales/DealsLink';
import FigureCard from '../components/sales/FigureCard';
import LinesTable from '../components/sales/LinesTable';
import MonthChart from '../components/sales/MonthChart';
import TargetsCard from '../components/sales/TargetsCard';
import { useAuth } from '../contexts/AuthContext';
import { OwnerTotalsData, SalesOverviewData, getSalesOverview } from '../services/salesOverview';
import { formatDate } from '../theme';
import { isOwner } from '../utils/access';
import { logApiError } from '../utils/logApiError';
import { MONTHS, VIEWS, deals, downloadCsv, moneyOf, overviewCsv, zones } from '../utils/salesView';

const twoColumns = (left = '1fr', right = '1fr') => ({
  display: 'grid', gap: 2.5, mb: 2.5, alignItems: 'start',
  gridTemplateColumns: { xs: 'minmax(0, 1fr)', lg: `minmax(0, ${left}) minmax(0, ${right})` },
});

/** Sales at a glance: what is open, won and lost, with a list of deals behind every figure. Read-only. An owner sees the totals only. */
const SalesOverview: React.FC = () => {
  const [params, setParams] = useSearchParams();
  const view = VIEWS.find((v) => v.key === params.get('view')) ?? VIEWS[0];
  const year = /^20\d\d$/.test(params.get('year') ?? '') ? (params.get('year') as string) : '';
  // An owner gets the totals only: no industries, no export, and no figure opens a list.
  const totalsOnly = isOwner(useAuth().user);
  const askedIndustry = totalsOnly ? null : params.get('industry');
  const industry = INDUSTRIES.some((i) => i.value === askedIndustry) || askedIndustry === 'not_set' ? (askedIndustry as string) : '';
  const [data, setData] = useState<SalesOverviewData | OwnerTotalsData | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  useEffect(() => {
    let current = true;
    setLoading(true);
    setError('');
    getSalesOverview({ ...view.scope, ...(year && { year }), ...(industry && { industry }) })
      .then((d) => current && setData(d))
      .catch((err) => {
        logApiError('Sales overview error:', err);
        if (current) setError('The sales figures could not be loaded. Reload the page to try again.');
      })
      .finally(() => current && setLoading(false));
    return () => {
      current = false;
    };
  }, [view, year, industry]);

  const choose = (key: string, value: string) => {
    const next = new URLSearchParams(params);
    if (value) next.set(key, value);
    else next.delete(key);
    setParams(next, { replace: true });
  };

  /** The parts about single deals, follow-ups and industries. An owner's answer has none. */
  const detail = data && data.visibility !== 'totals' ? data : null;

  const header = (
    <PageHeader
      title="Sales overview"
      subtitle={data ? `New business as of ${formatDate(data.as_of)}.${detail ? ' Every figure opens the deals behind it.' : ''}` : 'New business'}
      actions={!totalsOnly && (
        <Button
          variant="outlined"
          startIcon={<FileDownloadOutlined />}
          disabled={!detail || loading || !!error}
          onClick={() => detail && downloadCsv(`sales-overview-${view.key}-${detail.as_of}.csv`, overviewCsv(detail, view.label))}
        >
          Export CSV
        </Button>
      )}
    />
  );

  const filters = (
    <Box sx={{ mb: 2.5 }}>
      <Tabs
        value={view.key}
        onChange={(_e, key) => choose('view', key === 'all' ? '' : key)}
        variant="scrollable"
        scrollButtons="auto"
        allowScrollButtonsMobile
        aria-label="View"
        sx={{ borderBottom: 1, borderColor: 'divider', mb: 2, '& .MuiTab-root': { minWidth: 0, px: 1.5 } }}
      >
        {VIEWS.map((v) => <Tab key={v.key} value={v.key} label={v.label} />)}
      </Tabs>
      <Box sx={{ display: 'flex', gap: 1.5, flexWrap: 'wrap' }}>
        <TextField
          select size="small" label="Year" sx={{ minWidth: 110 }}
          value={data ? String(data.year) : ''}
          onChange={(e) => choose('year', e.target.value)}
        >
          {(data?.years ?? []).map((y) => <MenuItem key={y} value={String(y)}>{y}</MenuItem>)}
        </TextField>
        {!totalsOnly && <TextField
          select size="small" label="Industry" sx={{ minWidth: 200 }}
          value={industry}
          onChange={(e) => choose('industry', e.target.value)}
          SelectProps={{ displayEmpty: true }}
          InputLabelProps={{ shrink: true }}
        >
          <MenuItem value="">All industries</MenuItem>
          {INDUSTRIES.map((i) => <MenuItem key={i.value} value={i.value}>{i.label}</MenuItem>)}
          <MenuItem value="not_set">Industry not set</MenuItem>
        </TextField>}
      </Box>
    </Box>
  );

  if (!data) {
    return (
      <Box>
        {header}
        {filters}
        {error ? <Alert severity="error">{error}</Alert> : (
          <Box sx={{ display: 'grid', gap: 2.5, gridTemplateColumns: 'repeat(auto-fit, minmax(200px, 1fr))' }} aria-busy="true">
            {[1, 2, 3, 4].map((i) => <Skeleton key={i} variant="rounded" height={150} />)}
          </Box>
        )}
      </Box>
    );
  }

  const { totals, won_previous: before, won_previous_year: beforeAll } = data;
  const y = data.year;
  const month = totals.won_month && `${MONTHS[Number(data.as_of.slice(5, 7)) - 1]}`;
  const until = data.visibility === 'totals' ? data.previous_until : before.filters?.closed_until;
  const comparison = until
    ? <><DealsLink cell={before} label={`Won in ${y - 1} up to the same day`} /> by {formatDate(until)}</>
    : <><DealsLink cell={beforeAll} label={`Won in ${y - 1}`} /> in {y - 1}</>;
  const viaPartner = view.key === 'all' || view.key === 'partners' ? detail?.via_partner : undefined;
  const nothing = !totals.open.count && !totals.decided.count;

  return (
    <Box>
      {header}
      {filters}
      {error && <Alert severity="error" sx={{ mb: 2.5 }}>{error}</Alert>}
      {data.visibility === 'own' && (
        <Alert severity="info" sx={{ mb: 2.5 }}>These are the figures of the deals you own, not of the whole company.</Alert>
      )}
      <Box aria-busy={loading} sx={{ opacity: loading ? 0.55 : 1, transition: 'opacity 120ms' }}>
        {nothing && (
          <Alert severity="info" sx={{ mb: 2.5 }}>
            {view.key === 'signups' ? 'No self sign-ups are recorded yet. A deal appears here once its lead source is “Self sign-up”.'
              : view.key === 'partners' ? 'No reseller or partner deals are recorded yet. A deal appears here once it is marked as a reseller or partner.'
              : `No open deals, and none won or lost in ${y}, are recorded for this choice.`}
          </Alert>
        )}

        <Box sx={{ display: 'grid', gap: 2.5, mb: 2.5, gridTemplateColumns: { xs: 'repeat(2, minmax(0, 1fr))', md: 'repeat(auto-fit, minmax(180px, 1fr))' } }}>
          <FigureCard
            label="Open deals"
            figure={<DealsLink cell={totals.open} label="Open deals" />}
            lines={moneyOf(totals.open)}
            notes={[totals.open.value_missing > 0 && `${deals(totals.open.value_missing)} without a value`]}
          />
          <FigureCard
            label={`Won in ${y}`}
            figure={<DealsLink cell={totals.won} label={`Won in ${y}`} />}
            lines={moneyOf(totals.won)}
            notes={[
              totals.won_month && <><DealsLink cell={totals.won_month} label={`Won in ${month}`} /> in {month}</>,
              comparison,
            ]}
          />
          <FigureCard
            label={`Zones won in ${y}`}
            figure={<DealsLink cell={totals.won} label={`Zones won in ${y}`}>{totals.won.zones.toLocaleString('en-US')}</DealsLink>}
            notes={[
              totals.won.zones_missing > 0 && `${deals(totals.won.zones_missing)} without a zone count`,
              until ? `${zones(before.zones)} by ${formatDate(until)}` : `${zones(beforeAll.zones)} in ${y - 1}`,
            ]}
          />
          <FigureCard
            label={`Lost in ${y}`}
            figure={<DealsLink cell={totals.lost} label={`Lost in ${y}`} />}
            lines={moneyOf(totals.lost)}
          />
          <FigureCard
            label={`Win rate ${y}`}
            figure={data.win_rate === null ? '—' : (
              <DealsLink cell={totals.decided} label={`Won and lost in ${y}`}>{data.win_rate}%</DealsLink>
            )}
            notes={[data.win_rate === null ? `Nothing won or lost in ${y}` : `${totals.won.count} won of ${totals.decided.count} closed`]}
          />
        </Box>

        {data.lines.length > 0 && (
          <SectionCard title="By product and market" disablePadding sx={{ mb: 2.5 }}>
            <LinesTable lines={data.lines} separate={data.separate} year={y} />
          </SectionCard>
        )}

        <Box sx={twoColumns('2fr', '1fr')}>
          <MonthChart data={data} />
          <Box sx={{ display: 'grid', gap: 2.5 }}>
            <TargetsCard targets={data.targets} year={y} />
            {viaPartner && (
              <SectionCard title="Brought in by a partner" subtitle="Customers a reseller or partner sent us">
                {viaPartner.open.count + viaPartner.won.count === 0 ? (
                  <Typography color="text.secondary">No deal names the partner who brought it in.</Typography>
                ) : (
                  <Typography>
                    <DealsLink cell={viaPartner.open} label="Open, brought in by a partner" sx={{ fontWeight: 600 }} /> open,{' '}
                    <DealsLink cell={viaPartner.won} label="Won, brought in by a partner" sx={{ fontWeight: 600 }} /> won in {y}
                  </Typography>
                )}
              </SectionCard>
            )}
          </Box>
        </Box>

        <Box sx={twoColumns()}>
          <SectionCard title="Open deals by stage">
            {totals.open.count === 0 ? <Typography color="text.secondary">No open deals.</Typography> : (
              <BarRows context="Open" rows={data.stages.map((s) => ({ key: s.stage, label: s.stage, cell: s.cell }))} />
            )}
          </SectionCard>
          <SectionCard title={`Why deals were lost in ${y}`}>
            {data.lost_reasons.length === 0 ? <Typography color="text.secondary">No deal was lost in {y}.</Typography> : (
              <BarRows context="Lost" rows={data.lost_reasons.map((r) => ({ ...r, label: r.label || 'No reason recorded' }))} />
            )}
          </SectionCard>
        </Box>

        {detail && <Box sx={twoColumns()}>
          <SectionCard title="Biggest open deals">
            {detail.biggest.length === 0 && <Typography color="text.secondary">No open deal has a value recorded.</Typography>}
            {detail.biggest.map((b, i) => (
              <Box key={b.currency} sx={{ mt: i ? 3 : 0 }}>
                <Typography variant="body2" color="text.secondary" sx={{ mb: 1.25 }}>
                  In {b.currency}, {Math.min(b.deals.length, b.cell.count)} of{' '}
                  <DealsLink cell={b.cell} label={`Open in ${b.currency}`}>{deals(b.cell.count)}</DealsLink>
                </Typography>
                <DealRows deals={b.deals} detail={(d) => [d.stage, d.owner_name || 'No owner'].join(', ')} />
              </Box>
            ))}
          </SectionCard>
          <SectionCard title="Overdue follow-ups">
            {detail.overdue.cell.count === 0 ? <Typography color="text.secondary">No follow-up is overdue.</Typography> : (
              <>
                <Typography variant="body2" color="text.secondary" sx={{ mb: 1.25 }}>
                  Oldest first, {detail.overdue.deals.length} of{' '}
                  <DealsLink cell={detail.overdue.cell} label="Overdue follow-ups">{deals(detail.overdue.cell.count)}</DealsLink>
                </Typography>
                <DealRows
                  deals={detail.overdue.deals}
                  detail={(d) => (
                    <>
                      <Box component="span" sx={{ color: lateText }}>
                        Due {formatDate(d.follow_up_date)}, {d.days_overdue} {d.days_overdue === 1 ? 'day' : 'days'} late
                      </Box>
                      {`, ${d.owner_name || 'no owner'}`}
                    </>
                  )}
                />
              </>
            )}
            {detail.no_follow_up.count > 0 && (
              <Typography variant="body2" color="text.secondary" sx={{ mt: 2 }}>
                <DealsLink cell={detail.no_follow_up} label="Open without a follow-up date">{deals(detail.no_follow_up.count)}</DealsLink> open with no follow-up date at all.
              </Typography>
            )}
          </SectionCard>
        </Box>}

        <Box sx={twoColumns()}>
          {detail && !industry && (
            <SectionCard title={`Won in ${y} by industry`}>
              {detail.industries.length === 0 ? <Typography color="text.secondary">No deal was won in {y}.</Typography> : (
                <BarRows context="Won" rows={detail.industries.map((r) => ({ ...r, label: r.label || 'Industry not set' }))} />
              )}
            </SectionCard>
          )}
          <CountingNotes data={data} />
        </Box>
      </Box>
    </Box>
  );
};

export default SalesOverview;
