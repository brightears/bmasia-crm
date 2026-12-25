// The requests of the Email Automations pages, against the addresses and methods the server has.
import ApiService from './api';
import { authApi } from './authService';

jest.mock('./authService', () => ({ __esModule: true, authApi: { get: jest.fn(), post: jest.fn(), put: jest.fn(), patch: jest.fn() }, default: {} }));
const api = authApi as any;

test('pausing, resuming and archiving change one field: a PUT without the others is refused', async () => {
  api.patch.mockResolvedValue({ data: { resume_note: 'Step 2 waits.' } });
  await ApiService.pauseSequenceEnrollment('e-1');
  expect(await ApiService.resumeSequenceEnrollment('e-1')).toEqual({ resume_note: 'Step 2 waits.' });
  await ApiService.updateEmailSequence('s-1', { status: 'archived' });
  expect(api.patch.mock.calls).toEqual([
    ['/sequence-enrollments/e-1/', { status: 'paused' }], ['/sequence-enrollments/e-1/', { status: 'active' }],
    ['/email-sequences/s-1/', { status: 'archived' }]]);
  expect(api.put).not.toHaveBeenCalled();
});

test('the timeline and the overdue emails are read from the route the server has', async () => {
  api.get.mockResolvedValue({ data: [] });
  await ApiService.getSequenceStepExecutions({ enrollment: 'e-1' });
  await ApiService.getOverdueSequenceSteps();
  expect(api.get.mock.calls.map((call: any[]) => call[0])).toEqual(['/sequence-executions/', '/sequence-executions/overdue/']);
  api.post.mockResolvedValue({ data: {} });
  await ApiService.sendSequenceStepNow('e-1');
  expect(api.post).toHaveBeenCalledWith('/sequence-enrollments/e-1/trigger_send/', {}, { timeout: 60000 });
});
