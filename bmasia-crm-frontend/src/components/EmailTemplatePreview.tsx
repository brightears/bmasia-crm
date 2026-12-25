import React, { useEffect, useState } from 'react';
import { Alert, Box, Button, Dialog, DialogActions, DialogContent, DialogTitle, Skeleton, Stack, ToggleButton, ToggleButtonGroup, Typography } from '@mui/material';
import ApiService from '../services/api';
import { logApiError } from '../utils/logApiError';

interface EmailTemplatePreviewProps {
  open: boolean;
  onClose: () => void;
  templateId: string;
}

/** An email as a mail program shows it. The empty sandbox keeps anything inside it from running. */
export const EmailFrame: React.FC<{ html: string; height?: number }> = ({ html, height = 420 }) => (
  <Box component="iframe" title="Email" sandbox="" srcDoc={html} sx={{ width: '100%', height, border: 1, borderColor: 'divider', borderRadius: 1, bgcolor: '#fff', colorScheme: 'light' }} />
);

const EmailTemplatePreview: React.FC<EmailTemplatePreviewProps> = ({ open, onClose, templateId }) => {
  const [preview, setPreview] = useState<{ subject: string; body_text: string; body_html?: string } | null>(null);
  const [error, setError] = useState('');
  const [view, setView] = useState<'html' | 'text'>('html');

  useEffect(() => {
    if (!open) return undefined;
    let current = true;
    setPreview(null);
    setError('');
    setView('html');
    ApiService.previewEmailTemplate(templateId).then((data) => { if (current) setPreview(data); }).catch((err) => {
      logApiError('Preview error:', err);
      if (current) setError('The preview could not be loaded.');
    });
    return () => { current = false; };
  }, [open, templateId]);

  return (
    <Dialog open={open} onClose={onClose} maxWidth="md" fullWidth aria-labelledby="template-preview-title">
      <DialogTitle id="template-preview-title">Preview</DialogTitle>
      <DialogContent>
        {error ? <Alert severity="error">{error}</Alert> : !preview ? <Skeleton variant="rounded" height={300} /> : (
          <Stack spacing={2}>
            <Typography variant="body2" color="text.secondary">With example names and numbers. Real emails use the client's own.</Typography>
            <Box sx={{ display: 'flex', flexWrap: 'wrap', gap: 1.5, justifyContent: 'space-between', alignItems: 'center' }}>
              <Typography sx={{ fontWeight: 600, overflowWrap: 'anywhere' }}>{preview.subject}</Typography>
              <ToggleButtonGroup size="small" exclusive value={view} onChange={(_, next) => { if (next) setView(next); }} aria-label="View">
                <ToggleButton value="html">Email</ToggleButton>
                <ToggleButton value="text">Plain text</ToggleButton>
              </ToggleButtonGroup>
            </Box>
            {view === 'html' && preview.body_html
              ? <EmailFrame html={preview.body_html} />
              : <Typography component="div" variant="body2" sx={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere', p: 2, border: 1, borderColor: 'divider', borderRadius: 1 }}>{preview.body_text}</Typography>}
          </Stack>
        )}
      </DialogContent>
      <DialogActions><Button onClick={onClose}>Close</Button></DialogActions>
    </Dialog>
  );
};

export default EmailTemplatePreview;
