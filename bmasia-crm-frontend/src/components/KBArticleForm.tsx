import React, { useCallback, useEffect, useState } from 'react';
import {
  Alert, Autocomplete, Box, Button, Chip, Dialog, DialogActions, DialogContent, DialogTitle, FormControl, FormControlLabel, FormHelperText,
  IconButton, InputLabel, MenuItem, Paper, Select, Skeleton, Switch, TextField, Typography,
} from '@mui/material';
import { AttachFile, Close } from '@mui/icons-material';
import { KBArticle, KBAttachment, KBCategory, KBTag } from '../types';
import ApiService from '../services/api';
import RichTextEditor from './RichTextEditor';
import SafeHtml from './SafeHtml';
import { PageHeader } from './ui';
import { apiErrorMessage, logApiError } from '../utils/logApiError';

interface KBArticleFormProps {
  articleId?: string;
  onSave: (article: KBArticle) => void;
  onCancel: () => void;
}

const EMPTY = {
  title: '', excerpt: '', category: '', tags: [] as string[], content: '',
  status: 'draft' as KBArticle['status'], visibility: 'internal' as KBArticle['visibility'], featured: false,
};
type FormData = typeof EMPTY;
const AUTO_SAVE_MS = 30000;
const MIN_LENGTH = 100; // the server refuses shorter articles

const toServer = (form: FormData) => {
  const { category, tags, ...rest } = form;
  return { ...rest, category_id: category, tag_ids: tags };
};
const textLength = (html: string) => html.replace(/<[^<]+?>/g, '').trim().length;

