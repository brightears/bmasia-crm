import React, { useEffect, useRef, useState } from 'react';
import {
  Alert, Box, Button, Chip, Dialog, DialogActions, DialogContent, DialogTitle, FormControlLabel, MenuItem, Stack, Switch, TextField, Typography,
} from '@mui/material';
import { ContractTemplate } from '../types';
import ApiService from '../services/api';
import { CONTRACT_PDF_FORMATS, CONTRACT_VARIABLES } from '../utils/contractTemplates';
import { apiErrorMessage, logApiError } from '../utils/logApiError';

interface ContractTemplateFormProps {
  open: boolean;
  onClose: () => void;
  onSave: () => void;
  template: ContractTemplate | null;
}

const blank = (template: ContractTemplate | null) => ({
  name: template?.name || '', template_type: template?.template_type || 'preamble', pdf_format: template?.pdf_format || 'standard',
  version: template?.version || '1.0', content: template?.content || '', is_active: template?.is_active ?? true,
});

const ContractTemplateForm: React.FC<ContractTemplateFormProps> = ({ open, onClose, onSave, template }) => {
  const [form, setForm] = useState(blank(template));
  const [saving, setSaving] = useState(false);
  const [checked, setChecked] = useState(false);
  const [error, setError] = useState('');
  const text = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    if (!open) return;
    setForm(blank(template));
    setChecked(false);
    setError('');
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  const change = (key: keyof typeof form, value: string | boolean) => setForm((prev) => ({ ...prev, [key]: value }));

  const insert = (name: string) => {
    const box = text.current;
    const start = box?.selectionStart ?? form.content.length;
    const variable = `{{${name}}}`;
    change('content', form.content.slice(0, start) + variable + form.content.slice(box?.selectionEnd ?? start));
    setTimeout(() => { box?.focus(); box?.setSelectionRange(start + variable.length, start + variable.length); }, 0);
  };

  const save = async () => {
    setChecked(true);
    if (!form.name.trim() || !form.content.trim()) return;
    setSaving(true);
    setError('');
    try {
      if (template) await ApiService.updateContractTemplate(template.id, form);
      else await ApiService.createContractTemplate(form);
      onSave();
    } catch (err) {
      logApiError('Failed to save template:', err);
      setError(apiErrorMessage(err, 'The template could not be saved. Please try again.'));
    } finally {
      setSaving(false);
    }
  };

  const missing = (value: string, words: string) => (checked && !value.trim() ? words : undefined);

  return (
    <Dialog open={open} onClose={(_, reason) => { if (!saving && reason !== 'backdropClick') onClose(); }} maxWidth="md" fullWidth aria-labelledby="contract-template-title">
      <DialogTitle id="contract-template-title">{template ? 'Edit contract template' : 'New contract template'}</DialogTitle>
      <DialogContent>
        <Stack spacing={2.5} sx={{ pt: 1 }}>
          <TextField
            label="Name" required fullWidth value={form.name} error={Boolean(missing(form.name, 'x'))} helperText={missing(form.name, 'Enter a name.')}
            onChange={(e) => change('name', e.target.value)}
          />
          <Box sx={{ display: 'grid', gap: 2.5, gridTemplateColumns: { xs: '1fr', sm: '2fr 1fr' } }}>
            <TextField select label="PDF layout" fullWidth value={form.pdf_format} onChange={(e) => change('pdf_format', e.target.value)}>
              {CONTRACT_PDF_FORMATS.map((f) => <MenuItem key={f.value} value={f.value}>{f.label}</MenuItem>)}
            </TextField>
            <TextField label="Version" fullWidth value={form.version} onChange={(e) => change('version', e.target.value)} />
          </Box>
          <TextField
            label="Text" required fullWidth multiline minRows={12} maxRows={24} value={form.content} inputRef={text} error={Boolean(missing(form.content, 'x'))}
            helperText={missing(form.content, 'Enter the text.') || 'Use <b>bold</b>, <i>italic</i> and <br/> for a new line.'}
            inputProps={{ spellCheck: false, style: { fontFamily: 'monospace', fontSize: '0.8125rem' } }} onChange={(e) => change('content', e.target.value)}
          />
          <Box>
            <Typography variant="body2" color="text.secondary" sx={{ mb: 1 }}>Click to insert at the cursor. The contract then shows its own details.</Typography>
            <Box sx={{ display: 'flex', flexWrap: 'wrap', gap: 1 }}>
              {CONTRACT_VARIABLES.map((v) => <Chip key={v.name} size="small" variant="outlined" label={v.label} title={`{{${v.name}}}${v.hint ? `: ${v.hint}` : ''}`} onClick={() => insert(v.name)} />)}
            </Box>
          </Box>
          <FormControlLabel control={<Switch checked={form.is_active} onChange={(e) => change('is_active', e.target.checked)} />} label="Active" />
          {error && <Alert severity="error">{error}</Alert>}
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose} disabled={saving}>Cancel</Button>
        <Button variant="contained" onClick={save} disabled={saving}>{saving ? 'Saving…' : 'Save'}</Button>
      </DialogActions>
    </Dialog>
  );
};

export default ContractTemplateForm;
