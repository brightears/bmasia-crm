import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  Alert, Box, Button, Chip, InputAdornment, Paper, Skeleton, Table, TableBody, TableCell, TableContainer, TableHead, TablePagination,
  TableRow, TextField, Typography,
} from '@mui/material';
import { Add, CampaignOutlined, Search } from '@mui/icons-material';
import { Link as RouterLink, useNavigate } from 'react-router-dom';
import { EmailCampaign } from '../types';
import ApiService from '../services/api';
import { EmptyState, FilterSelect, PageHeader } from '../components/ui';
import { useMissingPage } from '../hooks/useMissingPage';
import { ROWS_PER_PAGE_OPTIONS, useListState } from '../hooks/useListState';
import { useListSearchBox } from '../hooks/useListSearchBox';
import { formatDateTime } from '../theme';
import { ALL_CAMPAIGN_TYPES, CAMPAIGN_STATUSES, campaignTone } from '../utils/campaigns';
import { logApiError } from '../utils/logApiError';

const ALL = { value: '', label: 'All' };
const TYPES = [ALL, ...ALL_CAMPAIGN_TYPES];
const STATUSES = [ALL, ...CAMPAIGN_STATUSES];
const hideBelowMd = { display: { xs: 'none', md: 'table-cell' } };
const hideBelowSm = { display: { xs: 'none', sm: 'table-cell' } };

const Campaigns: React.FC = () => {
  const navigate = useNavigate();
  const [campaigns, setCampaigns] = useState<EmailCampaign[]>([]);
  const [totalCount, setTotalCount] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  // Search, filters and page live in the address, so Back returns to the same view.
  const list = useListState({ q: '', status: '', type: '', page: 0, size: 25 }, { status: STATUSES.map((s) => s.value), type: TYPES.map((t) => t.value) });
  const { q, status, type, page, size } = list.values;
  const setFilter = (key: 'q' | 'status' | 'type') => (value: string) => { list.set(key, value); list.set('page', 0); };
  const searchBox = useListSearchBox(q, setFilter('q'));
  const filtersActive = Boolean(q || status || type);

  const latest = useRef(0);
  const showPageBefore = useMissingPage(totalCount, size, (previous) => list.set('page', previous));
  const load = useCallback(async () => {
    const request = ++latest.current;
    setLoading(true);
    setError('');
    try {
      const response = await ApiService.getCampaigns({
        page: page + 1, page_size: size, ...(q && { search: q }), ...(status && { status }), ...(type && { campaign_type: type }),
      });
      if (request !== latest.current) return;
      setCampaigns(response.results || []);
      setTotalCount(response.count || 0);
    } catch (err: any) {
      if (request !== latest.current) return;
      if (showPageBefore(err, page)) return;
      logApiError('Campaigns error:', err);
      setError('The campaigns could not be loaded.');
      setCampaigns([]);
    } finally {
      if (request === latest.current) setLoading(false);
    }
    // list.set keeps its identity
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [q, status, type, page, size]);
  useEffect(() => { load(); }, [load]);

  return (
    <Box>
      <PageHeader
        title="Campaigns" subtitle="One email to many contacts."
        actions={<Button variant="contained" startIcon={<Add />} component={RouterLink} to="/campaigns/new">New Campaign</Button>}
      />
      {error && <Alert severity="error" sx={{ mb: 2 }} action={<Button color="inherit" size="small" onClick={load}>Try again</Button>}>{error}</Alert>}
      <Paper sx={{ overflow: 'hidden' }}>
        <Box sx={{ p: 2, display: 'flex', gap: 1.5, flexWrap: 'wrap', borderBottom: 1, borderColor: 'divider' }}>
          <TextField
            sx={{ flex: '1 1 240px', maxWidth: { md: 380 } }} inputProps={{ 'aria-label': 'Search campaigns' }} placeholder="Search campaigns"
            value={searchBox.value} onChange={(e) => searchBox.onChange(e.target.value)}
            InputProps={{ startAdornment: <InputAdornment position="start"><Search /></InputAdornment> }}
          />
          <FilterSelect label="Status" value={status} options={STATUSES} onChange={setFilter('status')} />
          <FilterSelect label="Type" value={type} options={TYPES} onChange={setFilter('type')} />
        </Box>
        <TableContainer sx={{ borderRadius: 0 }}>
          <Table aria-label="Campaigns">
            <TableHead>
              <TableRow>
                <TableCell>Campaign</TableCell>
                <TableCell sx={hideBelowMd}>Type</TableCell>
                <TableCell>Status</TableCell>
                <TableCell align="right" sx={hideBelowSm}>Recipients</TableCell>
                <TableCell align="right" sx={hideBelowSm}>Sent</TableCell>
                <TableCell align="right" sx={hideBelowMd}>Opened</TableCell>
                <TableCell align="right" sx={hideBelowMd}>Clicked</TableCell>
                <TableCell sx={hideBelowMd}>Send date</TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {loading && campaigns.length === 0 ? [0, 1, 2, 3].map((i) => (
                <TableRow key={i}><TableCell colSpan={8}><Skeleton width={`${80 - i * 8}%`} /></TableCell></TableRow>
              )) : campaigns.length === 0 ? (
                <TableRow><TableCell colSpan={8}>
                  <EmptyState
                    icon={<CampaignOutlined />} title={filtersActive ? 'No campaigns match these filters' : 'No campaigns yet'}
                    description={filtersActive ? 'Try another word, status or type.' : 'Start one with New Campaign. It stays a draft until you send it.'}
                  />
                </TableCell></TableRow>
              ) : campaigns.map((campaign) => (
                <TableRow key={campaign.id} hover sx={{ cursor: 'pointer' }} onClick={() => navigate(`/campaigns/${campaign.id}`)}>
                  <TableCell>
                    <Typography sx={{ fontWeight: 600, fontSize: '0.875rem', overflowWrap: 'anywhere' }}>{campaign.name}</Typography>
                    <Typography variant="body2" color="text.secondary" sx={{ overflowWrap: 'anywhere' }}>{campaign.subject}</Typography>
                  </TableCell>
                  <TableCell sx={hideBelowMd}>{campaign.campaign_type_display}</TableCell>
                  <TableCell><Chip size="small" label={campaign.status_display} color={campaignTone(campaign.status)} /></TableCell>
                  <TableCell align="right" sx={hideBelowSm}>{campaign.recipients_count}</TableCell>
                  <TableCell align="right" sx={hideBelowSm}>{campaign.total_sent}</TableCell>
                  <TableCell align="right" sx={hideBelowMd}>{campaign.total_sent ? `${campaign.total_opened} (${campaign.open_rate.toFixed(0)}%)` : '—'}</TableCell>
                  <TableCell align="right" sx={hideBelowMd}>{campaign.total_sent ? `${campaign.total_clicked} (${campaign.click_rate.toFixed(0)}%)` : '—'}</TableCell>
                  <TableCell sx={hideBelowMd}>{formatDateTime(campaign.actual_send_date || campaign.scheduled_send_date) || '—'}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </TableContainer>
        <TablePagination
          component="div" rowsPerPageOptions={[...ROWS_PER_PAGE_OPTIONS]} count={totalCount} rowsPerPage={size}
          page={Math.min(page, Math.max(0, Math.ceil(totalCount / size) - 1))}
          onPageChange={(_, next) => list.set('page', next)}
          onRowsPerPageChange={(e) => { list.set('size', Number(e.target.value)); list.set('page', 0); }}
        />
      </Paper>
    </Box>
  );
};

export default Campaigns;
