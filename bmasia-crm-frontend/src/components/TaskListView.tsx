import React, { useEffect, useState } from 'react';
import {
  Box, Button, Checkbox, Chip, IconButton, Link, Menu, MenuItem,
  Skeleton, Table, TableBody, TableCell, TableContainer, TableHead, TablePagination, TableRow, Tooltip, Typography,
} from '@mui/material';
import { DeleteOutline, EditOutlined, TaskAltOutlined } from '@mui/icons-material';
import { Link as RouterLink } from 'react-router-dom';
import { Task } from '../types';
import { statusTone, visuallyHidden } from '../theme';
import { dueLabel, TASK_STATUSES } from '../utils/taskList';
import { ROWS_PER_PAGE_OPTIONS } from '../hooks/useListState';
import { ConfirmDialog, EmptyState } from './ui';

interface TaskListViewProps {
  tasks: Task[];
  loading: boolean;
  filtersActive: boolean;
  page: number;
  rowsPerPage: number;
  onPageChange: (page: number) => void;
  onRowsPerPageChange: (size: number) => void;
  onTaskClick: (task: Task) => void;
  onTaskEdit: (task: Task) => void;
  onTaskDelete: (task: Task) => void;
  onBulkStatus: (taskIds: string[], status: Task['status']) => Promise<void>;
  onBulkDelete: (taskIds: string[]) => Promise<void>;
}

const hideBelowMd = { display: { xs: 'none', md: 'table-cell' } };
const hideBelowSm = { display: { xs: 'none', sm: 'table-cell' } };

