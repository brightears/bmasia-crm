import { dueLabel, filterTasks, sortTasks } from './taskList';

const now = new Date(2026, 11, 24, 15, 0); // a Thursday
const at = (day: number, month = 11, hour = 9) => new Date(2026, month, day, hour).toISOString();
const task = (own: any): any => ({
  id: 'x', title: 'Call', description: '', company_name: 'Test Resort', priority: 'Medium', status: 'To Do', is_overdue: false, ...own,
});
const none = { q: '', assignee: '', priority: '', due: '', status: 'all' };
const ids = (tasks: any[]) => tasks.map((t) => t.id);

test('a task due earlier today is due today, not overdue, and a finished task is never overdue', () => {
  expect(dueLabel(task({ due_date: at(24) }), now)).toEqual({ text: 'Today', tone: 'warning' });
  expect(dueLabel(task({ due_date: at(25) }), now)).toEqual({ text: 'Tomorrow', tone: 'default' });
  expect(dueLabel(task({ due_date: at(1), is_overdue: true }), now)).toEqual({ text: '1 Dec 2026', tone: 'error' });
  expect(dueLabel(task({ due_date: at(1), status: 'Done' }), now)).toEqual({ text: '1 Dec 2026', tone: 'default' });
  expect(dueLabel(task({}), now)).toBeNull();
});

test('"This week" is Monday to Sunday and leaves out tasks without a due date', () => {
  const tasks = [task({ id: 'sun', due_date: at(20) }), task({ id: 'mon', due_date: at(21, 11, 0) }),
    task({ id: 'next-sun', due_date: at(27, 11, 23) }), task({ id: 'next-mon', due_date: at(28, 11, 0) }), task({ id: 'no-date' })];
  expect(ids(filterTasks(tasks, { ...none, due: 'week' }, now))).toEqual(['mon', 'next-sun']);
  expect(ids(filterTasks(tasks, { ...none, due: 'none' }, now))).toEqual(['no-date']);
});

test('open tasks, unassigned tasks and searches in empty fields', () => {
  const tasks = [task({ id: 'a', status: 'On Hold' }), task({ id: 'b', status: 'Done', assigned_to: 'u' }), task({ id: 'c', status: 'Cancelled', company_name: undefined })];
  expect(ids(filterTasks(tasks, { ...none, status: 'open' }, now))).toEqual(['a']);
  expect(ids(filterTasks(tasks, { ...none, assignee: 'none' }, now))).toEqual(['a', 'c']);
  expect(ids(filterTasks(tasks, { ...none, q: 'RESORT' }, now))).toEqual(['a', 'b']);
});

test('the earliest open task comes first, finished tasks last', () => {
  const tasks = [task({ id: 'done', status: 'Done', due_date: at(1) }), task({ id: 'no-date' }), task({ id: 'late', due_date: at(30) }),
    task({ id: 'soon', due_date: at(2) }), task({ id: 'soon-urgent', due_date: at(2), priority: 'Urgent' })];
  expect(ids(sortTasks(tasks))).toEqual(['soon-urgent', 'soon', 'late', 'no-date', 'done']);
});
