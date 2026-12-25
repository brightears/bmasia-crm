import React, { useEffect, useRef, useState } from 'react';
import {
  Alert, Autocomplete, Button, Checkbox, Dialog, DialogActions, DialogContent, DialogTitle, FormControlLabel, Stack, TextField, Typography,
} from '@mui/material';
import { Contact } from '../types';
import ApiService from '../services/api';
import { apiErrorMessage, logApiError } from '../utils/logApiError';

interface EnrollContactDialogProps {
  open: boolean;
  onClose: () => void;
  sequenceId: string;
  onSuccess: () => void;
}

const nameOf = (contact: Contact) => [contact.name, contact.company_name].filter(Boolean).join(', ');

const EnrollContactDialog: React.FC<EnrollContactDialogProps> = ({ open, onClose, sequenceId, onSuccess }) => {
  const [contacts, setContacts] = useState<Contact[]>([]);
  const [contact, setContact] = useState<Contact | null>(null);
  const [search, setSearch] = useState('');
  const [searching, setSearching] = useState(false);
  const [notes, setNotes] = useState('');
  const [paused, setPaused] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    if (!open) return;
    setContact(null);
    setSearch('');
    setNotes('');
    setPaused(false);
    setError('');
  }, [open]);

  // Asks the server shortly after typing stops, and only shows the newest answer.
  const latest = useRef(0);
  useEffect(() => {
    if (!open) return undefined;
    const request = ++latest.current;
    const timer = setTimeout(async () => {
      setSearching(true);
      try {
        const response = await ApiService.getContacts({ is_active: true, page_size: 50, ...(search && { search }) });
        if (request === latest.current) setContacts(response.results || []);
      } catch (err) {
        if (request !== latest.current) return;
        logApiError('Failed to fetch contacts:', err);
        setError('The contacts could not be loaded.');
      } finally {
        if (request === latest.current) setSearching(false);
      }
    }, search ? 250 : 0);
    return () => clearTimeout(timer);
  }, [open, search]);

  const save = async () => {
    if (!contact) { setError('Choose a contact.'); return; }
    setSaving(true);
    setError('');
    try {
      await ApiService.createSequenceEnrollment({ sequence: sequenceId, contact: contact.id, status: paused ? 'paused' : 'active', notes });
      onSuccess();
    } catch (err) {
      logApiError('Failed to add contact to automation:', err);
      const reason = apiErrorMessage(err, 'The contact could not be added. Please try again.');
      setError(/unique set/i.test(reason) ? 'This contact is already in this automation.' : reason);
    } finally {
      setSaving(false);
    }
  };

  return (
    <Dialog open={open} onClose={(_, reason) => { if (!saving && reason !== 'backdropClick') onClose(); }} maxWidth="sm" fullWidth aria-labelledby="enroll-title">
      <DialogTitle id="enroll-title">Add contact</DialogTitle>
      <DialogContent>
        <Stack spacing={2.5} sx={{ pt: 1 }}>
          {error && <Alert severity="error">{error}</Alert>}
          <Autocomplete
            options={contacts} value={contact} loading={searching} filterOptions={(options) => options} noOptionsText="No contacts found"
            getOptionLabel={nameOf} isOptionEqualToValue={(a, b) => a.id === b.id} getOptionDisabled={(option) => !option.email}
            onChange={(_, next) => { setContact(next); setError(''); }}
            onInputChange={(_, text, reason) => { if (reason !== 'reset') setSearch(reason === 'clear' ? '' : text); }}
            renderOption={({ key, ...props }: any, option) => (
              <li {...props} key={option.id}>
                <span>
                  <Typography component="span" sx={{ display: 'block', fontSize: '0.875rem' }}>{nameOf(option)}</Typography>
                  <Typography component="span" variant="body2" color="text.secondary">{option.email || 'No email address'}</Typography>
                </span>
              </li>
            )}
            renderInput={(params) => <TextField {...params} label="Contact" required placeholder="Name, email or company" helperText={contact?.email || 'The contact starts with the first email.'} />}
          />
          <TextField label="Notes" fullWidth multiline minRows={2} value={notes} onChange={(e) => setNotes(e.target.value)} />
          <FormControlLabel control={<Checkbox checked={paused} onChange={(e) => setPaused(e.target.checked)} />} label="Add paused, without sending emails yet" />
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose} disabled={saving}>Cancel</Button>
        <Button variant="contained" onClick={save} disabled={saving}>{saving ? 'Adding…' : 'Add Contact'}</Button>
      </DialogActions>
    </Dialog>
  );
};

export default EnrollContactDialog;
