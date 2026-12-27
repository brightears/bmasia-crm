import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  Alert, Box, Button, Chip, Dialog, DialogActions, DialogContent, DialogTitle, FormControl, IconButton, InputAdornment, InputLabel, Menu,
  MenuItem, Paper, Select, Skeleton, Snackbar, Table, TableBody, TableCell, TableContainer, TableHead, TablePagination, TableRow,
  TextField, Typography,
} from '@mui/material';
import { Add, MoreVert, Search, SupportAgentOutlined } from '@mui/icons-material';
import { formatDistanceToNow } from 'date-fns';
import { useNavigate } from 'react-router-dom';
import { Ticket, User } from '../types';
import ApiService from '../services/api';
import { ConfirmDialog, EmptyState, FilterSelect, PageHeader } from '../components/ui';
import { useMissingPage } from '../hooks/useMissingPage';
import { optionValues, ROWS_PER_PAGE_OPTIONS, useListState } from '../hooks/useListState';
import { useListSearchBox } from '../hooks/useListSearchBox';
import { formatDate, statusTone, visuallyHidden } from '../theme';
import { apiErrorMessage, logApiError } from '../utils/logApiError';
import { peopleOptions } from '../utils/people';
import { assignTicket, labelOf, TICKET_CATEGORIES, TICKET_PRIORITIES, TICKET_STATUSES, ticketTone, toldShort } from '../utils/tickets';

const SHOW_OPTIONS = [
  { value: 'all', label: 'All tickets' },
  { value: 'open', label: 'Open' },
  { value: 'my_tickets', label: 'My tickets' },
  { value: 'unassigned', label: 'Unassigned' },
];
const ALL = { value: '', label: 'All' };
const STATUS_OPTIONS = [ALL, ...TICKET_STATUSES];
const PRIORITY_OPTIONS = [ALL, ...TICKET_PRIORITIES];

const hideBelowMd = { display: { xs: 'none', md: 'table-cell' } };
const hideBelowLg = { display: { xs: 'none', lg: 'table-cell' } };
const hideBelowSm = { display: { xs: 'none', sm: 'table-cell' } };

