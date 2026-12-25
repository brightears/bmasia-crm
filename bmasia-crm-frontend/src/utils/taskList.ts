import { Task } from '../types';
import { formatDate, StatusTone } from '../theme';

export const TASK_STATUSES: Task['status'][] = ['To Do', 'In Progress', 'On Hold', 'Done', 'Cancelled'];
export const TASK_PRIORITIES: Task['priority'][] = ['Urgent', 'High', 'Medium', 'Low'];
export const TASK_TYPES: NonNullable<Task['task_type']>[] = ['Call', 'Email', 'Follow-up', 'Meeting', 'Other'];

export const isOpenTask = (task: Pick<Task, 'status'>) => task.status !== 'Done' && task.status !== 'Cancelled';

const startOfDay = (date: Date) => new Date(date.getFullYear(), date.getMonth(), date.getDate());
const addDays = (date: Date, days: number) => new Date(date.getFullYear(), date.getMonth(), date.getDate() + days);

/** The due date as shown in lists: "Today", "Tomorrow" or "14 Nov 2026". The server decides what is overdue. */
export const dueLabel = (task: Pick<Task, 'status' | 'due_date' | 'is_overdue'>, now = new Date()): { text: string; tone: StatusTone } | null => {
  if (!task.due_date) return null;
  const due = startOfDay(new Date(task.due_date)).getTime();
  const today = startOfDay(now);
  if (!isOpenTask(task)) return { text: formatDate(task.due_date), tone: 'default' };
  if (task.is_overdue) return { text: formatDate(task.due_date), tone: 'error' };
  if (due === today.getTime()) return { text: 'Today', tone: 'warning' };
  if (due === addDays(today, 1).getTime()) return { text: 'Tomorrow', tone: 'default' };
  return { text: formatDate(task.due_date), tone: 'default' };
};

export type DueFilter = '' | 'overdue' | 'today' | 'week' | 'month' | 'none';

export interface TaskFilters {
  q: string;
  /** A user id, or "none" for tasks nobody has. */
  assignee: string;
  priority: string;
  due: string;
  /** "open" is every task that is not done or cancelled; "all" is every task. */
  status: string;
}

const inDueRange = (task: Task, due: string, now: Date): boolean => {
  if (!due) return true;
  if (due === 'none') return !task.due_date;
  if (due === 'overdue') return isOpenTask(task) && Boolean(task.is_overdue);
  if (!task.due_date) return false;
  const day = startOfDay(new Date(task.due_date));
  const today = startOfDay(now);
  if (due === 'today') return day.getTime() === today.getTime();
  if (due === 'month') return day.getMonth() === today.getMonth() && day.getFullYear() === today.getFullYear();
  // Monday to Sunday
  const monday = addDays(today, -((today.getDay() + 6) % 7));
  return day >= monday && day < addDays(monday, 7);
};

export const filterTasks = (tasks: Task[], filters: TaskFilters, now = new Date()): Task[] => {
  const words = filters.q.trim().toLowerCase();
  return tasks.filter((task) =>
    (!words || [task.title, task.description, task.company_name, task.assigned_to_name]
      .some((text) => (text || '').toLowerCase().includes(words)))
    && (!filters.assignee || (filters.assignee === 'none' ? !task.assigned_to : task.assigned_to === filters.assignee))
    && (!filters.priority || task.priority === filters.priority)
    && (filters.status === 'all' || (filters.status === 'open' ? isOpenTask(task) : task.status === filters.status))
    && inDueRange(task, filters.due, now));
};

/** Open tasks first, the earliest due date on top and those without one last; then finished tasks, newest first. */
export const sortTasks = (tasks: Task[]): Task[] => {
  const time = (value: string | null | undefined, missing: number) => (value ? new Date(value).getTime() : missing);
  return [...tasks].sort((a, b) => {
    if (isOpenTask(a) !== isOpenTask(b)) return isOpenTask(a) ? -1 : 1;
    if (!isOpenTask(a)) return time(b.completed_at || b.updated_at, 0) - time(a.completed_at || a.updated_at, 0);
    return time(a.due_date, Infinity) === time(b.due_date, Infinity)
      ? TASK_PRIORITIES.indexOf(a.priority) - TASK_PRIORITIES.indexOf(b.priority)
      : time(a.due_date, Infinity) - time(b.due_date, Infinity);
  });
};
