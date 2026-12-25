import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  Alert, Box, Button, Chip, Dialog, DialogActions, DialogContent, DialogTitle, Divider, IconButton, InputAdornment, Link, Menu, MenuItem,
  Paper, Skeleton, Snackbar, Table, TableBody, TableCell, TableContainer, TableHead, TablePagination, TableRow, TextField, Typography,
} from '@mui/material';
import { Add, Close, ComputerOutlined, MoreVert, Search } from '@mui/icons-material';
import ApiService from '../services/api';
import ClientTechDetailForm from '../components/ClientTechDetailForm';
import CompanyFilter from '../components/CompanyFilter';
import { ConfirmDialog, DetailField, EmptyState, PageHeader, ProductChip } from '../components/ui';
import { useMissingPage } from '../hooks/useMissingPage';
import { idFromList, ROWS_PER_PAGE_OPTIONS, useListState } from '../hooks/useListState';
import { useListSearchBox } from '../hooks/useListSearchBox';
import { formatDate, visuallyHidden } from '../theme';
import { ClientTechDetail, Company } from '../types';
import { apiErrorMessage, logApiError } from '../utils/logApiError';

const hideBelowMd = { display: { xs: 'none', md: 'table-cell' } };
const hideBelowSm = { display: { xs: 'none', sm: 'table-cell' } };
const SYSTEMS: Record<string, string> = { single: 'Single zone', multi: 'Multi zone' };
const PLANS: Record<string, string> = { essential: 'Essential', unlimited: 'Unlimited' };

const Product: React.FC<{ value: string }> = ({ value }) => {
  if (value === 'soundtrack' || value === 'beatbreeze') return <ProductChip value={value} />;
  return value ? <Chip size="small" variant="outlined" label={value.toUpperCase()} /> : <>—</>;
};

const link = (url?: string) => url && <Link href={url} target="_blank" rel="noopener noreferrer" color="inherit">Open link</Link>;

/** The record in sections; a field without a value is left out. */
const sections = (d: ClientTechDetail): { title: string; fields: [string, React.ReactNode][] }[] => [
  { title: 'Remote access', fields: [
    ['AnyDesk ID', d.anydesk_id], ['UltraViewer ID', d.ultraviewer_id], ['TeamViewer ID', d.teamviewer_id], ['Other remote ID', d.other_remote_id],
  ] },
  { title: 'System', fields: [
    ['Product', d.platform_type && <Product value={d.platform_type} />], ['Soundtrack plan', PLANS[d.syb_account_type || '']], ['System', SYSTEMS[d.system_type]],
    ['Music zone', d.zone_name], ['Soundcard channel', d.soundcard_channel], ['BMS license', d.bms_license], ['Additional hardware', d.additional_hardware],
  ] },
  { title: 'Dates and licensing', fields: [
    ['Installed', d.install_date && formatDate(d.install_date)], ['Commencement', d.commencement_date && formatDate(d.commencement_date)],
    ['Soundtrack activated', d.activation_date && formatDate(d.activation_date)], ['Expires', d.expiry_date && formatDate(d.expiry_date)], ['LIM source', d.lim_source],
  ] },
  { title: 'Computer', fields: [
    ['Name', d.pc_name], ['Operating system', [d.operating_system, d.os_type].filter(Boolean).join(', ')], ['Make', d.pc_make], ['Model', d.pc_model],
    ['Type', d.pc_type], ['Memory', d.ram], ['Processor', [d.cpu_type, d.cpu_speed, d.cpu_cores].filter(Boolean).join(', ')], ['Drive C', d.hdd_c], ['Drive D', d.hdd_d],
    ['Network', d.network_type],
  ] },
  { title: 'Audio equipment', fields: [
    ['Amplifiers', d.amplifiers], ['Distribution', d.distribution], ['Speakers', d.speakers], ['Other equipment', d.other_equipment],
  ] },
  { title: 'Links and notes', fields: [
    ['Music specification', link(d.music_spec_link)], ['Soundtrack schedules', link(d.syb_schedules_link)], ['Comments', d.comments],
  ] },
];

