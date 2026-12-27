import React, { useCallback, useEffect, useState } from 'react';
import {
  Alert, Avatar, Box, Button, Checkbox, Chip, FormControl, FormControlLabel, IconButton, InputLabel, Link, MenuItem, Select, Skeleton,
  Snackbar, TextField, Tooltip, Typography,
} from '@mui/material';
import { DeleteOutline, FileDownloadOutlined, LockOutlined } from '@mui/icons-material';
import { formatDistanceToNow } from 'date-fns';
import { Link as RouterLink, useNavigate, useParams } from 'react-router-dom';
import SafeHtml from '../components/SafeHtml';
import TicketCaseCard from '../components/TicketCaseCard';
import { ConfirmDialog, DetailField, EmptyState, PageHeader, ProductChip, SectionCard } from '../components/ui';
import ApiService from '../services/api';
import { formatDate, formatDateTime, initialsOf, statusTone } from '../theme';
import { Ticket, TicketAttachment, User } from '../types';
import { apiErrorMessage, logApiError } from '../utils/logApiError';
import { peopleOptions } from '../utils/people';
import { assignTicket, labelOf, TICKET_CATEGORIES, TICKET_PRIORITIES, TICKET_STATUSES, ticketTone } from '../utils/tickets';

const fileSize = (bytes: number) => (bytes < 1024 ? `${bytes} bytes` : bytes < 1024 * 1024 ? `${Math.round(bytes / 1024)} KB` : `${(bytes / 1024 / 1024).toFixed(1)} MB`);
const hours = (value: number | null) => {
  if (value === null || value === undefined) return '';
  if (value < 1) return 'within the hour';
  return value < 48 ? `after ${Math.round(value)} h` : `after ${Math.round(value / 24)} days`;
};

