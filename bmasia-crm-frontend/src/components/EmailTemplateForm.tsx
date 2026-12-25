import React, { useEffect, useRef, useState } from 'react';
import {
  Alert, Box, Button, Chip, Dialog, DialogActions, DialogContent, DialogTitle, FormControlLabel, MenuItem, Stack, Switch, TextField, Typography,
} from '@mui/material';
import type ReactQuill from 'react-quill-new';
import { EmailTemplate, TemplateVariable } from '../types';
import ApiService from '../services/api';
import { EmailFrame } from './EmailTemplatePreview';
import RichTextEditor from './RichTextEditor';
import { COMMON_VARIABLES, hasOwnLayout, TEMPLATE_LANGUAGES, TEMPLATE_TYPES } from '../utils/emailTemplates';
import { apiErrorMessage, logApiError } from '../utils/logApiError';

interface EmailTemplateFormProps {
  open: boolean;
  onClose: () => void;
  onSave: () => void;
  /** The template to change; leave out for a new one. */
  template: EmailTemplate | null;
  /** Starting text for a new template, for a copy. */
  copyOf?: Partial<EmailTemplate> | null;
  /** Types that have a template already: the server allows one each. */
  usedTypes?: string[];
}

type Form = Pick<EmailTemplate, 'name' | 'template_type' | 'language' | 'subject' | 'body_html' | 'is_active'> & { department: string; notes: string };
const DEPARTMENTS = ['Sales', 'Finance', 'Tech', 'Music', 'Admin'];
const DEPARTMENT_NAMES: Record<string, string> = { Tech: 'Tech support', Music: 'Music design' };
const textOf = (html: string) => new DOMParser().parseFromString(html, 'text/html').body.textContent?.trim() || '';

const EmailTemplateForm: React.FC<EmailTemplateFormProps> = (props) => {
  const [saving, setSaving] = useState(false);
  return (
    <Dialog open={props.open} onClose={(_, reason) => { if (!saving && reason !== 'backdropClick') props.onClose(); }} maxWidth="md" fullWidth aria-labelledby="template-form-title">
      <Fields {...props} saving={saving} setSaving={setSaving} />
    </Dialog>
  );
};