const ClientTechDetails: React.FC = () => {
  const [details, setDetails] = useState<ClientTechDetail[]>([]);
  const [companies, setCompanies] = useState<Company[]>([]);
  const [totalCount, setTotalCount] = useState(0);
  const [clientCount, setClientCount] = useState<number | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');
  const [formOpen, setFormOpen] = useState(false);
  const [editing, setEditing] = useState<ClientTechDetail | null>(null);
  const [viewing, setViewing] = useState<ClientTechDetail | null>(null);
  const [toDelete, setToDelete] = useState<ClientTechDetail | null>(null);
  const [menu, setMenu] = useState<{ anchor: HTMLElement; detail: ClientTechDetail } | null>(null);

  // Search, company and page live in the address, so Back returns to the same view.
  const list = useListState({ q: '', company: '', page: 0, size: 25 }, { company: idFromList(companies) }, companies.length);
  const { q, company, page, size } = list.values;
  const searchBox = useListSearchBox(q, (text) => { list.set('q', text); list.set('page', 0); });
  const filtersActive = Boolean(q || company);

  const latest = useRef(0);
  const showPageBefore = useMissingPage(totalCount, size, (previous) => list.set('page', previous));
  const loadData = useCallback(async () => {
    const request = ++latest.current;
    setLoading(true);
    setError('');
    const filters = { ...(q && { search: q }), ...(company && { company }) };
    try {
      const [response, stats] = await Promise.all([
        ApiService.getClientTechDetails({ page: page + 1, page_size: size, ordering: 'company__name,outlet_name', ...filters }),
        ApiService.getClientTechDetailStats(filtersActive ? filters : undefined),
      ]);
      if (request !== latest.current) return;
      setDetails(response.results || []);
      setTotalCount(response.count || 0);
      setClientCount(stats.total_clients);
    } catch (err: any) {
      if (request !== latest.current) return;
      // The page in the address is past the end, for example after a delete.
      if (showPageBefore(err, page)) return;
      logApiError('Failed to load tech details:', err);
      setError('The tech details could not be loaded.');
      setDetails([]);
    } finally {
      if (request === latest.current) setLoading(false);
    }
    // list.set keeps its identity
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [q, company, page, size, filtersActive]);

  useEffect(() => { loadData(); }, [loadData]);
  useEffect(() => {
    ApiService.getCompaniesSimple()
      .then((options) => setCompanies(options as Company[]))
      .catch((err) => logApiError('Failed to load companies:', err));
  }, []);

  const openForm = (detail: ClientTechDetail | null) => {
    setEditing(detail);
    setFormOpen(true);
  };

  const downloadPdf = async (detail: ClientTechDetail) => {
    try {
      const url = window.URL.createObjectURL(await ApiService.downloadClientTechDetailPDF(detail.id));
      const anchor = document.createElement('a');
      const safe = (name?: string) => (name || 'Unknown').replace(/[\\/:*?"<>|\s]+/g, '_').slice(0, 50);
      anchor.href = url;
      anchor.download = `TechDetail_${safe(detail.company_name)}_${safe(detail.outlet_name)}.pdf`;
      anchor.click();
      window.URL.revokeObjectURL(url);
    } catch (err) {
      logApiError('Failed to download PDF:', err);
      setError('The PDF could not be made. Please try again.');
    }
  };

  const duplicate = async (detail: ClientTechDetail) => {
    try {
      const copy = await ApiService.cloneClientTechDetail(detail.id);
      setMessage(`Copy of “${detail.outlet_name}” added. Change what is different.`);
      await loadData();
      openForm(copy);
    } catch (err) {
      logApiError('Failed to duplicate tech details:', err);
      setError(apiErrorMessage(err, 'The copy could not be made.'));
    }
  };

  const fromMenu = (action: (detail: ClientTechDetail) => void) => () => { if (menu) action(menu.detail); setMenu(null); };
  const filled = viewing ? sections(viewing).map((s) => ({ ...s, fields: s.fields.filter(([, value]) => value) })).filter((s) => s.fields.length > 0) : [];

  return (
    <Box>
      <PageHeader
        title="Site tech details"
        subtitle={clientCount === null
          ? 'Remote access, players and audio equipment at each client site.'
          : `${totalCount} ${totalCount === 1 ? 'site' : 'sites'} at ${clientCount} ${clientCount === 1 ? 'client' : 'clients'}. Remote access, players and audio equipment.`}
        actions={<Button variant="contained" startIcon={<Add />} onClick={() => openForm(null)}>New Site</Button>}
      />

      {error && (
        <Alert severity="error" sx={{ mb: 2 }} onClose={() => setError('')} action={<Button color="inherit" size="small" onClick={loadData}>Try again</Button>}>{error}</Alert>
      )}

      <Paper sx={{ overflow: 'hidden' }}>
        <Box sx={{ p: 2, display: 'flex', gap: 1.5, alignItems: 'center', flexWrap: 'wrap', borderBottom: 1, borderColor: 'divider' }}>
          <TextField
            sx={{ flex: '1 1 240px', maxWidth: { md: 380 } }}
            inputProps={{ 'aria-label': 'Search site tech details' }}
            placeholder="Search by outlet, company or AnyDesk ID"
            value={searchBox.value}
            onChange={(e) => searchBox.onChange(e.target.value)}
            InputProps={{ startAdornment: <InputAdornment position="start"><Search /></InputAdornment> }}
          />
          <CompanyFilter companies={companies} value={company} onChange={(id) => { list.set('company', id); list.set('page', 0); }} />
        </Box>

        <TableContainer sx={{ borderRadius: 0 }}>
          <Table aria-label="Site tech details">
            <TableHead>
              <TableRow>
                <TableCell>Outlet</TableCell>
                <TableCell>AnyDesk</TableCell>
                <TableCell sx={hideBelowMd}>UltraViewer</TableCell>
                <TableCell sx={hideBelowSm}>Product</TableCell>
                <TableCell sx={hideBelowMd}>System</TableCell>
                <TableCell align="right" sx={hideBelowSm}><Box component="span" sx={visuallyHidden}>Actions</Box></TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {loading && details.length === 0 ? (
                Array.from({ length: 6 }).map((_, i) => (
                  <TableRow key={i}><TableCell colSpan={6}><Skeleton width={`${80 - i * 6}%`} /></TableCell></TableRow>
                ))
              ) : details.length === 0 ? (
                <TableRow>
                  <TableCell colSpan={6}>
                    <EmptyState
                      icon={<ComputerOutlined />}
                      title={filtersActive ? 'No sites match this search' : 'No tech details yet'}
                      description={filtersActive ? 'Try a different search or another company.' : 'Add the remote access and equipment of a client site.'}
                    />
                  </TableCell>
                </TableRow>
              ) : details.map((detail) => (
                <TableRow key={detail.id} hover sx={{ cursor: 'pointer' }} onClick={() => setViewing(detail)}>
                  <TableCell>
                    <Typography sx={{ fontWeight: 600, fontSize: '0.875rem', overflowWrap: 'anywhere' }}>{detail.outlet_name || 'No outlet name'}</Typography>
                    <Typography variant="body2" color="text.secondary">{detail.company_name}</Typography>
                  </TableCell>
                  <TableCell sx={{ fontVariantNumeric: 'tabular-nums', whiteSpace: 'nowrap' }}>{detail.anydesk_id || '—'}</TableCell>
                  <TableCell sx={{ ...hideBelowMd, fontVariantNumeric: 'tabular-nums' }}>{detail.ultraviewer_id || '—'}</TableCell>
                  <TableCell sx={hideBelowSm}><Product value={detail.platform_type} /></TableCell>
                  <TableCell sx={hideBelowMd}>{SYSTEMS[detail.system_type] || '—'}</TableCell>
                  <TableCell align="right" sx={hideBelowSm} onClick={(e) => e.stopPropagation()}>
                    <IconButton size="small" aria-label={`More actions for ${detail.outlet_name}`} onClick={(e) => setMenu({ anchor: e.currentTarget, detail })}>
                      <MoreVert fontSize="small" />
                    </IconButton>
                  </TableCell>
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

      <Menu anchorEl={menu?.anchor} open={Boolean(menu)} onClose={() => setMenu(null)}>
        <MenuItem onClick={fromMenu(openForm)}>Edit</MenuItem>
        <MenuItem onClick={fromMenu(downloadPdf)}>Download PDF</MenuItem>
        <MenuItem onClick={fromMenu(duplicate)}>Duplicate</MenuItem>
        <MenuItem onClick={fromMenu(setToDelete)} sx={{ color: 'error.main' }}>Delete</MenuItem>
      </Menu>

      <Dialog open={Boolean(viewing)} onClose={() => setViewing(null)} maxWidth="md" fullWidth aria-labelledby="site-title">
        <DialogTitle component="div" sx={{ display: 'flex', alignItems: 'flex-start', gap: 1 }}>
          <Box sx={{ flex: 1, minWidth: 0 }}>
            <Typography id="site-title" variant="h6" component="h2" sx={{ overflowWrap: 'anywhere' }}>{viewing?.outlet_name}</Typography>
            <Typography variant="body2" color="text.secondary">{viewing?.company_name}</Typography>
          </Box>
          <IconButton aria-label="Close" onClick={() => setViewing(null)}><Close /></IconButton>
        </DialogTitle>
        <DialogContent dividers>
          {filled.length === 0 && <EmptyState compact title="Nothing recorded yet" description="Add the remote access ID and the equipment with Edit." />}
          {filled.map((section, i) => (
            <Box key={section.title} component="section" sx={{ mb: 2.5 }}>
              {i > 0 && <Divider sx={{ mb: 2 }} />}
              <Typography variant="subtitle2" component="h3" sx={{ mb: 1.5 }}>{section.title}</Typography>
              <Box sx={{ display: 'grid', gridTemplateColumns: { xs: 'repeat(2, minmax(0, 1fr))', sm: 'repeat(3, minmax(0, 1fr))' }, gap: 2 }}>
                {section.fields.map(([label, value]) => (
                  <Box key={label} sx={label === 'Comments' ? { gridColumn: '1 / -1', whiteSpace: 'pre-wrap' } : undefined}><DetailField label={label}>{value}</DetailField></Box>
                ))}
              </Box>
            </Box>
          ))}
        </DialogContent>
        <DialogActions>
          <Button color="error" sx={{ mr: 'auto' }} onClick={() => { setToDelete(viewing); setViewing(null); }}>Delete</Button>
          <Button onClick={() => { if (viewing) downloadPdf(viewing); }}>Download PDF</Button>
          <Button variant="contained" onClick={() => { openForm(viewing); setViewing(null); }}>Edit</Button>
        </DialogActions>
      </Dialog>

      <ClientTechDetailForm open={formOpen} onClose={() => setFormOpen(false)} onSave={loadData} detail={editing} companies={companies} />

      <ConfirmDialog
        open={Boolean(toDelete)} title="Delete these tech details?" confirmLabel="Delete" destructive onClose={() => setToDelete(null)}
        onConfirm={async () => {
          if (!toDelete) return;
          await ApiService.deleteClientTechDetail(toDelete.id);
          setMessage('Tech details deleted');
          await loadData();
        }}
      >
        “{toDelete?.outlet_name}” of {toDelete?.company_name} will be removed. This cannot be undone.
      </ConfirmDialog>
      <Snackbar open={Boolean(message)} autoHideDuration={5000} onClose={() => setMessage('')} message={message} />
    </Box>
  );
};

export default ClientTechDetails;
