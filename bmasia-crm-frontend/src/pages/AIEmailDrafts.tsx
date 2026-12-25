import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  Alert, Box, Button, Checkbox, Chip, Dialog, DialogActions, DialogContent, DialogTitle, FormControlLabel, Paper, Skeleton, Snackbar, Stack,
  Table, TableBody, TableCell, TableContainer, TableHead, TablePagination, TableRow, TextField, Typography,
} from '@mui/material';
import { MarkEmailReadOutlined } from '@mui/icons-material';
import { AIEmailDraft } from '../types';
import ApiService from '../services/api';
import { NoAnswerError } from '../utils/documentEmail';
import { EmailFrame } from '../components/EmailTemplatePreview';
import RichTextEditor from '../components/RichTextEditor';
import { ConfirmDialog, DetailField, EmptyState, FilterSelect, PageHeader } from '../components/ui';
import { useMissingPage } from '../hooks/useMissingPage';
import { ROWS_PER_PAGE_OPTIONS, useListState } from '../hooks/useListState';
import { formatDateTime, StatusTone } from '../theme';
import { hasOwnLayout } from '../utils/emailTemplates';
import { logApiError } from '../utils/logApiError';

const STATUSES: { value: AIEmailDraft['status']; label: string; tone: StatusTone }[] = [
  { value: 'pending_review', label: 'To review', tone: 'warning' },
  { value: 'approved', label: 'Approved', tone: 'success' },
  { value: 'edited', label: 'Edited and approved', tone: 'success' },
  { value: 'rejected', label: 'Rejected', tone: 'default' },
  { value: 'expired', label: 'Expired', tone: 'default' },
];
const FILTERS = [...STATUSES, { value: 'all', label: 'All' }];
const hideBelowMd = { display: { xs: 'none', md: 'table-cell' } };
const hideBelowSm = { display: { xs: 'none', sm: 'table-cell' } };
const subjectOf = (draft: AIEmailDraft) => draft.edited_subject || draft.subject;
const bodyOf = (draft: AIEmailDraft) => draft.edited_body_html || draft.body_html;
const isExpired = (draft: AIEmailDraft) => draft.is_expired || (Boolean(draft.expires_at) && new Date(draft.expires_at).getTime() < Date.now());
const canReview = (draft: AIEmailDraft) => draft.status === 'pending_review' && !isExpired(draft);

const StatusChip: React.FC<{ draft: AIEmailDraft }> = ({ draft }) => {
  const status = STATUSES.find((s) => s.value === (draft.status === 'pending_review' && isExpired(draft) ? 'expired' : draft.status));
  return <Chip size="small" label={status?.label || draft.status} color={status?.tone || 'default'} />;
};