const KBArticleForm: React.FC<KBArticleFormProps> = ({ articleId, onSave, onCancel }) => {
  const [form, setForm] = useState<FormData>(EMPTY);
  /** What the server has. A new article gets one as soon as it is saved the first time. */
  const [stored, setStored] = useState<{ id: string; form: FormData } | null>(null);
  const [storedCategory, setStoredCategory] = useState<KBArticle['category'] | null>(null);
  const [categories, setCategories] = useState<KBCategory[]>([]);
  const [tags, setTags] = useState<KBTag[]>([]);
  const [uploaded, setUploaded] = useState<KBAttachment[]>([]);
  const [files, setFiles] = useState<File[]>([]);
  const [loading, setLoading] = useState(Boolean(articleId));
  const [loadError, setLoadError] = useState('');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [previewOpen, setPreviewOpen] = useState(false);
  const [autoSavedAt, setAutoSavedAt] = useState('');

  const set = (changes: Partial<FormData>) => setForm((f) => ({ ...f, ...changes }));

  useEffect(() => {
    const rows = (response: any) => response.data?.results || response.data || [];
    ApiService.getKBCategories().then((r) => setCategories(rows(r))).catch((err) => {
      logApiError('Failed to load categories:', err);
      setError('The categories could not be loaded.');
    });
    ApiService.getKBTags().then((r) => setTags(rows(r))).catch((err) => logApiError('Failed to load tags:', err));
  }, []);

  const loadArticle = useCallback(async () => {
    if (!articleId) return;
    setLoading(true);
    setLoadError('');
    try {
      const article: KBArticle = await ApiService.getKBArticle(articleId);
      const loaded: FormData = {
        title: article.title, excerpt: article.excerpt || '', category: article.category?.id || '', tags: article.tags.map((t) => t.id),
        content: article.content, status: article.status, visibility: article.visibility, featured: article.featured,
      };
      setForm(loaded);
      setStored({ id: article.id, form: loaded });
      setStoredCategory(article.category);
      setUploaded(article.attachments || []);
    } catch (err) {
      logApiError('Failed to load article:', err);
      setLoadError('The article could not be loaded.');
    } finally {
      setLoading(false);
    }
  }, [articleId]);
  useEffect(() => { loadArticle(); }, [loadArticle]);

  // Only drafts save themselves: a published article changes when someone presses Save, not while they type.
  const changed = Boolean(stored) && JSON.stringify(form) !== JSON.stringify(stored!.form);
  const autoSaves = changed && !saving && stored!.form.status === 'draft' && form.status === 'draft'
    && Boolean(form.title.trim() && form.category) && textLength(form.content) >= MIN_LENGTH;
  useEffect(() => {
    if (!autoSaves || !stored) return undefined;
    const timer = setTimeout(async () => {
      try {
        await ApiService.updateKBArticle(stored.id, toServer(form));
        setStored({ id: stored.id, form });
        setAutoSavedAt(new Date().toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' }));
      } catch (err) {
        logApiError('Auto-save failed:', err);
      }
    }, AUTO_SAVE_MS);
    return () => clearTimeout(timer);
  }, [autoSaves, form, stored]);

  const validate = () => {
    const found: Record<string, string> = {};
    if (!form.title.trim()) found.title = 'Title is required';
    if (!form.category) found.category = 'Category is required';
    const length = textLength(form.content);
    if (!length) found.content = 'Content is required';
    else if (length < MIN_LENGTH) found.content = `Write at least ${MIN_LENGTH} characters (now ${length})`;
    setErrors(found);
    return Object.keys(found).length === 0;
  };

  const save = async () => {
    setError('');
    if (!validate()) {
      setError('Some fields need attention. They are marked above.');
      return;
    }
    setSaving(true);
    try {
      const article: KBArticle = stored
        ? await ApiService.updateKBArticle(stored.id, toServer(form))
        : await ApiService.createKBArticle(toServer(form));
      setStored({ id: article.id, form });

      const failed: File[] = [];
      for (const file of files) {
        try {
          await ApiService.uploadKBAttachment(article.id, file);
        } catch (err) {
          logApiError('Failed to upload a file:', err);
          failed.push(file);
        }
      }
      setFiles(failed);
      if (failed.length > 0) {
        // The article is stored. Saving again only tries the files that are still listed.
        setError(`The article is saved, but not: ${failed.map((f) => f.name).join(', ')}. Save again to retry, or remove the file.`);
        return;
      }
      onSave(article);
    } catch (err) {
      logApiError('Failed to save article:', err);
      setError(apiErrorMessage(err, 'The article could not be saved.'));
    } finally {
      setSaving(false);
    }
  };

  const crumbs = [
    { label: 'Help articles', to: '/knowledge-base' },
    ...(articleId ? [{ label: stored?.form.title || 'Article', to: `/knowledge-base/${articleId}` }, { label: 'Edit' }] : [{ label: 'New' }]),
  ];
  const header = (
    <PageHeader
      title={articleId ? 'Edit article' : 'New article'} breadcrumbs={crumbs}
      subtitle={autoSavedAt ? `Draft saved at ${autoSavedAt}` : form.status === 'draft' && stored ? 'Drafts save themselves while you write.' : undefined}
      actions={<Button variant="outlined" onClick={() => setPreviewOpen(true)} disabled={!form.content}>Preview</Button>}
    />
  );
  if (loadError) return <Box>{header}<Alert severity="error" action={<Button color="inherit" size="small" onClick={loadArticle}>Try again</Button>}>{loadError}</Alert></Box>;
  if (loading) return <Box>{header}<Skeleton variant="rounded" height={420} /></Box>;

  return (
    <Box>
      {header}
      <Paper sx={{ p: { xs: 2, sm: 3 }, maxWidth: 960 }}>
        <Box sx={{ display: 'grid', gridTemplateColumns: { xs: 'minmax(0, 1fr)', sm: 'repeat(2, minmax(0, 1fr))' }, gap: 2.5 }}>
          <TextField
            sx={{ gridColumn: '1 / -1' }} fullWidth required label="Title" value={form.title} onChange={(e) => set({ title: e.target.value })}
            error={Boolean(errors.title)} helperText={errors.title} disabled={saving} inputProps={{ maxLength: 255 }}
          />
          <TextField
            sx={{ gridColumn: '1 / -1' }} fullWidth multiline rows={2} label="Summary" value={form.excerpt} onChange={(e) => set({ excerpt: e.target.value })}
            helperText="One or two sentences, shown in the list" disabled={saving}
          />
          <FormControl fullWidth required error={Boolean(errors.category)}>
            <InputLabel id="kb-category">Category</InputLabel>
            <Select labelId="kb-category" label="Category" value={form.category} onChange={(e) => set({ category: e.target.value })} disabled={saving}>
              {storedCategory && !categories.some((c) => c.id === storedCategory.id) && <MenuItem value={storedCategory.id}>{storedCategory.name}</MenuItem>}
              {categories.filter((c) => c.is_active || c.id === form.category).map((c) => <MenuItem key={c.id} value={c.id}>{c.full_path || c.name}</MenuItem>)}
            </Select>
            {errors.category && <FormHelperText>{errors.category}</FormHelperText>}
          </FormControl>
          <Autocomplete
            multiple options={tags} value={tags.filter((t) => form.tags.includes(t.id))} onChange={(_, chosen) => set({ tags: chosen.map((t) => t.id) })}
            getOptionLabel={(t) => t.name} isOptionEqualToValue={(a, b) => a.id === b.id} disabled={saving}
            renderInput={(params) => <TextField {...params} label="Tags" />}
            renderTags={(value, getTagProps) => value.map((option, index) => {
              const { key, ...props } = getTagProps({ index });
              return <Chip key={key} size="small" label={option.name} {...props} />;
            })}
          />
          <Box sx={{ gridColumn: '1 / -1' }}>
            <RichTextEditor extended label="Content" required minHeight={320} value={form.content} onChange={(content) => set({ content })} error={errors.content} disabled={saving} />
          </Box>
          <FormControl fullWidth>
            <InputLabel id="kb-status">Status</InputLabel>
            <Select labelId="kb-status" label="Status" value={form.status} onChange={(e) => set({ status: e.target.value as FormData['status'] })} disabled={saving}>
              <MenuItem value="draft">Draft</MenuItem>
              <MenuItem value="published">Published</MenuItem>
              <MenuItem value="archived">Archived</MenuItem>
            </Select>
          </FormControl>
          <FormControl fullWidth>
            <InputLabel id="kb-visibility">Written for</InputLabel>
            <Select labelId="kb-visibility" label="Written for" value={form.visibility} onChange={(e) => set({ visibility: e.target.value as FormData['visibility'] })} disabled={saving}>
              <MenuItem value="internal">The team only</MenuItem>
              <MenuItem value="public">Clients too</MenuItem>
            </Select>
          </FormControl>
          <FormControlLabel
            sx={{ gridColumn: '1 / -1' }} disabled={saving} label="Show it as a featured article above the list"
            control={<Switch checked={form.featured} onChange={(e) => set({ featured: e.target.checked })} />}
          />
          <Box sx={{ gridColumn: '1 / -1' }}>
            <Button variant="outlined" component="label" startIcon={<AttachFile />} disabled={saving}>
              Add Files
              <input
                type="file" hidden multiple aria-label="Files"
                onChange={(e) => {
                  const chosen = Array.from(e.target.files || []);
                  setFiles((current) => [...current, ...chosen]);
                  e.target.value = '';
                }}
              />
            </Button>
            {uploaded.length > 0 && <Typography variant="body2" color="text.secondary" sx={{ mt: 1, overflowWrap: 'anywhere' }}>Already attached: {uploaded.map((f) => f.name).join(', ')}</Typography>}
            {files.map((file, index) => (
              <Box key={`${file.name}-${index}`} sx={{ display: 'flex', alignItems: 'center', gap: 1, mt: 1 }}>
                <Typography variant="body2" sx={{ overflowWrap: 'anywhere' }}>{file.name}</Typography>
                <IconButton size="small" aria-label={`Remove ${file.name}`} onClick={() => setFiles(files.filter((_, i) => i !== index))} disabled={saving}><Close fontSize="small" /></IconButton>
              </Box>
            ))}
          </Box>
        </Box>
        {error && <Alert severity="error" sx={{ mt: 3 }}>{error}</Alert>}
        <Box sx={{ display: 'flex', justifyContent: 'flex-end', gap: 1, mt: 3 }}>
          <Button onClick={onCancel} disabled={saving}>Cancel</Button>
          <Button variant="contained" onClick={save} disabled={saving}>{saving ? 'Saving…' : stored ? 'Save' : 'Create Article'}</Button>
        </Box>
      </Paper>

      <Dialog open={previewOpen} onClose={() => setPreviewOpen(false)} maxWidth="md" fullWidth aria-labelledby="kb-preview">
        <DialogTitle id="kb-preview">{form.title || 'Untitled article'}</DialogTitle>
        <DialogContent dividers>
          {form.excerpt && <Typography color="text.secondary" sx={{ mb: 2 }}>{form.excerpt}</Typography>}
          <SafeHtml html={form.content} />
        </DialogContent>
        <DialogActions><Button onClick={() => setPreviewOpen(false)}>Close</Button></DialogActions>
      </Dialog>
    </Box>
  );
};

export default KBArticleForm;
