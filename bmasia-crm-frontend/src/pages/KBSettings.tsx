import React, { useCallback, useEffect, useState } from 'react';
import {
  Alert, Box, Button, Chip, Dialog, DialogActions, DialogContent, DialogTitle, FormControl, FormControlLabel, IconButton, InputLabel,
  MenuItem, Select, Skeleton, Switch, Table, TableBody, TableCell, TableContainer, TableHead, TableRow, TextField, Typography,
} from '@mui/material';
import { DeleteOutline, EditOutlined, FolderOutlined, LabelOutlined } from '@mui/icons-material';
import { KBCategory, KBTag } from '../types';
import api from '../services/api';
import { ConfirmDialog, EmptyState, PageHeader, SectionCard } from '../components/ui';
import { visuallyHidden } from '../theme';
import { apiErrorMessage, logApiError } from '../utils/logApiError';

/** Colours stored with a tag. They mark the tag here and in the PDF. */
const TAG_COLORS = [
  { value: '#2196F3', label: 'Blue' }, { value: '#4CAF50', label: 'Green' }, { value: '#FF9800', label: 'Orange' }, { value: '#F44336', label: 'Red' },
  { value: '#9C27B0', label: 'Purple' }, { value: '#00BCD4', label: 'Cyan' }, { value: '#FFC107', label: 'Amber' }, { value: '#607D8B', label: 'Grey' },
];
const Dot: React.FC<{ color: string }> = ({ color }) => (
  <Box component="span" aria-hidden sx={{ display: 'inline-block', width: 10, height: 10, borderRadius: '50%', bgcolor: color, mr: 1, flexShrink: 0 }} />
);

type Editing =
  | { kind: 'category'; id?: string; name: string; description: string; parent: string; is_active: boolean }
  | { kind: 'tag'; id?: string; name: string; color: string };

