import React, { useEffect, useState } from 'react';
import { Alert, Button, Dialog, DialogActions, DialogContent, DialogTitle, MenuItem, Stack, TextField } from '@mui/material';
import { EmailSequence } from '../types';
import ApiService from '../services/api';
import { AUTOMATION_STATUSES } from '../utils/emailAutomations';
import { apiErrorMessage, logApiError } from '../utils/logApiError';

interface SequenceFormProps {
  open: boolean;
  onClose: () => void;
  onSuccess: (saved?: EmailSequence) => void;
  sequence?: EmailSequence | null;
}

const SequenceForm: React.FC<SequenceFormProps> = ({ open, onClose, onSuccess, sequence }) => {
  const [form, setForm] = useState({ name: '', description: '', status: 'paused' as EmailSequence['status'] });
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const [nameError, setNameError] = useState('');

  useEffect(() => {
    if (!open) return;
    setForm({ name: sequence?.name || '', description: sequence?.description || '', status: sequence?.status || 'paused' });
    setError('');
    setNameError('');
    // Only when it opens: a reload behind the dialog must not undo what is typed.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  const save = async () => {
    const name = form.name.trim();
    if (!name) { setNameError('Enter a name.'); return; }
    setSaving(true);
    setError('');
    try {
      const data = { ...form, name };
      onSuccess(sequence ? await ApiService.updateEmailSequence(sequence.id, data) : await ApiService.createEmailSequence(data));
    } catch (err) {
      logApiError('Automation save error:', err);
      setError(apiErrorMessage(err, 'The automation could not be saved. Please try again.'));
    } finally {
      setSaving(false);
    }
  };

  return (
    <Dialog open={open} onClose={(_, reason) => { if (!saving && reason !== 'backdropClick') onClose(); }} maxWidth="sm" fullWidth aria-labelledby="automation-form-title">
      <DialogTitle id="automation-form-title">{sequence ? 'Edit automation' : 'New automation'}</DialogTitle>
      <DialogContent>
        <Stack spacing={2.5} sx={{ pt: 1 }}>
          {error && <Alert severity="error">{error}</Alert>}
          <TextField
            label="Name" required autoFocus fullWidth value={form.name} error={Boolean(nameError)} helperText={nameError} inputProps={{ maxLength: 200 }}
            onChange={(e) => { setForm({ ...form, name: e.target.value }); setNameError(''); }}
          />
          <TextField label="Description" fullWidth multiline minRows={3} value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} />
          <TextField
            select label="Status" fullWidth value={form.status} onChange={(e) => setForm({ ...form, status: e.target.value as EmailSequence['status'] })}
            helperText={sequence ? 'Only an active automation sends emails.' : 'Leave it paused until its emails are added and checked.'}
          >
            {AUTOMATION_STATUSES.map((s) => <MenuItem key={s.value} value={s.value}>{s.label}</MenuItem>)}
          </TextField>
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose} disabled={saving}>Cancel</Button>
        <Button variant="contained" onClick={save} disabled={saving}>{saving ? 'Saving…' : sequence ? 'Save' : 'Create'}</Button>
      </DialogActions>
    </Dialog>
  );
};

export default SequenceForm;
