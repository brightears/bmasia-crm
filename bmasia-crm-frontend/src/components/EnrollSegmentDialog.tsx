import React, { useEffect, useState } from 'react';
import { Alert, Button, Dialog, DialogActions, DialogContent, DialogTitle, MenuItem, Stack, TextField, Typography } from '@mui/material';
import { CustomerSegment, EmailSequence, EnrollInSequenceResponse } from '../types';
import ApiService from '../services/api';
import { loadAll } from '../utils/loadAll';
import { apiErrorMessage, logApiError } from '../utils/logApiError';

interface EnrollSegmentDialogProps {
  open: boolean;
  onClose: () => void;
  segment: CustomerSegment;
}

const people = (n: number) => `${n.toLocaleString('en-US')} contact${n === 1 ? '' : 's'}`;

const EnrollSegmentDialog: React.FC<EnrollSegmentDialogProps> = ({ open, onClose, segment }) => {
  const [sequences, setSequences] = useState<EmailSequence[] | null>(null);
  const [sequenceId, setSequenceId] = useState('');
  const [notes, setNotes] = useState('');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const [result, setResult] = useState<EnrollInSequenceResponse | null>(null);

  useEffect(() => {
    if (!open) return;
    loadAll<EmailSequence>((params) => ApiService.getEmailSequences({ ...params, status: 'active' })).then(setSequences).catch((err) => {
      logApiError('Failed to load automations:', err);
      setError('The automations could not be loaded.');
      setSequences([]);
    });
  }, [open]);

  const save = async () => {
    setSaving(true);
    setError('');
    try {
      setResult(await ApiService.enrollSegmentInSequence(segment.id, { sequence_id: sequenceId, notes }));
    } catch (err) {
      logApiError('Failed to add segment to automation:', err);
      setError(apiErrorMessage(err, 'The contacts could not be added. Please try again.'));
    } finally {
      setSaving(false);
    }
  };

  // The server counts failures as skipped, so they are taken out again here.
  const failed = result?.errors?.length || 0;
  const skipped = Math.max(0, (result?.skipped_count || 0) - failed);
  const chosen = sequences?.find((s) => s.id === sequenceId);

  return (
    <Dialog open={open} onClose={(_, reason) => { if (!saving && reason !== 'backdropClick') onClose(); }} maxWidth="sm" fullWidth aria-labelledby="segment-automation-title">
      <DialogTitle id="segment-automation-title" sx={{ overflowWrap: 'anywhere' }}>Add {segment.name} to an automation</DialogTitle>
      <DialogContent>
        {result ? (
          <Stack spacing={1.5}>
            {result.enrolled_count > 0 && <Alert severity="success">{people(result.enrolled_count)} added to {result.sequence_name}.</Alert>}
            {failed > 0 && <Alert severity="error">{people(failed)} could not be added. The first: {result.errors[0]}</Alert>}
            {skipped > 0 && <Alert severity="info">{people(skipped)} left out, mostly because they are in it already.</Alert>}
            {result.total_members === 0 && <Alert severity="info">This segment has no members.</Alert>}
          </Stack>
        ) : (
          <Stack spacing={2.5} sx={{ pt: 1 }}>
            {error && <Alert severity="error">{error}</Alert>}
            <Typography variant="body2" color="text.secondary">
              This adds {people(segment.member_count)}. An active automation can start emailing them soon after.
            </Typography>
            <TextField
              select label="Automation" required fullWidth value={sequenceId} onChange={(e) => setSequenceId(e.target.value)} disabled={!sequences}
              helperText={sequences?.length === 0 ? 'There is no active automation. Make one active first.' : chosen ? `${chosen.total_steps} email${chosen.total_steps === 1 ? '' : 's'}` : ' '}
            >
              {(sequences || []).map((s) => <MenuItem key={s.id} value={s.id} sx={{ whiteSpace: 'normal' }}>{s.name}</MenuItem>)}
            </TextField>
            <TextField label="Notes" fullWidth multiline minRows={2} value={notes} onChange={(e) => setNotes(e.target.value)} />
          </Stack>
        )}
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose} disabled={saving}>{result ? 'Close' : 'Cancel'}</Button>
        {!result && <Button variant="contained" onClick={save} disabled={saving || !sequenceId || segment.member_count === 0}>{saving ? 'Adding…' : `Add ${people(segment.member_count)}`}</Button>}
      </DialogActions>
    </Dialog>
  );
};

export default EnrollSegmentDialog;
