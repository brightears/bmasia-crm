import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { Alert, Box, Button, InputAdornment, Paper, Skeleton, Snackbar, TextField, ToggleButton, ToggleButtonGroup, useMediaQuery, useTheme } from '@mui/material';
import { Add, Search, TableRowsOutlined, ViewKanbanOutlined } from '@mui/icons-material';
import { useNavigate, useParams, useSearchParams } from 'react-router-dom';
import { Company, Task, User } from '../types';
import ApiService from '../services/api';
import TaskDetail from '../components/TaskDetail';
import TaskForm from '../components/TaskForm';
import TaskKanbanBoard from '../components/TaskKanbanBoard';
import TaskListView from '../components/TaskListView';
import { ConfirmDialog, FilterSelect, PageHeader } from '../components/ui';
import { idFromList, optionValues, useListState } from '../hooks/useListState';
import { useListSearchBox } from '../hooks/useListSearchBox';
import { loadAll, MAX_PAGE_SIZE } from '../utils/loadAll';
import { apiErrorMessage, logApiError } from '../utils/logApiError';
import { filterTasks, isOpenTask, sortTasks, TASK_PRIORITIES, TASK_STATUSES } from '../utils/taskList';

const DUE_OPTIONS = [
  { value: '', label: 'Any time' },
  { value: 'overdue', label: 'Overdue' },
  { value: 'today', label: 'Today' },
  { value: 'week', label: 'This week' },
  { value: 'month', label: 'This month' },
  { value: 'none', label: 'No due date' },
];
const STATUS_OPTIONS = [{ value: 'open', label: 'Open' }, ...TASK_STATUSES.map((s) => ({ value: s as string, label: s as string })), { value: 'all', label: 'All' }];
const PRIORITY_OPTIONS = [{ value: '', label: 'All' }, ...TASK_PRIORITIES.map((p) => ({ value: p as string, label: p as string }))];

