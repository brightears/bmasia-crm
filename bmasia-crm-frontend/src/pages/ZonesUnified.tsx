import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  Alert, Box, Button, Chip, IconButton, InputAdornment, Link, Paper, Skeleton, Snackbar, Tab, Table, TableBody, TableCell, TableContainer,
  TableHead, TablePagination, TableRow, Tabs, TextField, Tooltip, Typography,
} from '@mui/material';
import { Add, DeleteOutline, Search, SpeakerGroupOutlined } from '@mui/icons-material';
import { formatDistanceToNow } from 'date-fns';
import { Link as RouterLink, useNavigate } from 'react-router-dom';
import apiService from '../services/api';
import CompanyFilter from '../components/CompanyFilter';
import { ConfirmDialog, EmptyState, FilterSelect, PageHeader, ProductChip } from '../components/ui';
import { idFromList, optionValues, ROWS_PER_PAGE_OPTIONS, useListState } from '../hooks/useListState';
import { useListSearchBox } from '../hooks/useListSearchBox';
import { formatDateTime, visuallyHidden } from '../theme';
import { Company, Zone } from '../types';
import { loadAll } from '../utils/loadAll';
import { apiErrorMessage, logApiError } from '../utils/logApiError';
import { ZONE_STATUSES, zoneStatusLabel, zoneTone } from '../utils/zones';

const PRODUCT_OPTIONS = [
  { value: 'all', label: 'All' },
  { value: 'soundtrack', label: 'Soundtrack' },
  { value: 'beatbreeze', label: 'Beat Breeze' },
];
const TABS = [{ value: 'all', label: 'All' }, ...ZONE_STATUSES, { value: 'orphaned', label: 'Orphaned' }];

const hideBelowMd = { display: { xs: 'none', md: 'table-cell' } };
const hideBelowSm = { display: { xs: 'none', sm: 'table-cell' } };
const inTab = (zone: Zone, tab: string) => tab === 'all' || (tab === 'orphaned' ? Boolean(zone.is_orphaned) : zone.status === tab);

