import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { Alert, Box, Button, Checkbox, FormControlLabel, InputAdornment, Skeleton, TextField, Typography } from '@mui/material';
import { Search } from '@mui/icons-material';
import { Contact } from '../types';
import ApiService from '../services/api';
import { EmptyState } from './ui';
import { whyNotEmailed } from '../utils/campaigns';
import { loadAll } from '../utils/loadAll';
import { logApiError } from '../utils/logApiError';

interface AudienceSelectorProps {
  campaignType: string;
  selectedContactIds: string[];
  onSelectionChange: (contactIds: string[]) => void;
}

/** More companies than this are not drawn at once; the search finds the rest. */
const COMPANIES_SHOWN = 50;

const AudienceSelector: React.FC<AudienceSelectorProps> = ({ campaignType, selectedContactIds, onSelectionChange }) => {
  const [contacts, setContacts] = useState<Contact[] | null>(null);
  const [failed, setFailed] = useState(false);
  const [search, setSearch] = useState('');

  const load = useCallback(async () => {
    setFailed(false);
    try {
      setContacts(await loadAll<Contact>((params) => ApiService.getContacts({ is_active: true, ordering: 'company__name', ...params })));
    } catch (err) {
      logApiError('Failed to load contacts:', err);
      setFailed(true);
    }
  }, []);
  useEffect(() => { load(); }, [load]);

  const selected = useMemo(() => new Set(selectedContactIds), [selectedContactIds]);
  const companies = useMemo(() => {
    const term = search.trim().toLowerCase();
    const groups = new Map<string, Contact[]>();
    (contacts || []).forEach((contact) => {
      const company = contact.company_name || 'No company';
      if (term && ![contact.name, contact.email, company].some((text) => (text || '').toLowerCase().includes(term))) return;
      groups.set(company, [...(groups.get(company) || []), contact]);
    });
    return Array.from(groups.entries()).sort(([a], [b]) => a.localeCompare(b));
  }, [contacts, search]);

  if (failed) return <Alert severity="error" action={<Button color="inherit" size="small" onClick={load}>Try again</Button>}>The contacts could not be loaded.</Alert>;
  if (!contacts) return <Box>{[0, 1, 2, 3].map((i) => <Skeleton key={i} height={44} />)}</Box>;

  const allowed = (list: Contact[]) => list.filter((c) => !whyNotEmailed(c, campaignType)).map((c) => c.id);
  const shown = allowed(companies.flatMap(([, people]) => people));
  const add = (ids: string[]) => onSelectionChange(Array.from(new Set([...selectedContactIds, ...ids])));
  const remove = (ids: string[]) => { const gone = new Set(ids); onSelectionChange(selectedContactIds.filter((id) => !gone.has(id))); };

  return (
    <Box>
      <Box sx={{ display: 'flex', gap: 1.5, alignItems: 'center', flexWrap: 'wrap', mb: 1.5 }}>
        <TextField
          sx={{ flex: '1 1 240px' }} inputProps={{ 'aria-label': 'Search contacts' }} placeholder="Search by name, email or company"
          value={search} onChange={(e) => setSearch(e.target.value)}
          InputProps={{ startAdornment: <InputAdornment position="start"><Search /></InputAdornment> }}
        />
        <Button variant="outlined" onClick={() => add(shown)} disabled={shown.length === 0}>{search ? `Add These ${shown.length}` : `Add All ${shown.length}`}</Button>
        <Button onClick={() => onSelectionChange([])} disabled={selectedContactIds.length === 0}>Clear</Button>
      </Box>
      <Typography variant="body2" role="status" sx={{ mb: 1.5, fontWeight: 600 }}>{selectedContactIds.length} of {contacts.length} contacts chosen</Typography>

      <Box sx={{ maxHeight: 420, overflowY: 'auto', border: 1, borderColor: 'divider', borderRadius: 2 }}>
        {companies.length === 0 && <EmptyState compact title="Nobody matches this search" description="Try a shorter word." />}
        {companies.slice(0, COMPANIES_SHOWN).map(([company, people]) => {
          const ids = allowed(people);
          const chosen = ids.filter((id) => selected.has(id)).length;
          return (
            <Box key={company} sx={{ px: 2, py: 1, borderBottom: 1, borderColor: 'divider', '&:last-child': { borderBottom: 0 } }}>
              <FormControlLabel
                label={<Typography variant="body2" sx={{ fontWeight: 600 }}>{company}</Typography>}
                control={(
                  <Checkbox
                    size="small" disabled={ids.length === 0} checked={ids.length > 0 && chosen === ids.length} indeterminate={chosen > 0 && chosen < ids.length}
                    onChange={() => (chosen === ids.length ? remove(ids) : add(ids))}
                  />
                )}
              />
              {people.map((contact) => {
                const reason = whyNotEmailed(contact, campaignType);
                return (
                  <FormControlLabel
                    key={contact.id} sx={{ display: 'flex', ml: 2, mr: 0 }} disabled={Boolean(reason)}
                    control={<Checkbox size="small" checked={selected.has(contact.id)} onChange={() => (selected.has(contact.id) ? remove([contact.id]) : add([contact.id]))} />}
                    label={(
                      <Typography variant="body2" sx={{ overflowWrap: 'anywhere' }}>
                        {contact.name} <Box component="span" sx={{ color: 'text.secondary' }}>{[contact.email, reason].filter(Boolean).join(' · ')}</Box>
                      </Typography>
                    )}
                  />
                );
              })}
            </Box>
          );
        })}
      </Box>
      {companies.length > COMPANIES_SHOWN && (
        <Typography variant="body2" color="text.secondary" sx={{ mt: 1 }}>Showing {COMPANIES_SHOWN} of {companies.length} companies. Search to find the others.</Typography>
      )}
    </Box>
  );
};

export default AudienceSelector;
