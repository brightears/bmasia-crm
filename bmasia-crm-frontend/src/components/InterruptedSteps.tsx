import React, { useCallback, useEffect, useState } from 'react';
import { Alert, Box, Button, Typography } from '@mui/material';
import ApiService from '../services/api';
import { InterruptedSequenceStep } from '../types';
import { logApiError } from '../utils/logApiError';

// What the email log says about whether the email left
const logText = (step: InterruptedSequenceStep) => {
  const status = step.email_logs[0]?.status;
  if (!status) return 'The email log has no entry, so it probably did not leave.';
  if (status === 'failed') return 'The email log says it failed, so it did not leave.';
  if (status === 'pending') return 'The email log cannot tell. Look in the Sent folder of the sender.';
  return 'The email log says it was sent.';
};
const certainlyLeft = (step: InterruptedSequenceStep) =>
  step.email_logs.some(log => ['sent', 'opened', 'clicked', 'bounced'].includes(log.status));

/** Emails that were being sent when the process stopped. They are never sent again until an Admin settles them. */
const InterruptedSteps: React.FC = () => {
  const [steps, setSteps] = useState<InterruptedSequenceStep[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const load = useCallback(async () => {
    try {
      setSteps(await ApiService.getInterruptedSequenceSteps());
    } catch (err) {
      logApiError('Failed to load interrupted emails:', err);
      setError('Could not check for interrupted emails.');
    }
  }, []);
  useEffect(() => { load(); }, [load]);

  const release = async (step: InterruptedSequenceStep, emailLeft: boolean) => {
    setBusy(true);
    setError('');
    try {
      await ApiService.releaseSequenceStep(step.id, emailLeft);
    } catch (err: any) {
      logApiError('Failed to release the step:', err);
      setError(err.response?.data?.error || 'The step could not be released.');
    }
    await load();
    setBusy(false);
  };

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
              It was not sent, send it with the next run
            </Button>
          </Box>
        </Alert>
      ))}
    </>
  );
};

export default InterruptedSteps;