const ZonesUnified: React.FC = () => {
  const navigate = useNavigate();
  const [zones, setZones] = useState<Zone[]>([]);
  const [companies, setCompanies] = useState<Company[]>([]);
  const [loading, setLoading] = useState(true);
  const [syncing, setSyncing] = useState(false);
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');
  const [zoneToDelete, setZoneToDelete] = useState<Zone | null>(null);

  // Search, filters and page live in the address, so Back returns to the same view.
  const list = useListState(
    { q: '', status: 'all' as string, company: 'all' as string, platform: 'all' as string, page: 0, size: 25 },
    { status: optionValues(TABS), company: idFromList(companies, 'all'), platform: optionValues(PRODUCT_OPTIONS) },
    companies.length
  );
  const { q, status, company, platform, page, size } = list.values;
  const setFilter = (key: 'status' | 'company' | 'platform') => (value: string) => { list.set(key, value || 'all'); list.set('page', 0); };
  const searchBox = useListSearchBox(q, (text) => { list.set('q', text); list.set('page', 0); });
  const filtersActive = Boolean(q || status !== 'all' || company !== 'all' || platform !== 'all');

  const loadData = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const [allZones, options] = await Promise.all([
        loadAll<Zone>((params) => apiService.getZones(params)),
        apiService.getCompaniesSimple({ ordering: 'name' }),
      ]);
      setZones(allZones);
      setCompanies(options as Company[]);
    } catch (err) {
      logApiError('Error loading zones:', err);
      setError('The music zones could not be loaded.');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { loadData(); }, [loadData]);

  const syncAll = async () => {
    setSyncing(true);
    setError('');
    try {
      const result = await apiService.syncAllZones();
      await loadData();
      setMessage(result.message || `${result.synced} zones updated`);
    } catch (err) {
      logApiError('Error syncing zones:', err);
      setError(apiErrorMessage(err, 'The zones could not be updated from Soundtrack.'));
    } finally {
      setSyncing(false);
    }
  };

  // The tab counts follow the search, company and product, so a count always matches its list.
  const matching = useMemo(() => {
    const words = q.trim().toLowerCase();
    return zones.filter((zone) =>
      (!words || [zone.name, zone.company_name, zone.device_name].some((text) => (text || '').toLowerCase().includes(words)))
      && (company === 'all' || zone.company === company)
      && (platform === 'all' || zone.platform === platform));
  }, [zones, q, company, platform]);
  const shown = matching.filter((zone) => inTab(zone, status));
  const shownPage = Math.min(page, Math.max(0, Math.ceil(shown.length / size) - 1));

  const soundtrack = zones.filter((zone) => zone.platform === 'soundtrack');
  const dayAgo = Date.now() - 24 * 60 * 60 * 1000;
  const recent = soundtrack.filter((zone) => zone.last_api_sync && new Date(zone.last_api_sync).getTime() >= dayAgo).length;

  return (
    <Box>
      <PageHeader
        title="Music zones"
        subtitle={loading && zones.length === 0
          ? 'Every place music plays, and whether it is online.'
          : `${zones.length} zones. ${recent} of ${soundtrack.length} Soundtrack zones were checked in the last 24 hours.`}
        actions={
          <>
            <Button variant="outlined" onClick={syncAll} disabled={syncing || loading}>{syncing ? 'Updating…' : 'Update from Soundtrack'}</Button>
            <Button variant="contained" startIcon={<Add />} onClick={() => navigate('/zones/new')}>New Zone</Button>
          </>
        }
      />

      {error && (
        <Alert severity="error" sx={{ mb: 2 }} onClose={() => setError('')} action={zones.length === 0 ? <Button color="inherit" size="small" onClick={loadData}>Try again</Button> : undefined}>
          {error}
        </Alert>
      )}

      <Paper sx={{ overflow: 'hidden' }}>
        <Tabs
          value={status} onChange={(_, tab) => setFilter('status')(tab)} variant="scrollable" scrollButtons="auto" allowScrollButtonsMobile
          aria-label="Zone status" sx={{ borderBottom: 1, borderColor: 'divider', px: 1 }}
        >
          {TABS.map((tab) => <Tab key={tab.value} value={tab.value} label={`${tab.label} (${matching.filter((zone) => inTab(zone, tab.value)).length})`} />)}
        </Tabs>
        <Box sx={{ p: 2, display: 'flex', gap: 1.5, alignItems: 'center', flexWrap: 'wrap', borderBottom: 1, borderColor: 'divider' }}>
          <TextField
            sx={{ flex: '1 1 240px', maxWidth: { md: 380 } }}
            inputProps={{ 'aria-label': 'Search music zones' }}
            placeholder="Search by zone, company or device"
            value={searchBox.value}
            onChange={(e) => searchBox.onChange(e.target.value)}
            InputProps={{ startAdornment: <InputAdornment position="start"><Search /></InputAdornment> }}
          />
          <CompanyFilter companies={companies} value={company === 'all' ? '' : company} onChange={setFilter('company')} />
          <FilterSelect label="Product" value={platform} onChange={setFilter('platform')} options={PRODUCT_OPTIONS} />
          {filtersActive && (
            <Button
              size="small" color="inherit"
              onClick={() => { searchBox.onChange(''); list.set('q', ''); (['status', 'company', 'platform'] as const).forEach((key) => setFilter(key)('all')); }}
            >
              Clear filters
            </Button>
          )}
        </Box>

        <TableContainer sx={{ borderRadius: 0 }}>
          <Table aria-label="Music zones">
            <TableHead>
              <TableRow>
                <TableCell>Zone</TableCell>
                <TableCell sx={hideBelowSm}>Company</TableCell>
                <TableCell sx={hideBelowMd}>Product</TableCell>
                <TableCell>Status</TableCell>
                <TableCell sx={hideBelowMd}>Contract</TableCell>
                <TableCell sx={hideBelowMd}>Last checked</TableCell>
                <TableCell align="right" sx={hideBelowSm}><Box component="span" sx={visuallyHidden}>Actions</Box></TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {loading && zones.length === 0 ? (
                Array.from({ length: 6 }).map((_, i) => (
                  <TableRow key={i}><TableCell colSpan={7}><Skeleton width={`${80 - i * 6}%`} /></TableCell></TableRow>
                ))
              ) : shown.length === 0 ? (
                <TableRow>
                  <TableCell colSpan={7}>
                    <EmptyState
                      icon={<SpeakerGroupOutlined />}
                      title={filtersActive ? 'No zones match these filters' : 'No music zones yet'}
                      description={filtersActive ? 'Try a different search or clear the filters.' : 'Add a zone for each place where a client plays music.'}
                    />
                  </TableCell>
                </TableRow>
              ) : shown.slice(shownPage * size, (shownPage + 1) * size).map((zone) => (
                <TableRow key={zone.id} hover sx={{ cursor: 'pointer' }} onClick={() => navigate(`/zones/${zone.id}`)}>
                  <TableCell>
                    <Typography sx={{ fontWeight: 600, fontSize: '0.875rem', overflowWrap: 'anywhere' }}>{zone.name}</Typography>
                    <Typography variant="body2" color="text.secondary" sx={{ display: { sm: 'none' } }}>{zone.company_name}</Typography>
                    {zone.device_name && <Typography variant="body2" color="text.secondary" sx={{ display: { xs: 'none', sm: 'block' } }}>{zone.device_name}</Typography>}
                  </TableCell>
                  <TableCell sx={hideBelowSm}>{zone.company_name || '—'}</TableCell>
                  <TableCell sx={hideBelowMd}><ProductChip value={zone.platform} /></TableCell>
                  <TableCell>
                    <Box sx={{ display: 'flex', flexWrap: 'wrap', gap: 0.5 }}>
                      <Chip size="small" label={zoneStatusLabel(zone.status)} color={zoneTone(zone.status)} />
                      {zone.is_orphaned && <Tooltip title="Orphaned zone: no active contract"><Chip size="small" label="Orphaned" color="error" variant="outlined" /></Tooltip>}
                    </Box>
                  </TableCell>
                  <TableCell sx={hideBelowMd} onClick={zone.current_contract ? (e) => e.stopPropagation() : undefined}>
                    {zone.current_contract
                      ? <Link component={RouterLink} to={`/contracts/${zone.current_contract.id}`} color="inherit" underline="hover">{zone.current_contract.contract_number}</Link>
                      : <Typography variant="body2" color="text.secondary">No contract</Typography>}
                  </TableCell>
                  <TableCell sx={{ ...hideBelowMd, color: 'text.secondary', whiteSpace: 'nowrap' }}>
                    {zone.platform !== 'soundtrack' ? '—' : !zone.last_api_sync ? 'Never' : (
                      <Tooltip title={formatDateTime(zone.last_api_sync)}><span>{formatDistanceToNow(new Date(zone.last_api_sync), { addSuffix: true })}</span></Tooltip>
                    )}
                  </TableCell>
                  <TableCell align="right" sx={hideBelowSm} onClick={(e) => e.stopPropagation()}>
                    {zone.is_orphaned && (
                      <Tooltip title="Delete orphaned zone">
                        <IconButton size="small" aria-label={`Delete ${zone.name}`} onClick={() => setZoneToDelete(zone)}><DeleteOutline fontSize="small" /></IconButton>
                      </Tooltip>
                    )}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </TableContainer>
        <TablePagination
          component="div" rowsPerPageOptions={[...ROWS_PER_PAGE_OPTIONS]} count={shown.length} rowsPerPage={size} page={shownPage}
          onPageChange={(_, next) => list.set('page', next)}
          onRowsPerPageChange={(e) => { list.set('size', Number(e.target.value)); list.set('page', 0); }}
        />
      </Paper>

      <ConfirmDialog
        open={Boolean(zoneToDelete)} title="Delete this zone?" confirmLabel="Delete" destructive onClose={() => setZoneToDelete(null)}
        onConfirm={async () => {
          if (!zoneToDelete) return;
          await apiService.deleteZone(zoneToDelete.id);
          setZones((all) => all.filter((zone) => zone.id !== zoneToDelete.id));
          setMessage('Zone deleted');
        }}
      >
        “{zoneToDelete?.name}” of {zoneToDelete?.company_name} has no active contract. Deleting it also removes its history. This cannot be undone.
      </ConfirmDialog>
      <Snackbar open={Boolean(message)} autoHideDuration={5000} onClose={() => setMessage('')} message={message} />
    </Box>
  );
};

export default ZonesUnified;
