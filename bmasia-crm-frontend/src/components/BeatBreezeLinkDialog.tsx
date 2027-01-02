import React, { useEffect, useState } from 'react';
import {
  Alert, Autocomplete, Button, Dialog, DialogActions, DialogContent, DialogTitle, Divider, Stack, TextField, Typography,
} from '@mui/material';
import ApiService from '../services/api';
import {
  BeatBreezeAccount, createClientFromBeatBreeze, linkBeatBreezeAccount, NamedRecord,
} from '../services/beatBreeze';
import { apiErrorMessage, logApiError } from '../utils/logApiError';

interface Props {
  account: BeatBreezeAccount | null;
  onClose: () => void;
  /** What was done, in a sentence. */
  onDone: (message: string) => void;
}

/** Links one Beat Breeze account to a client, or makes a new client from it. */
const BeatBreezeLinkDialog: React.FC<Props> = ({ account, onClose, onDone }) => {
  const [companies, setCompanies] = useState<NamedRecord[]>([]);
  const [company, setCompany] = useState<NamedRecord | null>(null);
  const [name, setName] = useState('');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    if (!account) return;
    setError('');
    setSaving(false);
    setCompany(account.suggestions[0] || null);
    setName(account.name);
    ApiService.getCompaniesSimple()
      .then((rows) => setCompanies(rows.map((row) => ({ id: String(row.id), name: row.name }))))
      .catch((err) => {
        logApiError('Failed to load companies:', err);
        setError('The list of clients could not be loaded. Close this window and try again.');
      });
  }, [account]);

  if (!account) return null;

  const run = async (work: () => Promise<unknown>, done: string) => {
    setSaving(true);
    setError('');
    try {
      await work();
      onDone(done);
    } catch (err) {
      logApiError('Failed to link the Beat Breeze account:', err);
      setError(apiErrorMessage(err, 'The account could not be linked.'));
      setSaving(false);
    }
  };

  return (
    <Dialog open onClose={saving ? undefined : onClose} fullWidth maxWidth="sm" aria-labelledby="link-title">
      <DialogTitle id="link-title">Link “{account.name}”</DialogTitle>
      <DialogContent>
        {error && <Alert severity="error" sx={{ mb: 2 }}>{error}</Alert>}
        <Typography variant="subtitle2">To a client we already have</Typography>
        <Typography variant="body2" color="text.secondary" sx={{ mb: 1.5 }}>
          {account.suggestions.length > 0
            ? `Suggested: ${account.suggestions.map((row) => `${row.name} (${row.why})`).join(', ')}`
            : 'No client has the same name or email. Search for it if it is called something else here.'}
        </Typography>
        <Stack direction={{ xs: 'column', sm: 'row' }} spacing={1.5}>
          <Autocomplete
            fullWidth
            size="small"
            options={companies}
            value={company}
            onChange={(_, value) => setCompany(value)}
            getOptionLabel={(option) => option.name}
            getOptionKey={(option) => option.id}
            isOptionEqualToValue={(option, value) => option.id === value.id}
            renderInput={(params) => <TextField {...params} label="Client" />}
          />
          <Button
            variant="contained"
            disabled={!company || saving}
            onClick={() => company && run(() => linkBeatBreezeAccount(account.id, company.id), `Linked to ${company.name}`)}
            sx={{ flexShrink: 0 }}
          >
            Link
          </Button>
        </Stack>
        {!account.crm && (
          <>
            <Divider sx={{ my: 3 }}>or</Divider>
            <Typography variant="subtitle2">As a new client</Typography>
            <Typography variant="body2" color="text.secondary" sx={{ mb: 1.5 }}>
              {account.owner_email
                ? `Creates the client with ${account.owner_email} as its contact. No automatic emails go out.`
                : 'Creates the client without a contact. No automatic emails go out.'}
            </Typography>
            <Stack direction={{ xs: 'column', sm: 'row' }} spacing={1.5}>
              <TextField fullWidth size="small" label="Name of the new client" value={name} onChange={(e) => setName(e.target.value)} />
              <Button
                variant="outlined"
                disabled={!name.trim() || saving}
                onClick={() => run(() => createClientFromBeatBreeze(account.id, name.trim()), `${name.trim()} is now a client`)}
                sx={{ flexShrink: 0 }}
              >
                Create client
              </Button>
            </Stack>
          </>
        )}
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose} disabled={saving}>Cancel</Button>
      </DialogActions>
    </Dialog>
  );
};

export default BeatBreezeLinkDialog;
