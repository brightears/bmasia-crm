import React, { useEffect, useMemo, useState } from 'react';
import {
  Alert, Box, Button, Chip, InputAdornment, Link, Paper, Skeleton, Table, TableBody, TableCell, TableContainer, TableHead, TableRow,
  TextField, Typography,
} from '@mui/material';
import { FileDownloadOutlined, Search } from '@mui/icons-material';
import { Link as RouterLink, useSearchParams } from 'react-router-dom';
import { EmptyState, PageHeader, ProductChip } from '../components/ui';
import { INDUSTRIES } from '../components/CompanyForm';
import { lateText } from '../components/sales/chartColors';
import { dealValue } from '../components/sales/DealRows';
import { DEAL_KIND_OPTIONS, MARKET_OPTIONS, optionLabel } from '../constants/entities';
import { useListReturnPath } from '../hooks/listReturn';
import { SalesDeal, SalesDealsData, getSalesDeals } from '../services/salesOverview';
import { formatDate, statusTone } from '../theme';
import { logApiError } from '../utils/logApiError';
import { deals, dealsCsv, downloadCsv, filterLabels, filtersFrom, listTitle, missingNote, moneyOf, zones } from '../utils/salesView';

const wide = { display: { xs: 'none', md: 'table-cell' } };
const industryLabel = (key: string) => INDUSTRIES.find((i) => i.value === key)?.label ?? key;

/** The date and remark that matter for this deal: when it closed and why, or when to follow up. */
const DateCell: React.FC<{ deal: SalesDeal }> = ({ deal }) => {
  if (deal.stage === 'Won' || deal.stage === 'Lost') {
    return (
      <>
        {deal.actual_close_date ? formatDate(deal.actual_close_date) : 'No closing date'}
        {deal.stage === 'Lost' && (
          <Typography variant="body2" color="text.secondary">{deal.lost_reason_label || 'No reason recorded'}</Typography>
        )}
      </>
    );
  }
  if (!deal.follow_up_date) return <Typography variant="body2" color="text.secondary">No follow-up date</Typography>;
  return (
    <>
      {formatDate(deal.follow_up_date)}
      {deal.days_overdue !== null && (
        <Typography variant="body2" sx={{ color: lateText }}>{deal.days_overdue} {deal.days_overdue === 1 ? 'day' : 'days'} late</Typography>
      )}
    </>
  );
};

