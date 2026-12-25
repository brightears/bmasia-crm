import React, { useCallback, useEffect, useState } from 'react';
import {
  Alert, Box, Button, Checkbox, Chip, IconButton, InputAdornment, Menu, MenuItem, Paper, Skeleton, Snackbar, Table, TableBody, TableCell,
  TableContainer, TableHead, TableRow, TextField, Typography,
} from '@mui/material';
import { Add, MailOutlined, MoreVert, Search } from '@mui/icons-material';
import { useSearchParams } from 'react-router-dom';
import { EmailTemplate } from '../types';
import ApiService from '../services/api';
import EmailTemplateForm from '../components/EmailTemplateForm';
import EmailTemplatePreview from '../components/EmailTemplatePreview';
import { ConfirmDialog, EmptyState, FilterSelect, PageHeader } from '../components/ui';
import { useListState } from '../hooks/useListState';
import { useListSearchBox } from '../hooks/useListSearchBox';
import { visuallyHidden } from '../theme';
import { summarizeBulkDelete } from '../utils/bulkResults';
import { TEMPLATE_LANGUAGES, TEMPLATE_TYPES, templateTypeLabel } from '../utils/emailTemplates';
import { loadAll } from '../utils/loadAll';
import { apiErrorMessage, logApiError } from '../utils/logApiError';

const ALL = { value: '', label: 'All' };
const TYPES = [ALL, ...TEMPLATE_TYPES];
const LANGUAGES = [ALL, ...TEMPLATE_LANGUAGES];
const STATUSES = [ALL, { value: 'active', label: 'Active' }, { value: 'inactive', label: 'Inactive' }];
const USAGE = [ALL, { value: 'used', label: 'In a campaign' }, { value: 'unused', label: 'Not in a campaign' }];
const values = (options: readonly { value: string }[]) => options.map((o) => o.value);
const hideBelowMd = { display: { xs: 'none', md: 'table-cell' } };
const hideBelowSm = { display: { xs: 'none', sm: 'table-cell' } };

