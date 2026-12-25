import React, { useCallback, useEffect, useState } from 'react';
import {
  Alert, Box, Button, Chip, IconButton, Menu, MenuItem, Paper, Skeleton, Snackbar, Table, TableBody, TableCell, TableContainer, TableHead,
  TableRow, Typography,
} from '@mui/material';
import { Add, GroupOutlined, MoreVert } from '@mui/icons-material';
import { Link as RouterLink, useNavigate } from 'react-router-dom';
import { CustomerSegment } from '../types';
import ApiService from '../services/api';
import EnrollSegmentDialog from '../components/EnrollSegmentDialog';
import { ConfirmDialog, EmptyState, PageHeader } from '../components/ui';
import { formatDate, humanize, visuallyHidden } from '../theme';
import { automationTone } from '../utils/emailAutomations';
import { loadAll } from '../utils/loadAll';
import { apiErrorMessage, logApiError } from '../utils/logApiError';

const hideBelowMd = { display: { xs: 'none', md: 'table-cell' } };
const hideBelowSm = { display: { xs: 'none', sm: 'table-cell' } };

const Segments: React.FC = () => {
  const navigate = useNavigate();
  const [segments, setSegments] = useState<CustomerSegment[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');
  const [failure, setFailure] = useState('');
  const [menu, setMenu] = useState<{ anchor: HTMLElement; segment: CustomerSegment } | null>(null);
  const [deleting, setDeleting] = useState<{ open: boolean; segment?: CustomerSegment }>({ open: false });
  const [adding, setAdding] = useState<CustomerSegment | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      setSegments(await loadAll<CustomerSegment>((params) => ApiService.getSegments(params)));
    } catch (err) {
      logApiError('Failed to load segments:', err);
      setError('The segments could not be loaded.');
    } finally {
      setLoading(false);
    }
  }, []);
  useEffect(() => { load(); }, [load]);

  const act = async (action: () => Promise<unknown>, done: string, failed: string) => {
    setMenu(null);
    try {
      await action();
      setMessage(done);
      load();
    } catch (err) {
      logApiError(failed, err);
      setFailure(apiErrorMessage(err, failed));
    }
  };

  const duplicate = (segment: CustomerSegment) => {
    // The server refuses a name that is taken, so a second copy gets a number.
    const taken = new Set(segments.map((s) => s.name));
    let name = `${segment.name} (Copy)`;
    for (let n = 2; taken.has(name); n += 1) name = `${segment.name} (Copy ${n})`;
    act(() => ApiService.duplicateSegment(segment.id, { name }), 'Copy made', 'The segment could not be copied.');
  };

  return (
    <Box>
      <PageHeader
        title="Segments" subtitle="Groups of contacts for email automations."
        actions={<Button variant="contained" startIcon={<Add />} component={RouterLink} to="/segments/new">New Segment</Button>}
      />
      {error && <Alert severity="error" sx={{ mb: 2 }} action={<Button color="inherit" size="small" onClick={load}>Try again</Button>}>{error}</Alert>}
      <Paper sx={{ overflow: 'hidden' }}>
        <TableContainer sx={{ borderRadius: 0 }}>
          <Table aria-label="Segments">
            <TableHead>
              <TableRow>
                <TableCell>Segment</TableCell>
                <TableCell sx={hideBelowSm}>Members are</TableCell>
                <TableCell sx={hideBelowSm}>Status</TableCell>
                <TableCell align="right">Members</TableCell>
                <TableCell sx={hideBelowMd}>Last used</TableCell>
                <TableCell align="right"><Box component="span" sx={visuallyHidden}>Actions</Box></TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {loading && segments.length === 0 ? [0, 1, 2, 3].map((i) => (
                <TableRow key={i}><TableCell colSpan={6}><Skeleton width={`${80 - i * 8}%`} /></TableCell></TableRow>
              )) : segments.length === 0 ? (
                <TableRow><TableCell colSpan={6}>
                  <EmptyState icon={<GroupOutlined />} title="No segments yet" description="Make one with New Segment, for example all hotels in Thailand." />
                </TableCell></TableRow>
              ) : segments.map((segment) => (
                <TableRow key={segment.id} hover sx={{ cursor: 'pointer' }} onClick={() => navigate(`/segments/${segment.id}/edit`)}>
                  <TableCell>
                    <Typography sx={{ fontWeight: 600, fontSize: '0.875rem', overflowWrap: 'anywhere' }}>{segment.name}</Typography>
                    {segment.description && <Typography variant="body2" color="text.secondary" sx={{ overflowWrap: 'anywhere' }}>{segment.description}</Typography>}
                  </TableCell>
                  <TableCell sx={hideBelowSm}>{segment.segment_type === 'dynamic' ? 'Found by rules' : 'A fixed list'}</TableCell>
                  <TableCell sx={hideBelowSm}><Chip size="small" label={humanize(segment.status)} color={automationTone(segment.status)} /></TableCell>
                  <TableCell align="right">{segment.member_count.toLocaleString('en-US')}</TableCell>
                  <TableCell sx={{ ...hideBelowMd, whiteSpace: 'nowrap' }}>{formatDate(segment.last_used_at) || '—'}</TableCell>
                  <TableCell align="right" onClick={(e) => e.stopPropagation()}>
                    <IconButton size="small" aria-label={`Actions for ${segment.name}`} onClick={(e) => setMenu({ anchor: e.currentTarget, segment })}><MoreVert fontSize="small" /></IconButton>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </TableContainer>
      </Paper>

      <Menu anchorEl={menu?.anchor} open={Boolean(menu)} onClose={() => setMenu(null)}>
        <MenuItem onClick={() => navigate(`/segments/${menu!.segment.id}/edit`)}>Edit</MenuItem>
        {menu?.segment.segment_type === 'dynamic' && (
          <MenuItem onClick={() => act(() => ApiService.recalculateSegment(menu.segment.id), 'Members counted again', 'The members could not be counted.')}>Count members again</MenuItem>
        )}
        <MenuItem onClick={() => { setAdding(menu!.segment); setMenu(null); }}>Add to automation</MenuItem>
        <MenuItem onClick={() => duplicate(menu!.segment)}>Duplicate</MenuItem>
        <MenuItem sx={{ color: 'error.main' }} onClick={() => { setDeleting({ open: true, segment: menu!.segment }); setMenu(null); }}>Delete</MenuItem>
      </Menu>
      <ConfirmDialog
        open={deleting.open} destructive title={`Delete ${deleting.segment?.name || ''}?`} confirmLabel="Delete" onClose={() => setDeleting((prev) => ({ ...prev, open: false }))}
        onConfirm={async () => { await ApiService.deleteSegment(deleting.segment!.id); setMessage('Segment deleted'); load(); }}
      >
        The contacts stay in the CRM. This cannot be undone.
      </ConfirmDialog>
      {adding && <EnrollSegmentDialog open segment={adding} onClose={() => { setAdding(null); load(); }} />}
      <Snackbar open={Boolean(message)} autoHideDuration={4000} onClose={() => setMessage('')} message={message} />
      <Snackbar open={Boolean(failure)} onClose={(_, reason) => { if (reason !== 'clickaway') setFailure(''); }}>
        <Alert severity="error" variant="filled" onClose={() => setFailure('')}>{failure}</Alert>
      </Snackbar>
    </Box>
  );
};

export default Segments;