const KBSettings: React.FC = () => {
  const [categories, setCategories] = useState<KBCategory[] | null>(null);
  const [tags, setTags] = useState<KBTag[] | null>(null);
  const [error, setError] = useState('');
  const [editing, setEditing] = useState<Editing | null>(null);
  const [formError, setFormError] = useState('');
  const [saving, setSaving] = useState(false);
  const [toDelete, setToDelete] = useState<{ kind: 'category' | 'tag'; id: string; name: string; used: number } | null>(null);

  const load = useCallback(async () => {
    try {
      const [c, t] = await Promise.all([api.getKBCategories(), api.getKBTags()]);
      setCategories(c.data?.results || c.data || []);
      setTags(t.data?.results || t.data || []);
      setError('');
    } catch (err) {
      logApiError('Failed to load categories and tags:', err);
      setError('The categories and tags could not be loaded.');
      setCategories((c) => c || []);
      setTags((t) => t || []);
    }
  }, []);
  useEffect(() => { load(); }, [load]);

  const open = (item: Editing) => {
    setFormError('');
    setEditing(item);
  };

  const save = async () => {
    if (!editing) return;
    const name = editing.name.trim();
    const others = (editing.kind === 'category' ? categories : tags) || [];
    if (!name) return setFormError('Give it a name.');
    if (others.some((o) => o.id !== editing.id && o.name.trim().toLowerCase() === name.toLowerCase())) return setFormError(`“${name}” is already in the list.`);
    setSaving(true);
    setFormError('');
    try {
      if (editing.kind === 'category') {
        // An empty parent is sent as null: leaving it out would keep the old one.
        const data = { name, description: editing.description.trim(), parent: editing.parent || null, is_active: editing.is_active };
        await (editing.id ? api.updateKBCategory(editing.id, data) : api.createKBCategory(data));
      } else {
        const data = { name, color: editing.color };
        await (editing.id ? api.updateKBTag(editing.id, data) : api.createKBTag(data));
      }
      setEditing(null);
      load();
    } catch (err) {
      logApiError('Failed to save:', err);
      setFormError(apiErrorMessage(err, 'This could not be saved.'));
    } finally {
      setSaving(false);
    }
    return undefined;
  };

  /** A category cannot sit under itself or under one of its own sub-categories. */
  const isBelow = (candidate: KBCategory, id?: string): boolean => {
    let current: KBCategory | undefined = candidate;
    for (let i = 0; current && i < 20; i += 1) {
      if (current.id === id) return true;
      const parent: string | null = current.parent;
      current = categories?.find((c) => c.id === parent);
    }
    return false;
  };

  const rowActions = (name: string, onEdit: () => void, onDelete: () => void) => (
    <TableCell align="right" sx={{ whiteSpace: 'nowrap' }}>
      <IconButton size="small" aria-label={`Edit ${name}`} onClick={onEdit}><EditOutlined fontSize="small" /></IconButton>
      <IconButton size="small" aria-label={`Delete ${name}`} onClick={onDelete}><DeleteOutline fontSize="small" /></IconButton>
    </TableCell>
  );
  const waiting = [0, 1, 2].map((i) => <TableRow key={i}><TableCell colSpan={3}><Skeleton /></TableCell></TableRow>);
  const head = (first: string) => (
    <TableHead><TableRow>
      <TableCell>{first}</TableCell><TableCell align="right">Articles</TableCell>
      <TableCell align="right"><Box component="span" sx={visuallyHidden}>Actions</Box></TableCell>
    </TableRow></TableHead>
  );

  return (
    <Box>
      <PageHeader title="Categories and tags" subtitle="How the help articles are sorted." breadcrumbs={[{ label: 'Help articles', to: '/knowledge-base' }, { label: 'Categories and tags' }]} />
      {error && <Alert severity="error" sx={{ mb: 2 }} action={<Button color="inherit" size="small" onClick={load}>Try again</Button>}>{error}</Alert>}
      <Box sx={{ display: 'grid', gridTemplateColumns: { xs: 'minmax(0, 1fr)', md: 'repeat(2, minmax(0, 1fr))' }, gap: 3, alignItems: 'start' }}>
        <SectionCard
          title="Categories" disablePadding
          action={<Button variant="outlined" size="small" onClick={() => open({ kind: 'category', name: '', description: '', parent: '', is_active: true })}>New Category</Button>}
        >
          <TableContainer sx={{ borderRadius: 0 }}>
            <Table aria-label="Categories">
              {head('Category')}
              <TableBody>
                {!categories ? waiting : categories.length === 0 ? (
                  <TableRow><TableCell colSpan={3}><EmptyState compact icon={<FolderOutlined />} title="No categories yet" description="Every article needs one." /></TableCell></TableRow>
                ) : categories.map((c) => (
                  <TableRow key={c.id} hover>
                    <TableCell>
                      <Typography sx={{ fontWeight: 600, fontSize: '0.875rem', overflowWrap: 'anywhere' }}>
                        {c.full_path || c.name}{!c.is_active && <Chip size="small" label="Not in use" sx={{ ml: 1 }} />}
                      </Typography>
                      {c.description && <Typography variant="body2" color="text.secondary">{c.description}</Typography>}
                    </TableCell>
                    <TableCell align="right">{c.article_count}</TableCell>
                    {rowActions(
                      c.name,
                      () => open({ kind: 'category', id: c.id, name: c.name, description: c.description || '', parent: c.parent || '', is_active: c.is_active }),
                      () => setToDelete({ kind: 'category', id: c.id, name: c.name, used: c.article_count }),
                    )}
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </TableContainer>
        </SectionCard>

        <SectionCard
          title="Tags" disablePadding
          action={<Button variant="outlined" size="small" onClick={() => open({ kind: 'tag', name: '', color: TAG_COLORS[0].value })}>New Tag</Button>}
        >
          <TableContainer sx={{ borderRadius: 0 }}>
            <Table aria-label="Tags">
              {head('Tag')}
              <TableBody>
                {!tags ? waiting : tags.length === 0 ? (
                  <TableRow><TableCell colSpan={3}><EmptyState compact icon={<LabelOutlined />} title="No tags yet" description="Tags link articles across categories." /></TableCell></TableRow>
                ) : tags.map((t) => (
                  <TableRow key={t.id} hover>
                    <TableCell sx={{ fontWeight: 600, overflowWrap: 'anywhere' }}><Dot color={t.color} />{t.name}</TableCell>
                    <TableCell align="right">{t.article_count}</TableCell>
                    {rowActions(
                      t.name,
                      () => open({ kind: 'tag', id: t.id, name: t.name, color: t.color }),
                      () => setToDelete({ kind: 'tag', id: t.id, name: t.name, used: t.article_count }),
                    )}
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </TableContainer>
        </SectionCard>
      </Box>

      <Dialog open={Boolean(editing)} onClose={(_, reason) => { if (reason !== 'backdropClick') setEditing(null); }} maxWidth="xs" fullWidth aria-labelledby="kb-dialog">
        <DialogTitle id="kb-dialog">{editing && `${editing.id ? 'Edit' : 'New'} ${editing.kind}`}</DialogTitle>
        <DialogContent>
          {editing && (
            <Box sx={{ display: 'grid', gap: 2, mt: 1 }}>
              <TextField autoFocus fullWidth required label="Name" value={editing.name} onChange={(e) => setEditing({ ...editing, name: e.target.value })} />
              {editing.kind === 'category' ? (
                <>
                  <TextField fullWidth multiline rows={2} label="Description" value={editing.description} onChange={(e) => setEditing({ ...editing, description: e.target.value })} />
                  <FormControl fullWidth>
                    <InputLabel id="kb-parent" shrink>Part of</InputLabel>
                    <Select labelId="kb-parent" label="Part of" displayEmpty notched value={editing.parent} onChange={(e) => setEditing({ ...editing, parent: e.target.value })}>
                      <MenuItem value="">None (top level)</MenuItem>
                      {(categories || []).filter((c) => !editing.id || !isBelow(c, editing.id)).map((c) => <MenuItem key={c.id} value={c.id}>{c.full_path || c.name}</MenuItem>)}
                    </Select>
                  </FormControl>
                  <FormControlLabel label="In use" control={<Switch checked={editing.is_active} onChange={(e) => setEditing({ ...editing, is_active: e.target.checked })} />} />
                </>
              ) : (
                <FormControl fullWidth>
                  <InputLabel id="kb-color">Colour</InputLabel>
                  <Select labelId="kb-color" label="Colour" value={editing.color} onChange={(e) => setEditing({ ...editing, color: e.target.value })}>
                    {!TAG_COLORS.some((c) => c.value === editing.color) && <MenuItem value={editing.color}><Dot color={editing.color} />{editing.color}</MenuItem>}
                    {TAG_COLORS.map((c) => <MenuItem key={c.value} value={c.value}><Dot color={c.value} />{c.label}</MenuItem>)}
                  </Select>
                </FormControl>
              )}
            </Box>
          )}
          {formError && <Alert severity="error" sx={{ mt: 2 }}>{formError}</Alert>}
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setEditing(null)}>Cancel</Button>
          <Button variant="contained" onClick={save} disabled={saving}>{saving ? 'Saving…' : 'Save'}</Button>
        </DialogActions>
      </Dialog>

      <ConfirmDialog
        open={Boolean(toDelete)} title={`Delete the ${toDelete?.kind || 'tag'} “${toDelete?.name || ''}”?`} confirmLabel="Delete" destructive onClose={() => setToDelete(null)}
        onConfirm={async () => {
          if (!toDelete) return;
          await (toDelete.kind === 'category' ? api.deleteKBCategory(toDelete.id) : api.deleteKBTag(toDelete.id));
          load();
        }}
      >
        {toDelete?.kind === 'tag' && toDelete.used > 0 ? `It will be taken off ${toDelete.used} ${toDelete.used === 1 ? 'article' : 'articles'}.`
          : toDelete && toDelete.used > 0 ? 'Articles still use it. Move them first, or switch the category off with Edit.' : 'This cannot be undone.'}
      </ConfirmDialog>
    </Box>
  );
};

export default KBSettings;