const Tasks: React.FC = () => {
  const theme = useTheme();
  const isPhone = useMediaQuery(theme.breakpoints.down('sm'));
  const [searchParams, setSearchParams] = useSearchParams();
  // /tasks/:id opens that task over the list (links from Today and Needs fixing).
  const { id: taskIdFromUrl } = useParams<{ id?: string }>();
  const navigate = useNavigate();

  const [tasks, setTasks] = useState<Task[]>([]);
  const [users, setUsers] = useState<User[]>([]);
  const [companies, setCompanies] = useState<Company[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');

  const list = useListState(
    { q: '', assignee: '', priority: '', due: '', status: 'open', view: '', page: 0, size: 25 },
    {
      assignee: idFromList(users, 'none'), priority: optionValues(PRIORITY_OPTIONS), due: optionValues(DUE_OPTIONS),
      status: optionValues(STATUS_OPTIONS), view: ['', 'list', 'board'],
    },
    users.length
  );
  const { q, assignee, priority, due, status, page, size } = list.values;
  const view = list.values.view || (isPhone ? 'list' : 'board');
  const searchBox = useListSearchBox(q, (text) => { list.set('q', text); list.set('page', 0); });
  const setFilter = (key: 'assignee' | 'priority' | 'due' | 'status') => (value: string) => {
    list.set(key, value);
    list.set('page', 0);
  };

  const [formOpen, setFormOpen] = useState(false);
  const [formTask, setFormTask] = useState<Task | null>(null);
  const [formMode, setFormMode] = useState<'create' | 'edit'>('create');
  const [detailTask, setDetailTask] = useState<Task | null>(null);
  const [taskToDelete, setTaskToDelete] = useState<Task | null>(null);

  const loadTasks = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      setTasks(await loadAll((params) => ApiService.getTasks(params)));
    } catch (err) {
      logApiError('Error fetching tasks:', err);
      setError('The tasks could not be loaded. Please try again.');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadTasks();
    Promise.all([ApiService.getUsers({ page_size: MAX_PAGE_SIZE }), ApiService.getCompaniesSimple()])
      .then(([people, options]) => {
        setUsers(people.results);
        setCompanies(options as Company[]);
      })
      .catch((err) => logApiError('Error fetching users and companies:', err));
  }, [loadTasks]);

  // ?new=true opens the form, from a company page with its company filled in.
  useEffect(() => {
    if (searchParams.get('new') !== 'true') return;
    const company = searchParams.get('company');
    const type = { call: 'Call', event: 'Meeting', meeting: 'Meeting', email: 'Email' }[searchParams.get('type') || ''] || 'Other';
    setFormTask({ title: '', description: '', priority: 'Medium', status: 'To Do', task_type: type, company: company || '' } as Task);
    setFormMode('create');
    setFormOpen(true);
    ['new', 'type', 'company'].forEach((key) => searchParams.delete(key));
    setSearchParams(searchParams, { replace: true });
  }, [searchParams, setSearchParams]);

  useEffect(() => {
    if (!taskIdFromUrl) return;
    let cancelled = false;
    ApiService.getTask(taskIdFromUrl)
      .then((task) => { if (!cancelled) setDetailTask(task); })
      .catch(() => { if (!cancelled) setError('That task could not be opened. It may have been deleted.'); });
    return () => { cancelled = true; };
  }, [taskIdFromUrl]);

  // Leaving the task (close, edit or delete) drops it from the address, so a reload or Back does not reopen it.
  const closeDetail = () => {
    setDetailTask(null);
    if (taskIdFromUrl) navigate('/tasks', { replace: true });
  };

  const openForm = (task: Task | null) => {
    setFormTask(task);
    setFormMode(task ? 'edit' : 'create');
    setFormOpen(true);
  };

  /** Puts a changed task into the list and into the open pop-up. */
  const showChanged = (task: Task) => {
    setTasks((all) => (all.some((t) => t.id === task.id) ? all.map((t) => (t.id === task.id ? task : t)) : [task, ...all]));
    setDetailTask((open) => (open?.id === task.id ? task : open));
  };

  // A failed save throws, so the form stays open with what was typed.
  const saveTask = async (data: Partial<Task>) => {
    const editing = formMode === 'edit' && formTask;
    showChanged(editing ? await ApiService.updateTask(formTask.id, data) : await ApiService.createTask(data));
    setMessage(editing ? 'Task saved' : 'Task created');
  };

  const changeStatus = async (taskId: string, next: Task['status']) => {
    try {
      showChanged(await ApiService.updateTask(taskId, { status: next }));
      setMessage(`Moved to ${next}`);
    } catch (err) {
      logApiError('Error updating task status:', err);
      setError(apiErrorMessage(err, 'The status could not be changed.'));
    }
  };

  const deleteTask = async (task: Task) => {
    await ApiService.deleteTask(task.id);
    setTasks((all) => all.filter((t) => t.id !== task.id));
    setMessage('Task deleted');
  };

  /** One request per task; reports how many failed and shows the true state afterwards. */
  const forEachTask = async (ids: string[], action: (id: string) => Promise<unknown>, done: string) => {
    const results = await Promise.allSettled(ids.map(action));
    const failed = results.filter((r) => r.status === 'rejected').length;
    if (failed) setError(`${failed} of ${ids.length} tasks could not be changed.`);
    else setMessage(`${ids.length} ${ids.length === 1 ? 'task' : 'tasks'} ${done}`);
    await loadTasks();
  };

  // The board has a column per status, so the status filter belongs to the list only.
  const shown = useMemo(
    () => sortTasks(filterTasks(tasks, { q, assignee, priority, due, status: view === 'board' ? 'all' : status })),
    [tasks, q, assignee, priority, due, status, view]
  );
  const filtersActive = Boolean(q || assignee || priority || due || (view === 'list' && status !== 'open'));
  const open = tasks.filter(isOpenTask);
  const overdue = open.filter((task) => task.is_overdue).length;

  return (
    <Box>
      <PageHeader
        title="Tasks"
        subtitle={loading && tasks.length === 0
          ? 'What needs doing for clients, by whom and by when.'
          : `${open.length} open${overdue ? `, ${overdue} overdue` : ''}. What needs doing for clients, by whom and by when.`}
        actions={
          <>
            <ToggleButtonGroup size="small" exclusive value={view} onChange={(_, next) => next && list.set('view', next)} aria-label="View">
              <ToggleButton value="board"><ViewKanbanOutlined fontSize="small" sx={{ mr: 0.75 }} />Board</ToggleButton>
              <ToggleButton value="list"><TableRowsOutlined fontSize="small" sx={{ mr: 0.75 }} />List</ToggleButton>
            </ToggleButtonGroup>
            <Button variant="contained" startIcon={<Add />} onClick={() => openForm(null)}>New Task</Button>
          </>
        }
      />

      {error && (
        <Alert
          severity="error" sx={{ mb: 2 }} onClose={() => setError('')}
          action={tasks.length === 0 ? <Button color="inherit" size="small" onClick={loadTasks}>Try again</Button> : undefined}
        >
          {error}
        </Alert>
      )}

      <Paper sx={{ overflow: 'hidden' }}>
        <Box sx={{ p: 2, display: 'flex', gap: 1.5, alignItems: 'center', flexWrap: 'wrap', borderBottom: 1, borderColor: 'divider' }}>
          <TextField
            sx={{ flex: '1 1 240px', maxWidth: { md: 380 } }}
            inputProps={{ 'aria-label': 'Search tasks' }}
            placeholder="Search by task, company or person"
            value={searchBox.value}
            onChange={(e) => searchBox.onChange(e.target.value)}
            InputProps={{ startAdornment: <InputAdornment position="start"><Search /></InputAdornment> }}
          />
          <FilterSelect label="Assignee" value={assignee} onChange={setFilter('assignee')} options={[
            { value: '', label: 'Everyone' }, { value: 'none', label: 'Unassigned' },
            ...users.map((u) => ({ value: u.id, label: u.full_name || `${u.first_name} ${u.last_name}`.trim() || u.username })),
          ]} />
          {view === 'list' && <FilterSelect label="Status" value={status} onChange={setFilter('status')} options={STATUS_OPTIONS} />}
          <FilterSelect label="Priority" value={priority} onChange={setFilter('priority')} options={PRIORITY_OPTIONS} />
          <FilterSelect label="Due" value={due} onChange={setFilter('due')} options={DUE_OPTIONS} />
          {filtersActive && (
            <Button
              size="small" color="inherit"
              onClick={() => {
                searchBox.onChange('');
                (['q', 'assignee', 'priority', 'due'] as const).forEach((key) => list.set(key, ''));
                list.set('status', 'open');
                list.set('page', 0);
              }}
            >
              Clear filters
            </Button>
          )}
        </Box>

        {view === 'list' ? (
          <TaskListView
            tasks={shown} loading={loading && tasks.length === 0} filtersActive={filtersActive}
            page={page} rowsPerPage={size}
            onPageChange={(next) => list.set('page', next)}
            onRowsPerPageChange={(next) => { list.set('size', next); list.set('page', 0); }}
            onTaskClick={setDetailTask} onTaskEdit={openForm} onTaskDelete={setTaskToDelete}
            onBulkStatus={(ids, next) => forEachTask(ids, (id) => ApiService.updateTask(id, { status: next }), `moved to ${next}`)}
            onBulkDelete={(ids) => forEachTask(ids, (id) => ApiService.deleteTask(id), 'deleted')}
          />
        ) : loading && tasks.length === 0 ? (
          <Box sx={{ display: 'grid', gridTemplateColumns: 'repeat(4, 1fr)', gap: 1.5, p: 2 }}>
            {[0, 1, 2, 3].map((i) => <Skeleton key={i} variant="rounded" height={320} />)}
          </Box>
        ) : (
          <TaskKanbanBoard
            tasks={shown} onTaskClick={setDetailTask} onTaskEdit={openForm} onTaskDelete={setTaskToDelete} onTaskStatusChange={changeStatus}
          />
        )}
      </Paper>

      <TaskForm
        open={formOpen} onClose={() => setFormOpen(false)} onSave={saveTask}
        task={formTask} mode={formMode} users={users} companies={companies}
      />

      {detailTask && (
        <TaskDetail
          open task={detailTask} onClose={closeDetail}
          onEdit={() => { closeDetail(); openForm(detailTask); }}
          onDelete={() => { closeDetail(); setTaskToDelete(detailTask); }}
          onStatusChange={changeStatus} onTaskUpdate={showChanged}
        />
      )}

      <ConfirmDialog
        open={Boolean(taskToDelete)} title="Delete this task?" confirmLabel="Delete" destructive
        onClose={() => setTaskToDelete(null)} onConfirm={async () => { if (taskToDelete) await deleteTask(taskToDelete); }}
      >
        “{taskToDelete?.title}” for {taskToDelete?.company_name || 'this company'} will be removed. This cannot be undone.
      </ConfirmDialog>

      <Snackbar open={Boolean(message)} autoHideDuration={4000} onClose={() => setMessage('')} message={message} />
    </Box>
  );
};

export default Tasks;
