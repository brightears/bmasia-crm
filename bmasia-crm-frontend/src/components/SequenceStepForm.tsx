import React, { useEffect, useState } from 'react';
import {
  Alert, Button, Dialog, DialogActions, DialogContent, DialogTitle, FormControlLabel, MenuItem, Stack, Switch, TextField, Typography,
} from '@mui/material';
import { EmailTemplate, SequenceStep } from '../types';
import ApiService from '../services/api';
import { loadAll } from '../utils/loadAll';
import { apiErrorMessage, logApiError } from '../utils/logApiError';

interface SequenceStepFormProps {
  open: boolean;
  onClose: () => void;
  onSuccess: () => void;
  sequenceId: string;
  sequenceType?: string;
  step?: SequenceStep;
  existingSteps: SequenceStep[];
}

const wholeNumber = (text: string) => (/^\d+$/.test(text.trim()) ? Number(text) : NaN);

/** What the days count from: the server starts the automatic types by the days of their first email. */
const daysHint = (first: boolean, type?: string) => {
  if (!first) return 'After the email before it.';
  if (type === 'auto_renewal') return 'Days before the contract ends.';
  if (type === 'auto_payment') return 'Days after the invoice was due.';
  return 'After the contact is added.';
};

const SequenceStepForm: React.FC<SequenceStepFormProps> = ({ open, onClose, onSuccess, sequenceId, sequenceType, step, existingSteps }) => {
  const [form, setForm] = useState({ position: '1', name: '', template: '', delay: '0', active: true });
  const [templates, setTemplates] = useState<EmailTemplate[]>([]);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const [errors, setErrors] = useState<Partial<Record<'position' | 'name' | 'template' | 'delay', string>>>({});

  useEffect(() => {
    if (!open) return;
    setForm(step ? {
      position: String(step.step_number), name: step.name, template: step.email_template || '', delay: String(step.delay_days), active: step.is_active,
    } : {
      position: String(Math.max(0, ...existingSteps.map((s) => s.step_number)) + 1), name: '', template: '', delay: '0', active: true,
    });
    setError('');
    setErrors({});
    loadAll<EmailTemplate>((params) => ApiService.getEmailTemplates({ ...params, ordering: 'name' })).then(setTemplates).catch((err) => {
      logApiError('Failed to load email templates:', err);
      setError('The email templates could not be loaded. Close this window and try again.');
    });
    // Only when it opens: templates arriving later must not undo what is typed.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  const change = (key: keyof typeof form) => (value: string | boolean) => {
    setForm((prev) => ({ ...prev, [key]: value }));
    setErrors((prev) => ({ ...prev, [key]: undefined }));
  };

  // Templates in use, plus the one this email already has, even when that has been switched off.
  const choices = templates.filter((t) => t.is_active || t.id === step?.email_template);
  const chosen = templates.find((t) => t.id === form.template);

  const save = async () => {
    const position = wholeNumber(form.position);
    const delay = wholeNumber(form.delay);
    const found: typeof errors = {
      name: form.name.trim() ? undefined : 'Enter a name.',
      template: form.template ? undefined : 'Choose a template.',
      position: !(position >= 1) ? 'Enter 1 or more.'
        : existingSteps.some((s) => s.id !== step?.id && s.step_number === position) ? 'Another email already has this position.' : undefined,
      delay: delay >= 0 ? undefined : 'Enter a number of days, 0 or more.',
    };
    setErrors(found);
    if (Object.values(found).some(Boolean)) return;
    setSaving(true);
    setError('');
    try {
      const data = { sequence: sequenceId, step_number: position, name: form.name.trim(), email_template: form.template, delay_days: delay, is_active: form.active };
      if (step) await ApiService.updateSequenceStep(step.id, data);
      else await ApiService.createSequenceStep(data);
      onSuccess();
    } catch (err) {
      logApiError('Automation email save error:', err);
      setError(apiErrorMessage(err, 'The email could not be saved. Please try again.'));
    } finally {
      setSaving(false);
    }
  };

  return (
    <Dialog open={open} onClose={(_, reason) => { if (!saving && reason !== 'backdropClick') onClose(); }} maxWidth="sm" fullWidth aria-labelledby="automation-email-title">
      <DialogTitle id="automation-email-title">{step ? 'Edit email' : 'Add email'}</DialogTitle>
      <DialogContent>
        <Stack spacing={2.5} sx={{ pt: 1 }}>
          {error && <Alert severity="error">{error}</Alert>}
          <TextField
            label="Name" required autoFocus fullWidth value={form.name} error={Boolean(errors.name)} inputProps={{ maxLength: 200 }}
            helperText={errors.name || 'For your own overview; the client does not see it.'} onChange={(e) => change('name')(e.target.value)}
          />
          <TextField
            select label="Email template" required fullWidth value={choices.some((t) => t.id === form.template) ? form.template : ''}
            error={Boolean(errors.template)} helperText={errors.template || (chosen ? `Subject: ${chosen.subject}` : ' ')} onChange={(e) => change('template')(e.target.value)}
          >
            {choices.length === 0 && <MenuItem value="" disabled>No active templates</MenuItem>}
            {choices.map((t) => <MenuItem key={t.id} value={t.id} sx={{ whiteSpace: 'normal' }}>{t.name}{t.is_active ? '' : ' (inactive)'}</MenuItem>)}
          </TextField>
          <Stack direction={{ xs: 'column', sm: 'row' }} spacing={2.5}>
            <TextField
              label="Position" required fullWidth value={form.position} error={Boolean(errors.position)} helperText={errors.position || '1 is sent first.'}
              inputProps={{ inputMode: 'numeric' }} onChange={(e) => change('position')(e.target.value)}
            />
            <TextField
              label="Days to wait" required fullWidth value={form.delay} error={Boolean(errors.delay)} helperText={errors.delay || daysHint(!existingSteps.some((s) => s.id !== step?.id && s.step_number < wholeNumber(form.position)), sequenceType)}
              inputProps={{ inputMode: 'numeric' }} onChange={(e) => change('delay')(e.target.value)}
            />
          </Stack>
          <div>
            <FormControlLabel control={<Switch checked={form.active} onChange={(e) => change('active')(e.target.checked)} />} label="Active" />
            <Typography variant="body2" color="text.secondary">An inactive email is left out.</Typography>
          </div>
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose} disabled={saving}>Cancel</Button>
        <Button variant="contained" onClick={save} disabled={saving}>{saving ? 'Saving…' : 'Save'}</Button>
      </DialogActions>
    </Dialog>
  );
};

export default SequenceStepForm;
