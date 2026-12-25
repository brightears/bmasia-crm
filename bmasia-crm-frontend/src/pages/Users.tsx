import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  Alert, Avatar, Box, Button, Chip, IconButton, InputAdornment, Menu, MenuItem, Paper, Skeleton, Snackbar, Table, TableBody, TableCell,
  TableContainer, TableHead, TablePagination, TableRow, TextField, Typography,
} from '@mui/material';
import { Add, MoreVert, PeopleOutlined, Search } from '@mui/icons-material';
import { User, UserRole, USER_ROLE_LABELS } from '../types';
import ApiService from '../services/api';
import UserForm from '../components/UserForm';
import { ConfirmDialog, EmptyState, FilterSelect, PageHeader } from '../components/ui';
import { useAuth } from '../contexts/AuthContext';
import { useMissingPage } from '../hooks/useMissingPage';
import { ROWS_PER_PAGE_OPTIONS, useListState } from '../hooks/useListState';
import { useListSearchBox } from '../hooks/useListSearchBox';
import { formatDate, initialsOf, statusTone, visuallyHidden } from '../theme';
import { apiErrorMessage, logApiError } from '../utils/logApiError';

const ROLES = [{ value: '', label: 'All' }, ...Object.entries(USER_ROLE_LABELS).map(([value, label]) => ({ value, label }))];
const STATUSES = [{ value: '', label: 'All' }, { value: 'true', label: 'Active' }, { value: 'false', label: 'Not active' }];
const hideBelowMd = { display: { xs: 'none', md: 'table-cell' } };
const hideBelowSm = { display: { xs: 'none', sm: 'table-cell' } };

const nameOf = (user?: User | null) => (user ? user.full_name || `${user.first_name} ${user.last_name}`.trim() || user.username : '');