const TicketDetail: React.FC = () => {
  const navigate = useNavigate();
  const { id } = useParams<{ id: string }>();
  const [ticket, setTicket] = useState<Ticket | null>(null);
  const [users, setUsers] = useState<User[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');
  const [saving, setSaving] = useState(false);
  const [comment, setComment] = useState('');
  const [internal, setInternal] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [fileToDelete, setFileToDelete] = useState<TicketAttachment | null>(null);

  const loadTicket = useCallback(async () => {
    if (id) setTicket(await ApiService.getTicket(id));
  }, [id]);

  useEffect(() => {
    setLoading(true);
    loadTicket()
      .catch((err) => logApiError('Failed to load ticket:', err))
      .finally(() => setLoading(false));
    ApiService.getUsers({ page_size: 1000 })
      .then((response) => setUsers(response.results || []))
      .catch((err) => logApiError('Failed to load users:', err));
  }, [loadTicket]);

  /** Saves a change, then shows the ticket as the server has it. */
  const change = async (action: () => Promise<unknown>, done: string, failed: string) => {
    setSaving(true);
    setError('');
    try {
      await action();
      await loadTicket();
      setMessage(done);
      return true;
    } catch (err) {
      logApiError(failed, err);
      setError(apiErrorMessage(err, failed));
      return false;
    } finally {
      setSaving(false);
    }
  };

  if (loading) {
    return (
      <Box>
        <Skeleton width={320} height={48} />
        <Skeleton width={220} sx={{ mb: 3 }} />
        <Skeleton variant="rounded" height={320} />
      </Box>
    );
  }
  if (!ticket) {
    return (
      <EmptyState
        title="This ticket could not be opened" description="It may have been deleted, or you may not have access to it."
        action={<Button variant="contained" onClick={() => navigate('/tickets')}>Back to tickets</Button>}
      />
    );
  }

  const addComment = async () => {
    const saved = await change(
      () => ApiService.addTicketComment(ticket.id, { text: comment.trim(), is_internal: internal }),
      internal ? 'Internal note added' : 'Comment added', 'The comment could not be saved.'
    );
    if (saved) {
      setComment('');
      setInternal(false);
    }
  };
  const addFile = (event: React.ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    event.target.value = ''; // so the same file can be chosen again
    if (file) change(() => ApiService.uploadTicketAttachment(ticket.id, file), 'File added', 'The file could not be added.');
  };
  const comments = [...(ticket.comments || [])].sort((a, b) => new Date(a.created_at).getTime() - new Date(b.created_at).getTime());

  return (
    <Box>
      <PageHeader
        breadcrumbs={[{ label: 'Tickets', to: '/tickets' }, { label: ticket.ticket_number }]}
        title={ticket.subject}
        subtitle={<><Link component={RouterLink} to={`/companies/${ticket.company}`} color="inherit" underline="hover">{ticket.company_name}</Link>{` · created ${formatDate(ticket.created_at)}${ticket.created_by_name ? ` by ${ticket.created_by_name}` : ''}`}</>}
        meta={
          <>
            <Chip size="small" label={labelOf(TICKET_STATUSES, ticket.status)} color={ticketTone(ticket.status)} />
            <Chip size="small" variant="outlined" label={labelOf(TICKET_PRIORITIES, ticket.priority)} color={statusTone(ticket.priority)} />
            {ticket.is_overdue && <Chip size="small" label="Overdue" color="error" />}
          </>
        }
        actions={
          <>
            <Button color="error" onClick={() => setConfirmDelete(true)}>Delete</Button>
            <Button variant="contained" onClick={() => navigate(`/tickets/${ticket.id}/edit`)}>Edit</Button>
          </>
        }
      />

      {error && <Alert severity="error" sx={{ mb: 2 }} onClose={() => setError('')}>{error}</Alert>}

      <Box sx={{ display: 'grid', gridTemplateColumns: { xs: 'minmax(0, 1fr)', md: 'minmax(0, 5fr) minmax(0, 3fr)' }, gap: 2.5, alignItems: 'start' }}>
        <Box sx={{ display: 'grid', gap: 2.5, minWidth: 0 }}>
          <SectionCard title="Description"><SafeHtml html={ticket.description} /></SectionCard>

          <SectionCard title="Conversation">
            {comments.length === 0 && <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>No comments yet.</Typography>}
            {comments.map((item) => (
              <Box
                key={item.id}
                sx={{ display: 'flex', gap: 1.5, mb: 2, ...(item.is_internal && { p: 1.5, borderRadius: 2, bgcolor: 'action.hover', border: 1, borderColor: 'divider' }) }}
              >
                <Avatar sx={{ width: 32, height: 32, fontSize: '0.75rem' }}>{initialsOf(item.author_name)}</Avatar>
                <Box sx={{ minWidth: 0 }}>
                  <Typography variant="body2" component="div" sx={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', columnGap: 1 }}>
                    <strong>{item.author_name || 'Unknown'}</strong>
                    {item.is_internal && <Chip size="small" icon={<LockOutlined />} label="Internal note" />}
                    <Tooltip title={formatDateTime(item.created_at)}>
                      <Box component="span" sx={{ color: 'text.secondary' }}>{formatDistanceToNow(new Date(item.created_at), { addSuffix: true })}</Box>
                    </Tooltip>
                  </Typography>
                  <Typography variant="body2" sx={{ mt: 0.5, whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }}>{item.text}</Typography>
                </Box>
              </Box>
            ))}
            <TextField
              fullWidth multiline minRows={3} placeholder={internal ? 'Add an internal note' : 'Add a comment'} inputProps={{ 'aria-label': 'Add a comment' }}
              value={comment} onChange={(e) => setComment(e.target.value)} disabled={saving}
            />
            <Box sx={{ display: 'flex', flexWrap: 'wrap', justifyContent: 'space-between', alignItems: 'center', gap: 1, mt: 1 }}>
              <FormControlLabel control={<Checkbox checked={internal} onChange={(e) => setInternal(e.target.checked)} />} label="Internal note" />
              <Button variant="outlined" onClick={addComment} disabled={saving || !comment.trim()}>{internal ? 'Add internal note' : 'Add comment'}</Button>
            </Box>
          </SectionCard>
        </Box>

        <Box sx={{ display: 'grid', gap: 2.5, minWidth: 0 }}>
          {ticket.case && <TicketCaseCard item={ticket.case} />}
          <SectionCard title="Details">
            <Box sx={{ display: 'grid', gap: 2 }}>
              <FormControl size="small" fullWidth disabled={saving}>
                <InputLabel id="ticket-status">Status</InputLabel>
                <Select
                  labelId="ticket-status" label="Status" value={ticket.status}
                  onChange={(e) => change(() => ApiService.updateTicket(ticket.id, { status: e.target.value }), `Status changed to ${labelOf(TICKET_STATUSES, e.target.value)}`, 'The status could not be changed.')}
                >
                  {TICKET_STATUSES.map((option) => <MenuItem key={option.value} value={option.value}>{option.label}</MenuItem>)}
                </Select>
              </FormControl>
              <FormControl size="small" fullWidth disabled={saving}>
                <InputLabel id="ticket-assignee" shrink>Assignee</InputLabel>
                <Select
                  labelId="ticket-assignee" label="Assignee" displayEmpty notched value={ticket.assigned_to || ''}
                  onChange={(e) => change(() => assignTicket(ticket, e.target.value || null), e.target.value ? 'Ticket assigned' : 'Ticket unassigned', 'The assignee could not be changed.')}
                >
                  {/* A case always has an owner: it can be given to someone else, not to nobody. */}
                  {!ticket.case && <MenuItem value="">Unassigned</MenuItem>}
                  {peopleOptions(users, ticket.assigned_to, ticket.assigned_to_name).map((person) => <MenuItem key={person.value} value={person.value}>{person.label}</MenuItem>)}
                </Select>
              </FormControl>
              <Box sx={{ display: 'grid', gridTemplateColumns: 'repeat(2, minmax(0, 1fr))', gap: 2 }}>
                <DetailField label="Due">{ticket.due_date && formatDateTime(ticket.due_date)}</DetailField>
                <DetailField label="Category">{labelOf(TICKET_CATEGORIES, ticket.category)}</DetailField>
                <DetailField label="Contact">{ticket.contact_name}</DetailField>
                <DetailField label="Music zone">
                  {ticket.zone && (
                    <>
                      <Link component={RouterLink} to={`/zones/${ticket.zone}`} color="inherit" underline="hover">{ticket.zone_name}</Link>
                      <Box sx={{ mt: 0.5 }}><ProductChip value={ticket.zone_platform} /></Box>
                    </>
                  )}
                </DetailField>
                <DetailField label="First answer">{ticket.first_response_at && `${formatDate(ticket.first_response_at)}, ${hours(ticket.first_response_time_hours)}`}</DetailField>
                <DetailField label="Resolved">{ticket.resolved_at && `${formatDate(ticket.resolved_at)}, ${hours(ticket.resolution_time_hours)}`}</DetailField>
              </Box>
              {ticket.tags && (
                <Box sx={{ display: 'flex', flexWrap: 'wrap', gap: 0.5 }}>
                  {ticket.tags.split(',').map((tag) => tag.trim()).filter(Boolean).map((tag) => <Chip key={tag} size="small" label={tag} variant="outlined" />)}
                </Box>
              )}
            </Box>
          </SectionCard>

          <SectionCard
            title="Files"
            action={<Button size="small" component="label" disabled={saving}>Add file<input type="file" hidden onChange={addFile} aria-label="Add file" /></Button>}
          >
            {(ticket.attachments || []).length === 0 && <Typography variant="body2" color="text.secondary">No files yet.</Typography>}
            {(ticket.attachments || []).map((file) => (
              <Box key={file.id} sx={{ display: 'flex', alignItems: 'center', gap: 1, py: 0.5 }}>
                <Box sx={{ flex: 1, minWidth: 0 }}>
                  <Typography variant="body2" sx={{ fontWeight: 500, overflowWrap: 'anywhere' }}>{file.name}</Typography>
                  <Typography variant="caption" color="text.secondary">{fileSize(file.size)} · {formatDate(file.created_at)}</Typography>
                </Box>
                <Tooltip title="Download">
                  <IconButton size="small" component="a" href={file.file} target="_blank" rel="noopener" aria-label={`Download ${file.name}`}><FileDownloadOutlined fontSize="small" /></IconButton>
                </Tooltip>
                <Tooltip title="Delete">
                  <IconButton size="small" aria-label={`Delete ${file.name}`} onClick={() => setFileToDelete(file)}><DeleteOutline fontSize="small" /></IconButton>
                </Tooltip>
              </Box>
            ))}
          </SectionCard>
        </Box>
      </Box>

      <ConfirmDialog
        open={confirmDelete} title="Delete this ticket?" confirmLabel="Delete" destructive onClose={() => setConfirmDelete(false)}
        onConfirm={async () => { await ApiService.deleteTicket(ticket.id); navigate('/tickets'); }}
      >
        {ticket.ticket_number} will be removed. This cannot be undone. A ticket with comments cannot be deleted: close it instead.
      </ConfirmDialog>
      <ConfirmDialog
        open={Boolean(fileToDelete)} title="Delete this file?" confirmLabel="Delete" destructive onClose={() => setFileToDelete(null)}
        onConfirm={async () => {
          if (!fileToDelete) return;
          await ApiService.deleteTicketAttachment(fileToDelete.id);
          await loadTicket();
          setMessage('File deleted');
        }}
      >
        {fileToDelete?.name} will be removed from this ticket. This cannot be undone.
      </ConfirmDialog>
      <Snackbar open={Boolean(message)} autoHideDuration={4000} onClose={() => setMessage('')} message={message} />
    </Box>
  );
};

export default TicketDetail;