const TaskListView: React.FC<TaskListViewProps> = ({
  tasks, loading, filtersActive, page, rowsPerPage, onPageChange, onRowsPerPageChange,
  onTaskClick, onTaskEdit, onTaskDelete, onBulkStatus, onBulkDelete,
}) => {
  const [selected, setSelected] = useState<string[]>([]);
  const [statusAnchor, setStatusAnchor] = useState<HTMLElement | null>(null);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [working, setWorking] = useState(false);

  // Only tasks that are still in the list can stay selected, so an action never touches a hidden one.
  useEffect(() => {
    setSelected((ids) => {
      const kept = ids.filter((id) => tasks.some((task) => task.id === id));
      return kept.length === ids.length ? ids : kept;
    });
  }, [tasks]);

  const lastPage = Math.max(0, Math.ceil(tasks.length / rowsPerPage) - 1);
  const shownPage = Math.min(page, lastPage);
  const rows = tasks.slice(shownPage * rowsPerPage, (shownPage + 1) * rowsPerPage);
  const allSelected = rows.length > 0 && rows.every((task) => selected.includes(task.id));
  const count = `${selected.length} ${selected.length === 1 ? 'task' : 'tasks'}`;

  const toggle = (ids: string[], on: boolean) =>
    setSelected((current) => (on ? [...current.filter((id) => !ids.includes(id)), ...ids] : current.filter((id) => !ids.includes(id))));

  const run = async (action: () => Promise<void>) => {
    setWorking(true);
    try {
      await action();
      setSelected([]);
    } finally {
      setWorking(false);
    }
  };

  return (
    <>
      {selected.length > 0 && (
        <Box sx={{ px: 2, py: 1, display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 1, bgcolor: 'action.selected', borderBottom: 1, borderColor: 'divider' }}>
          <Typography variant="body2" sx={{ fontWeight: 600, mr: 1 }}>{count} selected</Typography>
          <Button size="small" disabled={working} onClick={(e) => setStatusAnchor(e.currentTarget)}>Change status</Button>
          <Button size="small" color="error" disabled={working} onClick={() => setConfirmDelete(true)}>Delete</Button>
          <Button size="small" color="inherit" disabled={working} onClick={() => setSelected([])}>Clear</Button>
        </Box>
      )}
      <Menu anchorEl={statusAnchor} open={Boolean(statusAnchor)} onClose={() => setStatusAnchor(null)}>
        {TASK_STATUSES.map((status) => (
          <MenuItem key={status} onClick={() => { setStatusAnchor(null); run(() => onBulkStatus(selected, status)); }}>{status}</MenuItem>
        ))}
      </Menu>
      <ConfirmDialog
        open={confirmDelete} title={`Delete ${count}?`} confirmLabel="Delete" destructive
        onClose={() => setConfirmDelete(false)} onConfirm={() => run(() => onBulkDelete(selected))}
      >
        This cannot be undone. To keep a record, set the status to Cancelled instead.
      </ConfirmDialog>

      <TableContainer sx={{ borderRadius: 0 }}>
        <Table aria-label="Tasks">
          <TableHead>
            <TableRow>
              <TableCell padding="checkbox" sx={hideBelowSm}>
                <Checkbox
                  checked={allSelected}
                  indeterminate={!allSelected && rows.some((task) => selected.includes(task.id))}
                  onChange={(e) => toggle(rows.map((task) => task.id), e.target.checked)}
                  inputProps={{ 'aria-label': 'Select all tasks on this page' }}
                />
              </TableCell>
              <TableCell>Task</TableCell>
              <TableCell sx={hideBelowMd}>Company</TableCell>
              <TableCell sx={hideBelowMd}>Assignee</TableCell>
              <TableCell>Due</TableCell>
              <TableCell sx={hideBelowMd}>Priority</TableCell>
              <TableCell sx={hideBelowSm}>Status</TableCell>
              <TableCell align="right" sx={hideBelowSm}><Box component="span" sx={visuallyHidden}>Actions</Box></TableCell>
            </TableRow>
          </TableHead>
          <TableBody>
            {loading ? (
              Array.from({ length: 6 }).map((_, i) => (
                <TableRow key={i}><TableCell colSpan={8}><Skeleton width={`${80 - i * 6}%`} /></TableCell></TableRow>
              ))
            ) : rows.length === 0 ? (
              <TableRow>
                <TableCell colSpan={8}>
                  <EmptyState
                    icon={<TaskAltOutlined />}
                    title={filtersActive ? 'No tasks match these filters' : 'No open tasks'}
                    description={filtersActive ? 'Try a different search or clear the filters.' : 'Create a task for the next thing to do for a client.'}
                  />
                </TableCell>
              </TableRow>
            ) : rows.map((task) => {
              const due = dueLabel(task);
              return (
                <TableRow key={task.id} hover selected={selected.includes(task.id)} sx={{ cursor: 'pointer' }} onClick={() => onTaskClick(task)}>
                  <TableCell padding="checkbox" sx={hideBelowSm} onClick={(e) => e.stopPropagation()}>
                    <Checkbox
                      checked={selected.includes(task.id)}
                      onChange={(e) => toggle([task.id], e.target.checked)}
                      inputProps={{ 'aria-label': `Select ${task.title}` }}
                    />
                  </TableCell>
                  <TableCell>
                    <Typography sx={{ fontWeight: 600, fontSize: '0.875rem', overflowWrap: 'anywhere' }}>{task.title}</Typography>
                    <Typography variant="body2" color="text.secondary">
                      {task.task_type || 'Other'}
                      <Box component="span" sx={{ display: { md: 'none' } }}> · {task.company_name}</Box>
                    </Typography>
                  </TableCell>
                  <TableCell sx={{ ...hideBelowMd, maxWidth: 260 }}>
                    <Link
                      component={RouterLink} to={`/companies/${task.company}`} underline="hover" color="inherit"
                      onClick={(e: React.MouseEvent) => e.stopPropagation()}
                      sx={{ display: 'block', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}
                    >
                      {task.company_name}
                    </Link>
                  </TableCell>
                  <TableCell sx={hideBelowMd}>{task.assigned_to_name || <Typography variant="body2" color="text.secondary">Unassigned</Typography>}</TableCell>
                  <TableCell sx={{ whiteSpace: 'nowrap' }}>
                    {due ? (
                      <Box sx={{ color: due.tone === 'default' ? undefined : `${due.tone}.main`, fontWeight: due.tone === 'default' ? 400 : 600 }}>
                        {due.text}{due.tone === 'error' && <Typography variant="caption" display="block" color="inherit">Overdue</Typography>}
                      </Box>
                    ) : '—'}
                  </TableCell>
                  <TableCell sx={hideBelowMd}><Chip size="small" label={task.priority} color={statusTone(task.priority)} variant="outlined" /></TableCell>
                  <TableCell sx={hideBelowSm}><Chip size="small" label={task.status} color={statusTone(task.status)} /></TableCell>
                  <TableCell align="right" sx={{ ...hideBelowSm, whiteSpace: 'nowrap' }} onClick={(e) => e.stopPropagation()}>
                    <Tooltip title="Edit"><IconButton size="small" aria-label={`Edit ${task.title}`} onClick={() => onTaskEdit(task)}><EditOutlined fontSize="small" /></IconButton></Tooltip>
                    <Tooltip title="Delete"><IconButton size="small" aria-label={`Delete ${task.title}`} onClick={() => onTaskDelete(task)}><DeleteOutline fontSize="small" /></IconButton></Tooltip>
                  </TableCell>
                </TableRow>
              );
            })}
          </TableBody>
        </Table>
      </TableContainer>
      <TablePagination
        component="div" rowsPerPageOptions={[...ROWS_PER_PAGE_OPTIONS]} count={tasks.length} page={shownPage} rowsPerPage={rowsPerPage}
        onPageChange={(_, next) => onPageChange(next)} onRowsPerPageChange={(e) => onRowsPerPageChange(Number(e.target.value))}
      />
    </>
  );
};

export default TaskListView;