const AIEmailDrafts: React.FC = () => {
  const [drafts, setDrafts] = useState<AIEmailDraft[]>([]);
  const [totalCount, setTotalCount] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');
  /** About one document or email; it stays until it is dismissed, also when the list is loaded again. */
  const [warning, setWarning] = useState('');

  const [draft, setDraft] = useState<AIEmailDraft | null>(null);
  const [open, setOpen] = useState(false);
  const [editing, setEditing] = useState(false);
  const [subject, setSubject] = useState('');
  const [body, setBody] = useState('');
  const [asking, setAsking] = useState<{ open: boolean; kind: 'send' | 'reject' }>({ open: false, kind: 'send' });
  const [pauseToo, setPauseToo] = useState(false);

  const list = useListState({ status: 'pending_review', page: 0, size: 25 }, { status: FILTERS.map((s) => s.value) });
  const { status, page, size } = list.values;

  const latest = useRef(0);
  const showPageBefore = useMissingPage(totalCount, size, (previous) => list.set('page', previous));
  const load = useCallback(async () => {
    const request = ++latest.current;
    setLoading(true);
    setError('');
    try {
      const response = await ApiService.getAIEmailDrafts({ page: page + 1, page_size: size, ...(status !== 'all' && { status }) });
      if (request !== latest.current) return;
      setDrafts(response.results || []);
      setTotalCount(response.count || 0);
    } catch (err: any) {
      if (request !== latest.current) return;
      if (showPageBefore(err, page)) return;
      logApiError('AI email drafts error:', err);
      setError('The drafts could not be loaded.');
      setDrafts([]);
    } finally {
      if (request === latest.current) setLoading(false);
    }
    // list.set keeps its identity
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [status, page, size]);
  useEffect(() => { load(); }, [load]);

  const show = (next: AIEmailDraft) => {
    setDraft(next);
    setSubject(subjectOf(next));
    setBody(bodyOf(next));
    setEditing(false);
    setOpen(true);
  };
  const ask = (kind: 'send' | 'reject') => { setPauseToo(false); setAsking({ open: true, kind }); };

  const changed = draft && (subject !== subjectOf(draft) || body !== bodyOf(draft));
  const send = async () => {
    if (!draft) return;
    try {
      if (changed) await ApiService.editAndApproveAIEmailDraft(draft.id, { subject: subject.trim(), body_html: body });
      else await ApiService.approveAIEmailDraft(draft.id);
    } catch (err) {
      load(); // someone else may have handled this draft
      if (err instanceof NoAnswerError) { // it may have gone out: no second Send from here
        setOpen(false);
        setWarning(`The email to ${draft.contact_email} may have gone out: no answer came from the server. Check its status here before sending it again.`);
      }
      throw err;
    }
    setOpen(false);
    setMessage(`Sent to ${draft.contact_email}`);
    load();
  };
  const reject = async () => {
    if (!draft) return;
    await ApiService.rejectAIEmailDraft(draft.id, { pause_sequence: pauseToo });
    setOpen(false);
    setMessage('Rejected. This email is not sent.');
    load();
  };
  const hasText = Boolean(new DOMParser().parseFromString(body, 'text/html').body.textContent?.trim());

  return (
    <Box>
      <PageHeader title="AI email drafts" subtitle="Emails to prospects, written by AI. None is sent until someone approves it." />
      {warning && <Alert severity="warning" sx={{ mb: 2, overflowWrap: 'anywhere' }} onClose={() => setWarning('')}>{warning}</Alert>}
      {error && <Alert severity="error" sx={{ mb: 2 }} action={<Button color="inherit" size="small" onClick={load}>Try again</Button>}>{error}</Alert>}
      <Paper sx={{ overflow: 'hidden' }}>
        <Box sx={{ p: 2, display: 'flex', gap: 1.5, flexWrap: 'wrap', borderBottom: 1, borderColor: 'divider' }}>
          <FilterSelect label="Status" value={status} options={FILTERS} onChange={(value) => { list.set('status', value); list.set('page', 0); }} minWidth={180} />
        </Box>
        <TableContainer sx={{ borderRadius: 0 }}>
          <Table aria-label="AI email drafts">
            <TableHead>
              <TableRow>
                <TableCell>Contact</TableCell>
                <TableCell sx={hideBelowSm}>Subject</TableCell>
                <TableCell sx={hideBelowMd}>Sequence</TableCell>
                <TableCell>Status</TableCell>
                <TableCell sx={hideBelowMd}>Review before</TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {loading && drafts.length === 0 ? [0, 1, 2, 3].map((i) => (
                <TableRow key={i}><TableCell colSpan={5}><Skeleton width={`${80 - i * 8}%`} /></TableCell></TableRow>
              )) : drafts.length === 0 ? (
                <TableRow><TableCell colSpan={5}>
                  <EmptyState
                    icon={<MarkEmailReadOutlined />} title={status === 'pending_review' ? 'Nothing to review' : 'No drafts with this status'}
                    description={status === 'pending_review' ? 'New drafts from prospecting sequences appear here.' : 'Choose another status.'}
                  />
                </TableCell></TableRow>
              ) : drafts.map((row) => (
                <TableRow key={row.id} hover sx={{ cursor: 'pointer' }} onClick={() => show(row)}>
                  <TableCell>
                    <Typography sx={{ fontWeight: 600, fontSize: '0.875rem', overflowWrap: 'anywhere' }}>{row.contact_name || row.contact_email}</Typography>
                    <Typography variant="body2" color="text.secondary" sx={{ overflowWrap: 'anywhere' }}>{row.company_name}</Typography>
                  </TableCell>
                  <TableCell sx={{ ...hideBelowSm, overflowWrap: 'anywhere' }}>{subjectOf(row)}</TableCell>
                  <TableCell sx={hideBelowMd}>{row.sequence_name}, step {row.step_number}</TableCell>
                  <TableCell><StatusChip draft={row} /></TableCell>
                  <TableCell sx={{ ...hideBelowMd, whiteSpace: 'nowrap' }}>{row.status === 'pending_review' ? formatDateTime(row.expires_at) || '—' : '—'}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </TableContainer>
        <TablePagination
          component="div" rowsPerPageOptions={[...ROWS_PER_PAGE_OPTIONS]} count={totalCount} rowsPerPage={size}
          page={Math.min(page, Math.max(0, Math.ceil(totalCount / size) - 1))} onPageChange={(_, next) => list.set('page', next)}
          onRowsPerPageChange={(e) => { list.set('size', Number(e.target.value)); list.set('page', 0); }}
        />
      </Paper>

      <Dialog
        open={open} onClose={(_, reason) => { if (!(editing && reason === 'backdropClick')) setOpen(false); }}
        maxWidth="md" fullWidth aria-labelledby="draft-title"
      >
        {draft && (
          <>
            <DialogTitle id="draft-title">{editing ? 'Edit email' : canReview(draft) ? 'Review email' : 'Email'}</DialogTitle>
            <DialogContent>
              <Stack spacing={2.5} sx={{ pt: 1 }}>
                <Box sx={{ display: 'grid', gap: 2, gridTemplateColumns: { xs: '1fr', sm: '1fr 1fr' } }}>
                  <DetailField label="To">{[draft.contact_name, draft.contact_email].filter(Boolean).join(', ')}</DetailField>
                  <DetailField label="Company">{draft.company_name}</DetailField>
                  <DetailField label="Sequence">{draft.sequence_name}, step {draft.step_number}</DetailField>
                  <DetailField label="Status"><StatusChip draft={draft} /></DetailField>
                </Box>
                {editing ? (
                  <>
                    <TextField label="Subject" required fullWidth value={subject} onChange={(e) => setSubject(e.target.value)} />
                    {hasOwnLayout(bodyOf(draft)) ? (
                      <TextField label="Email (HTML)" required fullWidth multiline minRows={10} maxRows={20} value={body} onChange={(e) => setBody(e.target.value)} inputProps={{ spellCheck: false, style: { fontFamily: 'monospace', fontSize: '0.8125rem' } }} />
                    ) : <RichTextEditor label="Email" required forEmail minHeight={240} value={body} onChange={setBody} />}
                  </>
                ) : (
                  <>
                    <Typography sx={{ fontWeight: 600, overflowWrap: 'anywhere' }}>{subject}</Typography>
                    <EmailFrame html={body} height={320} />
                  </>
                )}
              </Stack>
            </DialogContent>
            <DialogActions sx={{ flexWrap: 'wrap', rowGap: 1 }}>
              <Button onClick={() => setOpen(false)}>Close</Button>
              {canReview(draft) && (
                <>
                  <Button color="error" onClick={() => ask('reject')}>Reject</Button>
                  <Button onClick={() => setEditing(!editing)} disabled={editing && !hasText}>{editing ? 'Show Email' : 'Edit'}</Button>
                  <Button variant="contained" disabled={!subject.trim() || !hasText} onClick={() => ask('send')}>Approve and Send</Button>
                </>
              )}
            </DialogActions>
          </>
        )}
      </Dialog>

      <ConfirmDialog
        sendKey={asking.kind === 'send' ? { kind: 'draft', id: draft?.id } : undefined}
        open={asking.open} destructive={asking.kind === 'reject'} onClose={() => setAsking((prev) => ({ ...prev, open: false }))}
        title={asking.kind === 'send' ? `Send this email to ${draft?.contact_email || 'the contact'}?` : 'Reject this email?'}
        confirmLabel={asking.kind === 'send' ? 'Approve and Send' : 'Reject'} onConfirm={asking.kind === 'send' ? send : reject}
      >
        {asking.kind === 'send' ? `Subject: ${subject}` : (
          <FormControlLabel control={<Checkbox checked={pauseToo} onChange={(e) => setPauseToo(e.target.checked)} />} label="Also pause the sequence for this contact" />
        )}
      </ConfirmDialog>
      <Snackbar open={Boolean(message)} autoHideDuration={4000} onClose={() => setMessage('')} message={message} />
    </Box>
  );
};

export default AIEmailDrafts;
