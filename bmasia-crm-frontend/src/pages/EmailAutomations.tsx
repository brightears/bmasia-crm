import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  Alert, Box, Button, Chip, InputAdornment, Paper, Skeleton, Table, TableBody, TableCell, TableContainer, TableHead, TablePagination,
  TableRow, TextField, Typography,
} from '@mui/material';
import { Add, Search, TimelineOutlined } from '@mui/icons-material';
import { useNavigate } from 'react-router-dom';
import { EmailSequence } from '../types';
import InterruptedSteps from '../components/InterruptedSteps';
import ApiService from '../services/api';
import SequenceForm from '../components/SequenceForm';
import { EmptyState, FilterSelect, PageHeader } from '../components/ui';
import { ROWS_PER_PAGE_OPTIONS, useListState } from '../hooks/useListState';
import { useListSearchBox } from '../hooks/useListSearchBox';
import { formatDate, humanize } from '../theme';
import { AUTOMATION_STATUSES, automationTone, automationTypeLabel, isAutomatic } from '../utils/emailAutomations';
import { loadAll } from '../utils/loadAll';
import { logApiError } from '../utils/logApiError';

const STATUSES = [{ value: '', label: 'All' }, ...AUTOMATION_STATUSES];
const TYPES = [{ value: '', label: 'All' }, { value: 'auto', label: 'Automatic' }, { value: 'manual', label: 'Started by hand' }];
const hideBelowMd = { display: { xs: 'none', md: 'table-cell' } };
const hideBelowSm = { display: { xs: 'none', sm: 'table-cell' } };

const EmailAutomations: React.FC = () => {
  const navigate = useNavigate();
  const [sequences, setSequences] = useState<EmailSequence[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [formOpen, setFormOpen] = useState(false);

  // Search, filters and page live in the address, so Back returns to the same view.
  const list = useListState({ q: '', status: '', type: '', page: 0, size: 25 }, { status: STATUSES.map((s) => s.value), type: TYPES.map((t) => t.value) });
  const { q, status, type, page, size } = list.values;
  const setFilter = (key: 'q' | 'status' | 'type') => (value: string) => { list.set(key, value); list.set('page', 0); };
  const searchBox = useListSearchBox(q, setFilter('q'));

  // The server has no filter for the type, so all of them are loaded and filtered here.
  const latest = useRef(0);
  const load = useCallback(async () => {
    const request = ++latest.current;
    setLoading(true);
    setError('');
    try {
      const all = await loadAll<EmailSequence>((params) => ApiService.getEmailSequences({ ...params, ...(q && { search: q }), ...(status && { status }) }));
      if (request === latest.current) setSequences(all);
    } catch (err) {
      if (request !== latest.current) return;
      logApiError('Email automations error:', err);
      setError('The email automations could not be loaded.');
      setSequences([]);
    } finally {
      if (request === latest.current) setLoading(false);
    }
  }, [q, status]);
  useEffect(() => { load(); }, [load]);

  const matching = sequences.filter((s) => !type || isAutomatic(s.sequence_type) === (type === 'auto'));
  const currentPage = Math.min(page, Math.max(0, Math.ceil(matching.length / size) - 1));
  const shown = matching.slice(currentPage * size, (currentPage + 1) * size);
  const filtersActive = Boolean(q || status || type);

  return (
    <Box>
      <PageHeader
        title="Email automations" subtitle="Emails that follow each other, a set number of days apart."
        actions={<Button variant="contained" startIcon={<Add />} onClick={() => setFormOpen(true)}>New Automation</Button>}
      />
      <InterruptedSteps />
      {error && <Alert severity="error" sx={{ mb: 2 }} action={<Button color="inherit" size="small" onClick={load}>Try again</Button>}>{error}</Alert>}
      <Paper sx={{ overflow: 'hidden' }}>
        <Box sx={{ p: 2, display: 'flex', gap: 1.5, flexWrap: 'wrap', borderBottom: 1, borderColor: 'divider' }}>
          <TextField
            sx={{ flex: '1 1 240px', maxWidth: { md: 380 } }} inputProps={{ 'aria-label': 'Search automations' }} placeholder="Search automations"
            value={searchBox.value} onChange={(e) => searchBox.onChange(e.target.value)}
            InputProps={{ startAdornment: <InputAdornment position="start"><Search /></InputAdornment> }}
          />
          <FilterSelect label="Status" value={status} options={STATUSES} onChange={setFilter('status')} />
          <FilterSelect label="Type" value={type} options={TYPES} onChange={setFilter('type')} />
        </Box>
        <TableContainer sx={{ borderRadius: 0 }}>
          <Table aria-label="Email automations">
            <TableHead>
              <TableRow>
                <TableCell>Automation</TableCell>
                <TableCell sx={hideBelowSm}>Type</TableCell>
                <TableCell>Status</TableCell>
                <TableCell align="right" sx={hideBelowSm}>Emails</TableCell>
                <TableCell align="right" sx={hideBelowSm}>Active contacts</TableCell>
                <TableCell sx={hideBelowMd}>Created</TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {loading && sequences.length === 0 ? [0, 1, 2, 3].map((i) => (
                <TableRow key={i}><TableCell colSpan={6}><Skeleton width={`${80 - i * 8}%`} /></TableCell></TableRow>
              )) : shown.length === 0 ? (
                <TableRow><TableCell colSpan={6}>
                  <EmptyState
                    icon={<TimelineOutlined />} title={filtersActive ? 'No automations match these filters' : 'No email automations yet'}
                    description={filtersActive ? 'Try another word, status or type.' : 'Start one with New Automation. It stays paused until you make it active.'}
                  />
                </TableCell></TableRow>
              ) : shown.map((sequence) => (
                <TableRow key={sequence.id} hover sx={{ cursor: 'pointer' }} onClick={() => navigate(`/email-automations/${sequence.id}`)}>
                  <TableCell>
                    <Typography sx={{ fontWeight: 600, fontSize: '0.875rem', overflowWrap: 'anywhere' }}>{sequence.name}</Typography>
                    {sequence.description && <Typography variant="body2" color="text.secondary" sx={{ overflowWrap: 'anywhere' }}>{sequence.description}</Typography>}
                  </TableCell>
                  <TableCell sx={hideBelowSm}>{automationTypeLabel(sequence.sequence_type)}</TableCell>
                  <TableCell><Chip size="small" label={humanize(sequence.status)} color={automationTone(sequence.status)} /></TableCell>
                  <TableCell align="right" sx={hideBelowSm}>{sequence.total_steps}</TableCell>
                  <TableCell align="right" sx={hideBelowSm}>{sequence.active_enrollments}</TableCell>
                  <TableCell sx={{ ...hideBelowMd, whiteSpace: 'nowrap' }}>{formatDate(sequence.created_at)}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </TableContainer>
        <TablePagination
          component="div" rowsPerPageOptions={[...ROWS_PER_PAGE_OPTIONS]} count={matching.length} rowsPerPage={size} page={currentPage}
          onPageChange={(_, next) => list.set('page', next)}
          onRowsPerPageChange={(e) => { list.set('size', Number(e.target.value)); list.set('page', 0); }}
        />
      </Paper>
      <SequenceForm
        open={formOpen} onClose={() => setFormOpen(false)}
        onSuccess={(saved) => { setFormOpen(false); if (saved?.id) navigate(`/email-automations/${saved.id}`); else load(); }}
      />
    </Box>
  );
};

export default EmailAutomations;
