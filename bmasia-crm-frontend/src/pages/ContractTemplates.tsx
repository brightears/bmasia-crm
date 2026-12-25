import React, { useCallback, useEffect, useState } from 'react';
import {
  Alert, Box, Button, Chip, IconButton, InputAdornment, Menu, MenuItem, Paper, Skeleton, Snackbar, Table, TableBody, TableCell, TableContainer,
  TableHead, TableRow, TextField, Typography,
} from '@mui/material';
import { Add, DescriptionOutlined, MoreVert, Search } from '@mui/icons-material';
import { useSearchParams } from 'react-router-dom';
import { ContractTemplate } from '../types';
import ApiService from '../services/api';
import ContractTemplateForm from '../components/ContractTemplateForm';
import { ConfirmDialog, EmptyState, FilterSelect, PageHeader } from '../components/ui';
import { useListState } from '../hooks/useListState';
import { useListSearchBox } from '../hooks/useListSearchBox';
import { formatDate, visuallyHidden } from '../theme';
import { CONTRACT_PDF_FORMATS } from '../utils/contractTemplates';
import { loadAll } from '../utils/loadAll';
import { apiErrorMessage, logApiError } from '../utils/logApiError';

const STATUSES = [{ value: '', label: 'All' }, { value: 'active', label: 'Active' }, { value: 'inactive', label: 'Inactive' }];
const hideBelowMd = { display: { xs: 'none', md: 'table-cell' } };
const hideBelowSm = { display: { xs: 'none', sm: 'table-cell' } };
const layoutOf = (template: ContractTemplate) => CONTRACT_PDF_FORMATS.find((f) => f.value === template.pdf_format)?.label || template.pdf_format_display;

