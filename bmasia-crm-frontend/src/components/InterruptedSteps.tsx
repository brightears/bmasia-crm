import React, { useCallback, useEffect, useState } from 'react';
import { Alert, Box, Button, Typography } from '@mui/material';
import ApiService from '../services/api';
import { InterruptedSequenceStep, OverdueSequenceStep } from '../types';
import { logApiError } from '../utils/logApiError';
import { NoAnswerError } from '../utils/documentEmail';
import { forgetUnanswered, rememberUnanswered, unansweredSince } from '../utils/unansweredSends';

// What the email log says about whether the email left
const logText = (step: InterruptedSequenceStep) => {
  if (step.note) return step.note;
  const status = step.email_logs[0]?.status;
  if (!status) return 'The email log has no entry, so it probably did not leave.';
  if (status === 'failed') return 'The email log says it failed, so it did not leave.';
  if (status === 'pending') return 'The email log cannot tell. Look in the Sent folder of the sender.';
  return 'The email log says it was sent.';
};
const certainlyLeft = (step: InterruptedSequenceStep) =>
  step.email_logs.some(log => ['sent', 'opened', 'clicked', 'bounced'].includes(log.status));

/**
 * Emails the job does not send on its own. Interrupted: they were being sent when the process or the
 * connection stopped, and an Admin settles each one. Overdue: they were planned more than a week ago.
 */
const InterruptedSteps: React.FC = () => {
  const [steps, setSteps] = useState<InterruptedSequenceStep[]>([]);
  const [overdue, setOverdue] = useState<OverdueSequenceStep[]>([]);
  const [asking, setAsking] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const load = useCallback(async () => {
    try {
      setSteps(await ApiService.getInterruptedSequenceSteps());
      setOverdue(await ApiService.getOverdueSequenceSteps());
    } catch (err) {
      logApiError('Failed to load the emails waiting for a decision:', err);
      setError('Could not check for interrupted and overdue emails.');
    }
  }, []);
  useEffect(() => { load(); }, [load]);

  const act = async (action: () => Promise<any>, failed: string) => {
    setBusy(true);
    setAsking('');
    setError('');
    try {
      await action();
    } catch (err: any) {
      logApiError(failed, err);
      setError(err instanceof NoAnswerError ? err.message : err.response?.data?.error || failed);
    }
    await load();
    setBusy(false);
  };
  const sendNow = async (enrollment: string) => {
    try {
      await ApiService.sendSequenceStepNow(enrollment);
      forgetUnanswered('step', enrollment);
    } catch (err) {
      if (err instanceof NoAnswerError) rememberUnanswered('step', enrollment);
      throw err;
    }
  };
  const release = (step: InterruptedSequenceStep, emailLeft: boolean) =>
    act(() => ApiService.releaseSequenceStep(step.id, emailLeft), 'The step could not be released.');

  return (
    <>
      {error && <Alert severity="error" sx={{ mb: 2 }}>{error}</Alert>}
      {steps.map(step => (
        <Alert key={step.id} severity="warning" sx={{ mb: 2 }}>
          <Typography variant="body2">
            {step.step_name} of {step.sequence_name} for {step.contact_name} was interrupted while sending
            ({new Date(step.interrupted_at).toLocaleString()}). {logText(step)}
          </Typography>
          <Box sx={{ mt: 1, display: 'flex', gap: 1 }}>
            <Button size="small" disabled={busy} onClick={() => release(step, true)}>
              It was sent, go on
            </Button>
            <Button size="small" disabled={busy || certainlyLeft(step)} onClick={() => release(step, false)}>
              It was not sent, plan it again
            </Button>
          </Box>
        </Alert>
      ))}
      {overdue.length > 0 && (
        <Alert severity="warning" sx={{ mb: 2 }}>
          <Typography variant="body2">
            Planned more than a week ago, so not sent on their own ({overdue.length}). Send each one, or pause the contact.
          </Typography>
          <Box sx={{ maxHeight: 320, overflow: 'auto' }}>
            {overdue.map(step => (
              <Box key={step.id} sx={{ mt: 1, display: 'flex', alignItems: 'center', flexWrap: 'wrap', gap: 1 }}>
                <Typography variant="body2">
                  {step.step_name} of {step.sequence_name} for {step.contact_name}, planned for{' '}
                  {new Date(step.scheduled_for).toLocaleDateString()}
                </Typography>
                {asking === step.id ? (
                  <>
                    <Button size="small" color="warning" variant="contained" disabled={busy}
                      onClick={() => act(() => sendNow(step.enrollment), 'The email could not be sent.')}>
                      {unansweredSince('step', step.enrollment) ? 'I have checked the email history, send anyway' : `Yes, email ${step.contact_name} now`}
                    </Button>
                    <Button size="small" onClick={() => setAsking('')}>Cancel</Button>
                  </>
                ) : (
                  <>
                    <Button size="small" disabled={busy} onClick={() => setAsking(step.id)}>Send now</Button>
                    <Button size="small" disabled={busy}
                      onClick={() => act(() => ApiService.pauseSequenceEnrollment(step.enrollment), 'The contact could not be paused.')}>
                      Pause
                    </Button>
                  </>
                )}
              </Box>
            ))}
          </Box>
        </Alert>
      )}
    </>
  );
};

export default InterruptedSteps;