const Tickets: React.FC = () => {
  const navigate = useNavigate();
  const [tickets, setTickets] = useState<Ticket[]>([]);
  const [totalCount, setTotalCount] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');
  const [users, setUsers] = useState<User[]>([]);
  const [menu, setMenu] = useState<{ anchor: HTMLElement; ticket: Ticket } | null>(null);
  const [ticketToDelete, setTicketToDelete] = useState<Ticket | null>(null);
  const [assigning, setAssigning] = useState<{ ticket: Ticket; userId: string } | null>(null);

  // Search, filters and page live in the address, so Back returns to the same view.
  const list = useListState(
    { q: '', filter: 'all' as string, status: '', priority: '', page: 0, size: 25 },
    { filter: optionValues(SHOW_OPTIONS), status: optionValues(STATUS_OPTIONS), priority: optionValues(PRIORITY_OPTIONS) }
  );
  const { q, filter, status, priority, page, size } = list.values;
  const setFilter = (key: 'filter' | 'status' | 'priority') => (value: string) => { list.set(key, value); list.set('page', 0); };
  const searchBox = useListSearchBox(q, (text) => { list.set('q', text); list.set('page', 0); });
  const filtersActive = Boolean(q || status || priority || filter !== 'all');

  const latest = useRef(0);
  const showPageBefore = useMissingPage(totalCount, size, (previous) => list.set('page', previous));
  const loadTickets = useCallback(async () => {
    const request = ++latest.current;
    setLoading(true);
    setError('');
    try {
      const response = await ApiService.getTickets({
        page: page + 1,
        page_size: size,
        ...(q && { search: q }),
        ...(status && { status }),
        ...(priority && { priority }),
        ...(filter !== 'all' && { [filter]: 'true' }),
      });
      if (request !== latest.current) return;
      setTickets(response.results || []);
      setTotalCount(response.count || 0);
    } catch (err: any) {
      if (request !== latest.current) return;
      // The page in the address is past the end, for example after a delete.
      if (showPageBefore(err, page)) return;
      logApiError('Failed to load tickets:', err);
      setError('The tickets could not be loaded.');
      setTickets([]);
    } finally {
      if (request === latest.current) setLoading(false);
    }
    // list.set keeps its identity
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [q, filter, status, priority, page, size]);

  useEffect(() => { loadTickets(); }, [loadTickets]);

  const openAssign = (ticket: Ticket) => {
    setAssigning({ ticket, userId: ticket.assigned_to || '' });
    if (users.length === 0) {
      ApiService.getUsers({ page_size: 1000 }).then((r) => setUsers(r.results)).catch((err) => logApiError('Failed to load users:', err));
    }
  };

  const saveAssign = async () => {
    if (!assigning) return;
    const { ticket, userId } = assigning;
    setAssigning(null);
    try {
      await assignTicket(ticket, userId || null);
      setMessage(userId ? `${ticket.ticket_number} assigned` : `${ticket.ticket_number} is now unassigned`);
      await loadTickets();
    } catch (err) {
      logApiError('Failed to assign ticket:', err);
      setError(apiErrorMessage(err, 'The ticket could not be assigned.'));
    }
  };

  const fromMenu = (action: (ticket: Ticket) => void) => () => { if (menu) action(menu.ticket); setMenu(null); };

  return (
    <Box>
      <PageHeader
        title="Tickets"
        subtitle="Support requests from clients, with who is on them and how urgent they are."
        actions={<Button variant="contained" startIcon={<Add />} onClick={() => navigate('/tickets/new')}>New Ticket</Button>}
      />

      {error && (
        <Alert severity="error" sx={{ mb: 2 }} onClose={() => setError('')} action={<Button color="inherit" size="small" onClick={loadTickets}>Try again</Button>}>
          {error}
        </Alert>
      )}

      <Paper sx={{ overflow: 'hidden' }}>
        <Box sx={{ p: 2, display: 'flex', gap: 1.5, alignItems: 'center', flexWrap: 'wrap', borderBottom: 1, borderColor: 'divider' }}>
          <TextField
            sx={{ flex: '1 1 240px', maxWidth: { md: 380 } }}
            inputProps={{ 'aria-label': 'Search tickets' }}
            placeholder="Search by number, subject or company"
            value={searchBox.value}
            onChange={(e) => searchBox.onChange(e.target.value)}
            InputProps={{ startAdornment: <InputAdornment position="start"><Search /></InputAdornment> }}
          />
          <FilterSelect label="Show" value={filter} onChange={setFilter('filter')} options={SHOW_OPTIONS} />
          <FilterSelect label="Status" value={status} onChange={setFilter('status')} options={STATUS_OPTIONS} />
          <FilterSelect label="Priority" value={priority} onChange={setFilter('priority')} options={PRIORITY_OPTIONS} />
          {filtersActive && (
            <Button
              size="small" color="inherit"
              onClick={() => { searchBox.onChange(''); list.set('q', ''); list.set('filter', 'all'); list.set('status', ''); setFilter('priority')(''); }}
            >
              Clear filters
            </Button>
          )}
        </Box>

        <TableContainer sx={{ borderRadius: 0 }}>
          <Table aria-label="Tickets">
            <TableHead>
              <TableRow>
                <TableCell>Ticket</TableCell>
                <TableCell sx={hideBelowMd}>Company</TableCell>
                <TableCell>Status</TableCell>
                <TableCell sx={hideBelowSm}>Priority</TableCell>
                <TableCell sx={hideBelowMd}>Assignee</TableCell>
                <TableCell sx={hideBelowLg}>Created</TableCell>
                <TableCell align="right" sx={hideBelowSm}><Box component="span" sx={visuallyHidden}>Actions</Box></TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {loading && tickets.length === 0 ? (
                Array.from({ length: 6 }).map((_, i) => (
                  <TableRow key={i}><TableCell colSpan={7}><Skeleton width={`${80 - i * 6}%`} /></TableCell></TableRow>
                ))
              ) : tickets.length === 0 ? (
                <TableRow>
                  <TableCell colSpan={7}>
                    <EmptyState
                      icon={<SupportAgentOutlined />}
                      title={filtersActive ? 'No tickets match these filters' : 'No tickets yet'}
                      description={filtersActive ? 'Try a different search or clear the filters.' : 'Create a ticket when a client reports a problem.'}
                    />
                  </TableCell>
                </TableRow>
              ) : tickets.map((ticket) => (
                <TableRow key={ticket.id} hover sx={{ cursor: 'pointer' }} onClick={() => navigate(`/tickets/${ticket.id}`)}>
                  <TableCell>
                    <Typography sx={{ fontWeight: 600, fontSize: '0.875rem', overflowWrap: 'anywhere' }}>{ticket.subject}</Typography>
                    <Typography variant="body2" color="text.secondary">
                      {ticket.ticket_number}
                      <Box component="span" sx={{ display: { md: 'none' } }}> · {ticket.company_name}</Box>
                      <Box component="span" sx={{ display: { xs: 'none', md: 'inline' } }}> · {labelOf(TICKET_CATEGORIES, ticket.category)}</Box>
                    </Typography>
                  </TableCell>
                  <TableCell sx={hideBelowMd}>{ticket.company_name}</TableCell>
                  <TableCell>
                    <Chip size="small" label={labelOf(TICKET_STATUSES, ticket.status)} color={ticketTone(ticket.status)} />
                    {ticket.is_overdue && <Typography variant="caption" display="block" sx={{ color: 'error.main', fontWeight: 600, mt: 0.5 }}>Overdue</Typography>}
                  </TableCell>
                  <TableCell sx={hideBelowSm}>
                    <Chip size="small" variant="outlined" label={labelOf(TICKET_PRIORITIES, ticket.priority)} color={statusTone(ticket.priority)} />
                  </TableCell>
                  <TableCell sx={hideBelowMd}>
                    {ticket.case?.agent_name || ticket.case?.person_name || ticket.assigned_to_name || <Typography variant="body2" color="text.secondary">Unassigned</Typography>}
                    {ticket.case && (
                      <Typography variant="body2" color="text.secondary" sx={{ maxWidth: 280, overflowWrap: 'anywhere' }}>
                        {[ticket.case.agent && ticket.case.person_name && `with ${ticket.case.person_name}`, toldShort(ticket.case),
                          `${ticket.case.evidence_count} ${ticket.case.evidence_count === 1 ? 'source' : 'sources'}`].filter(Boolean).join(' · ')}
                        <br />{ticket.case.reason}
                      </Typography>
                    )}
                  </TableCell>
                  <TableCell sx={{ ...hideBelowLg, whiteSpace: 'nowrap' }}>
                    {formatDate(ticket.created_at)}
                    <Typography variant="body2" color="text.secondary">{formatDistanceToNow(new Date(ticket.created_at), { addSuffix: true })}</Typography>
                  </TableCell>
                  <TableCell align="right" sx={hideBelowSm} onClick={(e) => e.stopPropagation()}>
                    <IconButton size="small" aria-label={`More actions for ${ticket.ticket_number}`} onClick={(e) => setMenu({ anchor: e.currentTarget, ticket })}>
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
        <MenuItem onClick={fromMenu((ticket) => navigate(`/tickets/${ticket.id}/edit`))}>Edit</MenuItem>
        <MenuItem onClick={fromMenu(openAssign)}>Assign</MenuItem>
        <MenuItem onClick={fromMenu(setTicketToDelete)} sx={{ color: 'error.main' }}>Delete</MenuItem>
      </Menu>

      <Dialog open={Boolean(assigning)} onClose={() => setAssigning(null)} maxWidth="xs" fullWidth aria-labelledby="assign-title">
        <DialogTitle id="assign-title">Assign {assigning?.ticket.ticket_number}</DialogTitle>
        <DialogContent>
          <FormControl fullWidth sx={{ mt: 1 }}>
            <InputLabel id="assign-person" shrink>Assignee</InputLabel>
            <Select
              labelId="assign-person" label="Assignee" displayEmpty notched value={assigning?.userId || ''}
              onChange={(e) => setAssigning((current) => current && { ...current, userId: e.target.value })}
            >
              {!assigning?.ticket.case && <MenuItem value="">Unassigned</MenuItem>}
              {peopleOptions(users, assigning?.ticket.assigned_to, assigning?.ticket.assigned_to_name).map((person) => (
                <MenuItem key={person.value} value={person.value}>{person.label}</MenuItem>
              ))}
            </Select>
          </FormControl>
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setAssigning(null)}>Cancel</Button>
          <Button variant="contained" onClick={saveAssign}>Save</Button>
        </DialogActions>
      </Dialog>

      <ConfirmDialog
        open={Boolean(ticketToDelete)} title="Delete this ticket?" confirmLabel="Delete" destructive onClose={() => setTicketToDelete(null)}
        onConfirm={async () => {
          if (!ticketToDelete) return;
          await ApiService.deleteTicket(ticketToDelete.id);
          setMessage('Ticket deleted');
          await loadTickets();
        }}
      >
        {ticketToDelete?.ticket_number} “{ticketToDelete?.subject}” will be removed. This cannot be undone. A ticket with comments cannot be deleted: close it instead.
      </ConfirmDialog>

      <Snackbar open={Boolean(message)} autoHideDuration={4000} onClose={() => setMessage('')} message={message} />
    </Box>
  );
};

export default Tickets;