const EmailTemplates: React.FC = () => {
  const [searchParams, setSearchParams] = useSearchParams();
  const [templates, setTemplates] = useState<EmailTemplate[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');
  const [failure, setFailure] = useState('');
  const [selected, setSelected] = useState<string[]>([]);
  const [working, setWorking] = useState(false);
  const [form, setForm] = useState<{ open: boolean; template: EmailTemplate | null; copyOf?: Partial<EmailTemplate> }>({ open: false, template: null });
  const [previewId, setPreviewId] = useState('');
  const [menu, setMenu] = useState<{ anchor: HTMLElement; template: EmailTemplate } | null>(null);
  const [deleting, setDeleting] = useState<{ open: boolean; template?: EmailTemplate }>({ open: false });

  const list = useListState({ q: '', type: '', language: '', status: '', usage: '' }, { type: values(TYPES), language: values(LANGUAGES), status: values(STATUSES), usage: values(USAGE) });
  const { q, type, language, status, usage } = list.values;
  const searchBox = useListSearchBox(q, (text) => list.set('q', text));

  // One template per type, so all of them fit in one list and are filtered here.
  const load = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      setTemplates(await loadAll<EmailTemplate>((params) => ApiService.getEmailTemplates({ ...params, ordering: 'name' })));
    } catch (err) {
      logApiError('Email templates error:', err);
      setError('The email templates could not be loaded.');
    } finally {
      setLoading(false);
    }
  }, []);
  useEffect(() => { load(); }, [load]);

  // The dashboard's shortcut opens the form with ?new=true.
  useEffect(() => {
    if (searchParams.get('new') !== 'true') return;
    setForm({ open: true, template: null });
    searchParams.delete('new');
    setSearchParams(searchParams, { replace: true });
  }, [searchParams, setSearchParams]);

  const words = q.trim().toLowerCase();
  const shown = templates.filter((t) => (!words || `${t.name} ${t.subject}`.toLowerCase().includes(words))
    && (!type || t.template_type === type) && (!language || t.language === language)
    && (!status || t.is_active === (status === 'active')) && (!usage || (t.campaigns_using || 0) > 0 === (usage === 'used')));
  const chosen = shown.filter((t) => selected.includes(t.id));
  const filtersActive = Boolean(q || type || language || status || usage);

  const duplicate = async (template: EmailTemplate) => {
    setMenu(null);
    try {
      setForm({ open: true, template: null, copyOf: await ApiService.duplicateEmailTemplate(template.id) });
    } catch (err) {
      logApiError('Duplicate template error:', err);
      setFailure(apiErrorMessage(err, 'The template could not be copied.'));
    }
  };

  const switchActive = async (ids: string[], active: boolean) => {
    setMenu(null);
    setWorking(true);
    try {
      await ApiService.bulkOperateEmailTemplates(active ? 'activate' : 'deactivate', ids);
      setMessage(`${ids.length} template${ids.length === 1 ? '' : 's'} ${active ? 'active' : 'inactive'}`);
      setSelected([]);
      load();
    } catch (err) {
      logApiError('Template status error:', err);
      setFailure(apiErrorMessage(err, 'The status could not be changed.'));
    } finally {
      setWorking(false);
    }
  };

  const remove = async () => {
    if (deleting.template) {
      await ApiService.deleteEmailTemplate(deleting.template.id);
      setMessage('Template deleted');
    } else {
      const { success, error: refused } = summarizeBulkDelete(await ApiService.bulkOperateEmailTemplates('delete', chosen.map((t) => t.id)), 'template');
      if (success) setMessage(success);
      if (refused) setFailure(refused);
      setSelected([]);
    }
    load();
  };

  return (
    <Box>
      <PageHeader
        title="Email templates" subtitle="The texts that automations and campaigns send."
        actions={<Button variant="contained" startIcon={<Add />} onClick={() => setForm({ open: true, template: null })}>New Template</Button>}
      />
      {error && <Alert severity="error" sx={{ mb: 2 }} action={<Button color="inherit" size="small" onClick={load}>Try again</Button>}>{error}</Alert>}
      <Paper sx={{ overflow: 'hidden' }}>
        <Box sx={{ p: 2, display: 'flex', gap: 1.5, flexWrap: 'wrap', borderBottom: 1, borderColor: 'divider' }}>
          <TextField
            sx={{ flex: '1 1 240px', maxWidth: { md: 380 } }} inputProps={{ 'aria-label': 'Search templates' }} placeholder="Search name or subject"
            value={searchBox.value} onChange={(e) => searchBox.onChange(e.target.value)}
            InputProps={{ startAdornment: <InputAdornment position="start"><Search /></InputAdornment> }}
          />
          <FilterSelect label="Type" value={type} options={TYPES} onChange={(v) => list.set('type', v)} />
          <FilterSelect label="Language" value={language} options={LANGUAGES} onChange={(v) => list.set('language', v)} />
          <FilterSelect label="Status" value={status} options={STATUSES} onChange={(v) => list.set('status', v)} />
          <FilterSelect label="Campaigns" value={usage} options={USAGE} onChange={(v) => list.set('usage', v)} />
        </Box>
        {chosen.length > 0 && (
          <Box role="region" aria-label="Selected templates" sx={{ px: 2, py: 1, display: 'flex', flexWrap: 'wrap', gap: 1, alignItems: 'center', bgcolor: 'action.selected', borderBottom: 1, borderColor: 'divider' }}>
            <Typography variant="body2" sx={{ fontWeight: 600, mr: 1 }}>{chosen.length} selected</Typography>
            <Button size="small" disabled={working} onClick={() => switchActive(chosen.map((t) => t.id), true)}>Make Active</Button>
            <Button size="small" disabled={working} onClick={() => switchActive(chosen.map((t) => t.id), false)}>Make Inactive</Button>
            <Button size="small" color="error" disabled={working} onClick={() => setDeleting({ open: true })}>Delete</Button>
            <Button size="small" onClick={() => setSelected([])}>Clear</Button>
          </Box>
        )}
        <TableContainer sx={{ borderRadius: 0 }}>
          <Table aria-label="Email templates">
            <TableHead>
              <TableRow>
                <TableCell padding="checkbox">
                  <Checkbox
                    inputProps={{ 'aria-label': 'Select all' }} disabled={shown.length === 0} checked={shown.length > 0 && chosen.length === shown.length}
                    indeterminate={chosen.length > 0 && chosen.length < shown.length} onChange={(e) => setSelected(e.target.checked ? shown.map((t) => t.id) : [])}
                  />
                </TableCell>
                <TableCell>Template</TableCell>
                <TableCell sx={hideBelowSm}>Type</TableCell>
                <TableCell sx={hideBelowMd}>Language</TableCell>
                <TableCell align="right" sx={hideBelowMd}>Campaigns</TableCell>
                <TableCell>Status</TableCell>
                <TableCell align="right"><Box component="span" sx={visuallyHidden}>Actions</Box></TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {loading && templates.length === 0 ? [0, 1, 2, 3].map((i) => (
                <TableRow key={i}><TableCell colSpan={7}><Skeleton width={`${80 - i * 8}%`} /></TableCell></TableRow>
              )) : shown.length === 0 ? (
                <TableRow><TableCell colSpan={7}>
                  <EmptyState
                    icon={<MailOutlined />} title={filtersActive ? 'No templates match these filters' : 'No email templates yet'}
                    description={filtersActive ? 'Try another word or filter.' : 'Write the first one with New Template.'}
                  />
                </TableCell></TableRow>
              ) : shown.map((template) => (
                <TableRow key={template.id} hover selected={selected.includes(template.id)} sx={{ cursor: 'pointer' }} onClick={() => setForm({ open: true, template })}>
                  <TableCell padding="checkbox" onClick={(e) => e.stopPropagation()}>
                    <Checkbox
                      inputProps={{ 'aria-label': `Select ${template.name}` }} checked={selected.includes(template.id)}
                      onChange={(e) => setSelected((prev) => (e.target.checked ? [...prev, template.id] : prev.filter((id) => id !== template.id)))}
                    />
                  </TableCell>
                  <TableCell>
                    <Typography sx={{ fontWeight: 600, fontSize: '0.875rem', overflowWrap: 'anywhere' }}>{template.name}</Typography>
                    <Typography variant="body2" color="text.secondary" sx={{ overflowWrap: 'anywhere' }}>{template.subject}</Typography>
                  </TableCell>
                  <TableCell sx={hideBelowSm}>{templateTypeLabel(template.template_type, template.template_type_display)}</TableCell>
                  <TableCell sx={hideBelowMd}>{template.language === 'th' ? 'Thai' : 'English'}</TableCell>
                  <TableCell align="right" sx={hideBelowMd}>{template.campaigns_using || '—'}</TableCell>
                  <TableCell><Chip size="small" label={template.is_active ? 'Active' : 'Inactive'} color={template.is_active ? 'success' : 'default'} /></TableCell>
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
        <MenuItem onClick={() => { setPreviewId(menu!.template.id); setMenu(null); }}>Preview</MenuItem>
        <MenuItem onClick={() => duplicate(menu!.template)}>Duplicate</MenuItem>
        <MenuItem onClick={() => switchActive([menu!.template.id], !menu!.template.is_active)}>{menu?.template.is_active ? 'Make inactive' : 'Make active'}</MenuItem>
        <MenuItem sx={{ color: 'error.main' }} onClick={() => { setDeleting({ open: true, template: menu!.template }); setMenu(null); }}>Delete</MenuItem>
      </Menu>
      <EmailTemplateForm
        open={form.open} template={form.template} copyOf={form.copyOf} usedTypes={templates.map((t) => t.template_type)}
        onClose={() => setForm((prev) => ({ ...prev, open: false }))}
        onSave={() => { setForm((prev) => ({ ...prev, open: false })); setMessage('Template saved'); load(); }}
      />
      {previewId && <EmailTemplatePreview open onClose={() => setPreviewId('')} templateId={previewId} />}
      <ConfirmDialog
        open={deleting.open} destructive confirmLabel="Delete" onConfirm={remove} onClose={() => setDeleting((prev) => ({ ...prev, open: false }))}
        title={deleting.template ? `Delete ${deleting.template.name}?` : `Delete ${chosen.length} template${chosen.length === 1 ? '' : 's'}?`}
      >
        This cannot be undone. To stop using a template and keep its text, make it inactive.
      </ConfirmDialog>
      <Snackbar open={Boolean(message)} autoHideDuration={4000} onClose={() => setMessage('')} message={message} />
      <Snackbar open={Boolean(failure)} onClose={(_, reason) => { if (reason !== 'clickaway') setFailure(''); }}>
        <Alert severity="error" variant="filled" onClose={() => setFailure('')}>{failure}</Alert>
      </Snackbar>
    </Box>
  );
};

export default EmailTemplates;