const Users: React.FC = () => {
  const { user: me } = useAuth();
  const [users, setUsers] = useState<User[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');
  const [totalCount, setTotalCount] = useState(0);
  const [formOpen, setFormOpen] = useState(false);
  const [editing, setEditing] = useState<User | null>(null);
  const [toDelete, setToDelete] = useState<User | null>(null);
  const [toDeactivate, setToDeactivate] = useState<User | null>(null);
  const [menu, setMenu] = useState<{ anchor: HTMLElement; user: User } | null>(null);

  const list = useListState({ q: '', role: '', active: '', page: 0, size: 25 });
  const { q, role, active, page, size } = list.values;
  const searchBox = useListSearchBox(q, (text) => { list.set('q', text); list.set('page', 0); });
  const filtersActive = Boolean(q || role || active);

  const latest = useRef(0);
  const showPageBefore = useMissingPage(totalCount, size, (previous) => list.set('page', previous));
  const loadUsers = useCallback(async () => {
    const request = ++latest.current;
    setLoading(true);
    setError('');
    try {
      const response = await ApiService.getUsers({
        page: page + 1, page_size: size, ...(q && { search: q }), ...(role && { role }), ...(active && { is_active: active }),
      });
      if (request !== latest.current) return;
      setUsers(response.results || []);
      setTotalCount(response.count || 0);
    } catch (err: any) {
      if (request !== latest.current) return;
      if (showPageBefore(err, page)) return;
      logApiError('Users error:', err);
      setError('The users could not be loaded.');
      setUsers([]);
    } finally {
      if (request === latest.current) setLoading(false);
    }
    // list.set keeps its identity
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [q, role, active, page, size]);
  useEffect(() => { loadUsers(); }, [loadUsers]);

  const openForm = (user: User | null) => {
    setEditing(user);
    setFormOpen(true);
  };

  const activate = async (user: User) => {
    try {
      await ApiService.activateUser(user.id);
      setMessage(`${nameOf(user)} can sign in again`);
      loadUsers();
    } catch (err) {
      logApiError('Activate user error:', err);
      setError(apiErrorMessage(err, `${nameOf(user)} could not be activated.`));
    }
  };

  const isMe = (user: User) => user.id === me?.id;
  const fromMenu = (action: (user: User) => void) => () => { if (menu) action(menu.user); setMenu(null); };

  return (
    <Box>
      <PageHeader
        title="Users"
        subtitle="Who can sign in, and what each role can open."
        actions={<Button variant="contained" startIcon={<Add />} onClick={() => openForm(null)}>New User</Button>}
      />
      {error && <Alert severity="error" sx={{ mb: 2 }} onClose={() => setError('')} action={<Button color="inherit" size="small" onClick={loadUsers}>Try again</Button>}>{error}</Alert>}

      <Paper sx={{ overflow: 'hidden' }}>
        <Box sx={{ p: 2, display: 'flex', gap: 1.5, flexWrap: 'wrap', borderBottom: 1, borderColor: 'divider' }}>
          <TextField
            sx={{ flex: '1 1 240px', maxWidth: { md: 380 } }}
            inputProps={{ 'aria-label': 'Search users' }}
            placeholder="Search by name or email"
            value={searchBox.value}
            onChange={(e) => searchBox.onChange(e.target.value)}
            InputProps={{ startAdornment: <InputAdornment position="start"><Search /></InputAdornment> }}
          />
          <FilterSelect label="Role" value={role} options={ROLES} onChange={(value) => { list.set('role', value); list.set('page', 0); }} />
          <FilterSelect label="Status" value={active} options={STATUSES} onChange={(value) => { list.set('active', value); list.set('page', 0); }} />
        </Box>

        <TableContainer sx={{ borderRadius: 0 }}>
          <Table aria-label="Users">
            <TableHead>
              <TableRow>
                <TableCell>Name</TableCell>
                <TableCell sx={hideBelowSm}>Role</TableCell>
                <TableCell sx={hideBelowMd}>Department</TableCell>
                <TableCell>Status</TableCell>
                <TableCell sx={hideBelowMd}>Sends from own mailbox</TableCell>
                <TableCell sx={hideBelowMd}>Last sign-in</TableCell>
                <TableCell align="right"><Box component="span" sx={visuallyHidden}>Actions</Box></TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {loading && users.length === 0 ? [0, 1, 2, 3].map((i) => (
                <TableRow key={i}><TableCell colSpan={7}><Skeleton width={`${70 - i * 8}%`} /></TableCell></TableRow>
              )) : users.length === 0 ? (
                <TableRow><TableCell colSpan={7}>
                  <EmptyState icon={<PeopleOutlined />} title={filtersActive ? 'Nobody matches these filters' : 'No users yet'} description={filtersActive ? 'Try another name, role or status.' : 'Add the first person with New User.'} />
                </TableCell></TableRow>
              ) : users.map((user) => (
                <TableRow key={user.id} hover sx={{ cursor: 'pointer' }} onClick={() => openForm(user)}>
                  <TableCell>
                    <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5, minWidth: 0 }}>
                      <Avatar aria-hidden sx={{ width: 32, height: 32, fontSize: '0.75rem', display: { xs: 'none', sm: 'flex' } }}>{initialsOf(nameOf(user))}</Avatar>
                      <Box sx={{ minWidth: 0 }}>
                        <Typography sx={{ fontWeight: 600, fontSize: '0.875rem' }}>{nameOf(user)}{isMe(user) && ' (you)'}</Typography>
                        <Typography variant="body2" color="text.secondary" sx={{ overflowWrap: 'anywhere' }}>{user.email || user.username}</Typography>
                      </Box>
                    </Box>
                  </TableCell>
                  <TableCell sx={hideBelowSm}>{USER_ROLE_LABELS[user.role as UserRole] || user.role}</TableCell>
                  <TableCell sx={hideBelowMd}>{user.department || '—'}</TableCell>
                  <TableCell><Chip size="small" label={user.is_active ? 'Active' : 'Not active'} color={statusTone(user.is_active ? 'Active' : 'Inactive')} /></TableCell>
                  <TableCell sx={hideBelowMd}>{user.smtp_configured ? 'Yes' : 'No'}</TableCell>
                  <TableCell sx={hideBelowMd}>{user.last_login ? formatDate(user.last_login) : 'Never'}</TableCell>
                  <TableCell align="right" onClick={(e) => e.stopPropagation()}>
                    <IconButton size="small" aria-label={`More actions for ${nameOf(user)}`} onClick={(e) => setMenu({ anchor: e.currentTarget, user })}><MoreVert fontSize="small" /></IconButton>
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

      {/* Nobody can shut themselves out from here. */}
      <Menu anchorEl={menu?.anchor} open={Boolean(menu)} onClose={() => setMenu(null)}>
        <MenuItem onClick={fromMenu(openForm)}>Edit</MenuItem>
        {menu && !isMe(menu.user) && (menu.user.is_active
          ? <MenuItem onClick={fromMenu(setToDeactivate)}>Deactivate</MenuItem>
          : <MenuItem onClick={fromMenu(activate)}>Activate</MenuItem>)}
        {menu && !isMe(menu.user) && <MenuItem onClick={fromMenu(setToDelete)} sx={{ color: 'error.main' }}>Delete</MenuItem>}
      </Menu>

      <UserForm
        open={formOpen} user={editing} onClose={() => setFormOpen(false)}
        onSuccess={(text) => { setFormOpen(false); setMessage(text); loadUsers(); }}
      />

      <ConfirmDialog
        open={Boolean(toDeactivate)} title={`Deactivate ${nameOf(toDeactivate)}?`} confirmLabel="Deactivate" onClose={() => setToDeactivate(null)}
        onConfirm={async () => {
          if (!toDeactivate) return;
          await ApiService.deactivateUser(toDeactivate.id);
          setMessage(`${nameOf(toDeactivate)} can no longer sign in`);
          loadUsers();
        }}
      >
        They can no longer sign in. Their tasks and records stay as they are.
      </ConfirmDialog>
      <ConfirmDialog
        open={Boolean(toDelete)} title={`Delete ${nameOf(toDelete)}?`} confirmLabel="Delete" destructive onClose={() => setToDelete(null)}
        onConfirm={async () => {
          if (!toDelete) return;
          await ApiService.deleteUser(toDelete.id);
          setMessage('User deleted');
          loadUsers();
        }}
      >
        Their tasks will have no owner, and this cannot be undone. When someone leaves, use Deactivate: it keeps their name on their work.
      </ConfirmDialog>
      <Snackbar open={Boolean(message)} autoHideDuration={4000} onClose={() => setMessage('')} message={message} />
    </Box>
  );
};

export default Users;