/** Mounted each time the dialog opens, so the text editor starts with the template's text. */
const Fields: React.FC<EmailTemplateFormProps & { saving: boolean; setSaving: (saving: boolean) => void }> = ({
  onClose, onSave, template, copyOf, usedTypes = [], saving, setSaving,
}) => {
  const from: Partial<EmailTemplate> = template || copyOf || {};
  const [form, setForm] = useState<Form>({
    name: from.name || '', template_type: from.template_type || '', language: from.language || 'en', department: from.department || '',
    subject: from.subject || '', body_html: from.body_html || '', notes: from.notes || '', is_active: from.is_active ?? true,
  });
  const [asHtml] = useState(hasOwnLayout(from.body_html || ''));
  const [variables, setVariables] = useState<TemplateVariable[]>(COMMON_VARIABLES);
  const [error, setError] = useState('');
  const [errors, setErrors] = useState<Partial<Record<keyof Form, string>>>({});
  const editor = useRef<ReactQuill>(null);
  const source = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    if (!form.template_type) { setVariables(COMMON_VARIABLES); return undefined; }
    let current = true;
    ApiService.getTemplateVariables(form.template_type)
      .then((list) => { if (current && list.length > 0) setVariables(list); })
      .catch((err) => logApiError('Template variables error:', err));
    return () => { current = false; };
  }, [form.template_type]);

  const change = <K extends keyof Form>(key: K, value: Form[K]) => {
    setForm((prev) => ({ ...prev, [key]: value }));
    setErrors((prev) => (prev[key] ? { ...prev, [key]: undefined } : prev));
  };

  const insert = (variable: string) => {
    if (asHtml) {
      const box = source.current;
      const at = box?.selectionStart ?? form.body_html.length;
      change('body_html', form.body_html.slice(0, at) + variable + form.body_html.slice(box?.selectionEnd ?? at));
      return;
    }
    const quill = editor.current?.getEditor();
    if (!quill) return;
    const at = quill.getSelection(true)?.index ?? quill.getLength();
    quill.insertText(at, variable, 'user');
    quill.setSelection(at + variable.length, 0);
  };

  const save = async () => {
    const found: typeof errors = {
      name: form.name.trim() ? undefined : 'Enter a name.',
      template_type: form.template_type ? undefined : 'Choose a type.',
      subject: form.subject.trim() ? undefined : 'Enter a subject.',
      body_html: textOf(form.body_html) ? undefined : 'Write the email.',
    };
    setErrors(found);
    if (Object.values(found).some(Boolean)) return;
    setSaving(true);
    setError('');
    try {
      if (template) await ApiService.updateEmailTemplate(template.id, form);
      else await ApiService.createEmailTemplate(form);
      onSave();
    } catch (err) {
      logApiError('Template save error:', err);
      setError(apiErrorMessage(err, 'The template could not be saved. Please try again.'));
    } finally {
      setSaving(false);
    }
  };

  return (
    <>
      <DialogTitle id="template-form-title">{template ? 'Edit email template' : 'New email template'}</DialogTitle>
      <DialogContent>
        <Stack spacing={2.5} sx={{ pt: 1 }}>
          <TextField label="Name" required fullWidth value={form.name} error={Boolean(errors.name)} helperText={errors.name} inputProps={{ maxLength: 200 }} onChange={(e) => change('name', e.target.value)} />
          <Box sx={{ display: 'grid', gap: 2.5, gridTemplateColumns: { xs: '1fr', sm: '2fr 1fr 1fr' } }}>
            <TextField
              select label="Type" required fullWidth value={form.template_type} error={Boolean(errors.template_type)}
              helperText={errors.template_type || 'Each type has one template.'} onChange={(e) => change('template_type', e.target.value)}
            >
              {TEMPLATE_TYPES.map((t) => {
                const taken = usedTypes.includes(t.value) && t.value !== template?.template_type;
                return <MenuItem key={t.value} value={t.value} disabled={taken}>{t.label}{taken ? ' (has a template)' : ''}</MenuItem>;
              })}
            </TextField>
            <TextField select label="Language" fullWidth value={form.language} onChange={(e) => change('language', e.target.value as Form['language'])}>
              {TEMPLATE_LANGUAGES.map((l) => <MenuItem key={l.value} value={l.value}>{l.label}</MenuItem>)}
            </TextField>
            <TextField select label="Department" fullWidth value={form.department} onChange={(e) => change('department', e.target.value)}>
              <MenuItem value="">None</MenuItem>
              {DEPARTMENTS.map((d) => <MenuItem key={d} value={d}>{DEPARTMENT_NAMES[d] || d}</MenuItem>)}
            </TextField>
          </Box>
          <TextField label="Subject" required fullWidth value={form.subject} error={Boolean(errors.subject)} helperText={errors.subject} onChange={(e) => change('subject', e.target.value)} />

          {asHtml ? (
            <>
              <Alert severity="info">This template has its own layout, so you edit its HTML here. Change only the words between the tags.</Alert>
              <TextField
                label="Email (HTML)" required fullWidth multiline minRows={10} maxRows={20} value={form.body_html} error={Boolean(errors.body_html)} helperText={errors.body_html}
                inputRef={source} inputProps={{ spellCheck: false, style: { fontFamily: 'monospace', fontSize: '0.8125rem' } }} onChange={(e) => change('body_html', e.target.value)}
              />
              <Box>
                <Typography variant="body2" color="text.secondary" sx={{ mb: 0.75, fontWeight: 500 }}>Preview</Typography>
                <EmailFrame html={form.body_html} height={300} />
              </Box>
            </>
          ) : (
            <RichTextEditor label="Email" required forEmail editorRef={editor} minHeight={240} value={form.body_html} error={errors.body_html} onChange={(html) => change('body_html', html)} />
          )}

          <Box>
            <Typography variant="body2" color="text.secondary" sx={{ mb: 1 }}>Click to insert. The email then shows the client's own name, date or number.</Typography>
            <Box sx={{ display: 'flex', flexWrap: 'wrap', gap: 1 }}>
              {variables.map((v) => <Chip key={v.name} size="small" variant="outlined" label={v.description} title={`{{${v.name}}}`} onClick={() => insert(`{{${v.name}}}`)} />)}
            </Box>
          </Box>
          <TextField label="Notes" fullWidth multiline minRows={2} value={form.notes} helperText="Only the team sees these." onChange={(e) => change('notes', e.target.value)} />
          <FormControlLabel control={<Switch checked={form.is_active} onChange={(e) => change('is_active', e.target.checked)} />} label="Active" />
          {error && <Alert severity="error">{error}</Alert>}
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose} disabled={saving}>Cancel</Button>
        <Button variant="contained" onClick={save} disabled={saving}>{saving ? 'Saving…' : 'Save'}</Button>
      </DialogActions>
    </>
  );
};

export default EmailTemplateForm;