const ContractTemplates: React.FC = () => {
  const [searchParams, setSearchParams] = useSearchParams();
  const [templates, setTemplates] = useState<ContractTemplate[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');
  const [failure, setFailure] = useState('');
  const [form, setForm] = useState<{ open: boolean; template: ContractTemplate | null }>({ open: false, template: null });
  const [menu, setMenu] = useState<{ anchor: HTMLElement; template: ContractTemplate } | null>(null);
  const [deleting, setDeleting] = useState<{ open: boolean; template?: ContractTemplate }>({ open: false });

  const list = useListState({ q: '', status: '' }, { status: STATUSES.map((s) => s.value) });
  const { q, status } = list.values;
  const searchBox = useListSearchBox(q, (text) => list.set('q', text));

  const load = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      setTemplates(await loadAll<ContractTemplate>((params) => ApiService.getContractTemplates(params)));
    } catch (err) {
      logApiError('Contract templates error:', err);
      setError('The contract templates could not be loaded.');
    } finally {
      setLoading(false);
    }
  }, []);
  useEffect(() => { load(); }, [load]);

  // A link with ?new=true opens the form.
  useEffect(() => {
    if (searchParams.get('new') !== 'true') return;
    setForm({ open: true, template: null });
    searchParams.delete('new');
    setSearchParams(searchParams, { replace: true });
  }, [searchParams, setSearchParams]);

  const words = q.trim().toLowerCase();
  const shown = templates.filter((t) => (!words || t.name.toLowerCase().includes(words)) && (!status || t.is_active === (status === 'active')));

  const duplicate = async ({ name, template_type, pdf_format, content, version, is_active }: ContractTemplate) => {
    setMenu(null);
    try {
      await ApiService.createContractTemplate({ name: `${name} (Copy)`, template_type, pdf_format, content, version, is_active });
      setMessage('Copy made');
      load();
    } catch (err) {
      logApiError('Duplicate contract template error:', err);
      setFailure(apiErrorMessage(err, 'The template could not be copied.'));
    }
  };

  return (
    <Box>
      <PageHeader
        title="Contract templates" subtitle="The wording that contract PDFs are made from."
        actions={<Button variant="contained" startIcon={<Add />} onClick={() => setForm({ open: true, template: null })}>New Template</Button>}
      />
      {error && <Alert severity="error" sx={{ mb: 2 }} action={<Button color="inherit" size="small" onClick={load}>Try again</Button>}>{error}</Alert>}
      <Paper sx={{ overflow: 'hidden' }}>
        <Box sx={{ p: 2, display: 'flex', gap: 1.5, flexWrap: 'wrap', borderBottom: 1, borderColor: 'divider' }}>
          <TextField
            sx={{ flex: '1 1 240px', maxWidth: { md: 380 } }} inputProps={{ 'aria-label': 'Search templates' }} placeholder="Search templates"
            value={searchBox.value} onChange={(e) => searchBox.onChange(e.target.value)}
            InputProps={{ startAdornment: <InputAdornment position="start"><Search /></InputAdornment> }}
          />
          <FilterSelect label="Status" value={status} options={STATUSES} onChange={(v) => list.set('status', v)} />
        </Box>
        <TableContainer sx={{ borderRadius: 0 }}>
          <Table aria-label="Contract templates">
            <TableHead>
              <TableRow>
                <TableCell>Template</TableCell>
                <TableCell sx={hideBelowSm}>PDF layout</TableCell>
                <TableCell>Status</TableCell>
                <TableCell sx={hideBelowMd}>Changed</TableCell>
                <TableCell align="right"><Box component="span" sx={visuallyHidden}>Actions</Box></TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {loading && templates.length === 0 ? [0, 1, 2, 3].map((i) => (
                <TableRow key={i}><TableCell colSpan={5}><Skeleton width={`${80 - i * 8}%`} /></TableCell></TableRow>
              )) : shown.length === 0 ? (
                <TableRow><TableCell colSpan={5}>
                  <EmptyState
                    icon={<DescriptionOutlined />} title={q || status ? 'No templates match these filters' : 'No contract templates yet'}
                    description={q || status ? 'Try another word or status.' : 'Write the first one with New Template.'}
                  />
                </TableCell></TableRow>
              ) : shown.map((template) => (
                <TableRow key={template.id} hover sx={{ cursor: 'pointer' }} onClick={() => setForm({ open: true, template })}>
                  <TableCell>
                    <Typography sx={{ fontWeight: 600, fontSize: '0.875rem', overflowWrap: 'anywhere' }}>{template.name}</Typography>
                    <Typography variant="body2" color="text.secondary">Version {template.version}</Typography>
                  </TableCell>
                  <TableCell sx={hideBelowSm}>{layoutOf(template)}</TableCell>
                  <TableCell><Chip size="small" label={template.is_active ? 'Active' : 'Inactive'} color={template.is_active ? 'success' : 'default'} /></TableCell>
                  <TableCell sx={{ ...hideBelowMd, whiteSpace: 'nowrap' }}>{formatDate(template.updated_at)}</TableCell>
                  <TableCell align="right" onClick={(e) => e.stopPropagation()}>
                    <IconButton size="small" aria-label={`Actions for ${template.name}`} onClick={(e) => setMenu({ anchor: e.currentTarget, template })}><MoreVert fontSize="small" /></IconButton>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </TableContainer>
      </Paper>

      <Menu anchorEl={menu?.anchor} open={Boolean(menu)} onClose={() => setMenu(null)}>
        <MenuItem onClick={() => { setForm({ open: true, template: menu!.template }); setMenu(null); }}>Edit</MenuItem>
        <MenuItem onClick={() => duplicate(menu!.template)}>Duplicate</MenuItem>
        <MenuItem sx={{ color: 'error.main' }} onClick={() => { setDeleting({ open: true, template: menu!.template }); setMenu(null); }}>Delete</MenuItem>
      </Menu>
      <ContractTemplateForm
        open={form.open} template={form.template} onClose={() => setForm((prev) => ({ ...prev, open: false }))}
        onSave={() => { setForm((prev) => ({ ...prev, open: false })); setMessage('Template saved'); load(); }}
      />
      <ConfirmDialog
        open={deleting.open} destructive title={`Delete ${deleting.template?.name || ''}?`} confirmLabel="Delete" onClose={() => setDeleting((prev) => ({ ...prev, open: false }))}
        onConfirm={async () => { await ApiService.deleteContractTemplate(deleting.template!.id); setMessage('Template deleted'); load(); }}
      >
        This cannot be undone. To stop using it and keep its text, make it inactive.
      </ConfirmDialog>
      <Snackbar open={Boolean(message)} autoHideDuration={4000} onClose={() => setMessage('')} message={message} />
      <Snackbar open={Boolean(failure)} onClose={(_, reason) => { if (reason !== 'clickaway') setFailure(''); }}>
        <Alert severity="error" variant="filled" onClose={() => setFailure('')}>{failure}</Alert>
      </Snackbar>
    </Box>
  );
};

export default ContractTemplates;