/** The deals behind a figure on the Sales overview. The address holds the filters, so a list can be shared as a link. */
const SalesDeals: React.FC = () => {
  const [params, setParams] = useSearchParams();
  const address = params.toString();
  const filters = useMemo(() => filtersFrom(new URLSearchParams(address)), [address]);
  const overviewPath = useListReturnPath('/sales');
  const [backTo] = useState(overviewPath); // typing in the search box replaces the address and would lose it
  const [text, setText] = useState(filters.q ?? '');
  const [data, setData] = useState<SalesDealsData | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  useEffect(() => {
    let current = true;
    setLoading(true);
    setError('');
    getSalesDeals(filters)
      .then((d) => current && setData(d))
      .catch((err) => {
        logApiError('Sales deals error:', err);
        if (!current) return;
        setData(null);
        setError(err.response?.data?.error ? `This list could not be opened: ${err.response.data.error}.` : 'The deals could not be loaded. Reload the page to try again.');
      })
      .finally(() => current && setLoading(false));
    return () => {
      current = false;
    };
  }, [filters]);

  useEffect(() => {
    if (text.trim() === (filters.q ?? '')) return undefined;
    const timer = setTimeout(() => {
      const next = new URLSearchParams(address);
      if (text.trim()) next.set('q', text.trim());
      else next.delete('q');
      setParams(next, { replace: true });
    }, 300);
    return () => clearTimeout(timer);
  }, [text, filters.q, address, setParams]);

  const title = listTitle(filters);
  const total = data?.total;
  const apart = filters.section === 'renewals' || filters.section === 'prospects';

  return (
    <Box>
      <PageHeader
        breadcrumbs={[{ label: 'Sales overview', to: backTo }, { label: title }]}
        title={title}
        meta={filterLabels(filters, industryLabel).map((label) => <Chip key={label} label={label} size="small" />)}
        actions={
          <Button
            variant="outlined"
            startIcon={<FileDownloadOutlined />}
            disabled={!data?.deals.length || loading}
            onClick={() => data && downloadCsv(`sales-deals-${data.as_of}.csv`, dealsCsv(data.deals))}
          >
            Export CSV
          </Button>
        }
      />

      {error && <Alert severity="error" sx={{ mb: 2.5 }}>{error}</Alert>}
      {!data && loading && <Skeleton variant="rounded" height={240} />}

      {data && total && (
        <Paper aria-busy={loading} sx={{ overflow: 'hidden', opacity: loading ? 0.55 : 1, transition: 'opacity 120ms' }}>
          <Box sx={{ p: 2, display: 'flex', flexWrap: 'wrap', gap: 2, justifyContent: 'space-between', alignItems: 'center', borderBottom: 1, borderColor: 'divider' }}>
            <Box>
              <Typography sx={{ fontWeight: 600, fontVariantNumeric: 'tabular-nums' }}>
                {[deals(total.count), zones(total.zones), ...moneyOf(total)].join(', ')}
              </Typography>
              <Typography variant="body2" color="text.secondary">
                {[
                  missingNote(total),
                  data.visibility === 'own' && 'only deals you own',
                  !apart && 'renewals, prospecting leads and duplicates left out',
                ].filter(Boolean).join('; ').replace(/^./, (c) => c.toUpperCase())}
              </Typography>
            </Box>
            <TextField
              size="small"
              placeholder="Search in this list"
              value={text}
              onChange={(e) => setText(e.target.value)}
              inputProps={{ 'aria-label': 'Search in this list' }}
              InputProps={{ startAdornment: <InputAdornment position="start"><Search /></InputAdornment> }}
            />
          </Box>
          {data.deals.length === 0 ? (
            <EmptyState icon={<Search />} title="No deals here" description={filters.q ? 'No deal in this list matches the search.' : 'Nothing is recorded for these filters.'} />
          ) : (
            <TableContainer>
              <Table aria-label={title}>
                <TableHead>
                  <TableRow>
                    <TableCell>Deal</TableCell>
                    <TableCell sx={wide}>Product</TableCell>
                    <TableCell sx={wide}>Market</TableCell>
                    <TableCell sx={wide}>Stage</TableCell>
                    <TableCell align="right">Value</TableCell>
                    <TableCell align="right" sx={wide}>Zones</TableCell>
                    <TableCell sx={{ display: { xs: 'none', lg: 'table-cell' } }}>Owner</TableCell>
                    <TableCell>{filters.outcome && filters.outcome !== 'open' ? 'Closed' : 'Follow-up'}</TableCell>
                  </TableRow>
                </TableHead>
                <TableBody>
                  {data.deals.map((d) => (
                    <TableRow key={d.id} sx={{ '& td': { verticalAlign: 'top' } }}>
                      <TableCell sx={{ maxWidth: 360 }}>
                        <Link component={RouterLink} to={`/opportunities/${d.id}`} underline="hover" sx={{ color: 'text.primary', fontWeight: 600, overflowWrap: 'anywhere' }}>
                          {d.name}
                        </Link>
                        <Typography variant="body2" color="text.secondary">
                          {[d.company_name, d.country].filter(Boolean).join(', ')}
                        </Typography>
                        {d.partner_name && <Typography variant="body2" color="text.secondary">Brought in by {d.partner_name}</Typography>}
                        {d.kind === 'expansion' && <Typography variant="body2" color="text.secondary">{optionLabel(DEAL_KIND_OPTIONS, d.kind)}</Typography>}
                      </TableCell>
                      <TableCell sx={wide}>
                        {d.product ? <ProductChip value={d.product} /> : <Typography variant="body2" color="text.secondary">Not set</Typography>}
                      </TableCell>
                      <TableCell sx={wide}>{optionLabel(MARKET_OPTIONS, d.market)}</TableCell>
                      <TableCell sx={wide}><Chip label={d.stage} size="small" color={statusTone(d.stage)} /></TableCell>
                      <TableCell align="right" sx={{ whiteSpace: 'nowrap', fontVariantNumeric: 'tabular-nums' }}>{dealValue(d)}</TableCell>
                      <TableCell align="right" sx={wide}>{d.zone_count ?? '—'}</TableCell>
                      <TableCell sx={{ display: { xs: 'none', lg: 'table-cell' } }}>{d.owner_name || 'No owner'}</TableCell>
                      <TableCell><DateCell deal={d} /></TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </TableContainer>
          )}
        </Paper>
      )}
    </Box>
  );
};

export default SalesDeals;
