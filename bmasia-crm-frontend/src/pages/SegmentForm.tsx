import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  Alert, Box, Button, Divider, FormControl, FormControlLabel, FormLabel, IconButton, List, ListItem, ListItemText, MenuItem, Radio, RadioGroup,
  Skeleton, Stack, TextField, Tooltip, Typography,
} from '@mui/material';
import { Add, DeleteOutlined } from '@mui/icons-material';
import { Link as RouterLink, useNavigate, useParams } from 'react-router-dom';
import { Contact, CustomerSegment, SegmentFilterCriteria, SegmentFilterRule } from '../types';
import ApiService from '../services/api';
import { PageHeader, SectionCard } from '../components/ui';
import { AUTOMATION_STATUSES } from '../utils/emailAutomations';
import { apiErrorMessage, logApiError } from '../utils/logApiError';

interface Field { value: string; label: string; yesNo?: boolean }
const FIELDS: Record<SegmentFilterCriteria['entity'], Field[]> = {
  company: [
    { value: 'name', label: 'Company name' },
    { value: 'industry', label: 'Industry' },
    { value: 'country', label: 'Country' },
    { value: 'city', label: 'City' },
    { value: 'is_active', label: 'Active', yesNo: true },
  ],
  contact: [
    { value: 'name', label: 'Contact name' },
    { value: 'email', label: 'Email' },
    { value: 'title', label: 'Job title' },
    { value: 'contact_type', label: 'Contact type' },
    { value: 'is_primary', label: 'Main contact', yesNo: true },
    { value: 'company.name', label: 'Company name' },
    { value: 'company.industry', label: 'Company industry' },
    { value: 'company.country', label: 'Company country' },
  ],
};
const OPERATORS: { value: SegmentFilterRule['operator']; label: string }[] = [
  { value: 'equals', label: 'is' },
  { value: 'not_equals', label: 'is not' },
  { value: 'contains', label: 'contains' },
  { value: 'not_contains', label: 'does not contain' },
  { value: 'starts_with', label: 'starts with' },
  { value: 'ends_with', label: 'ends with' },
  { value: 'is_empty', label: 'is empty' },
  { value: 'is_not_empty', label: 'is not empty' },
];
const NEW_RULE: SegmentFilterRule = { field: '', operator: 'equals', value: '' };
const needsValue = (rule: SegmentFilterRule) => rule.operator !== 'is_empty' && rule.operator !== 'is_not_empty';
const isYesNo = (entity: SegmentFilterCriteria['entity'], field: string) => Boolean(FIELDS[entity].find((f) => f.value === field)?.yesNo);
const complete = (rule: SegmentFilterRule) => Boolean(rule.field) && (!needsValue(rule) || String(rule.value).trim() !== '');
/** The server wants a real yes or no for these fields; it refuses the words "true" and "false". */
const cleaned = (entity: SegmentFilterCriteria['entity'], rule: SegmentFilterRule): SegmentFilterRule => ({
  ...rule, value: isYesNo(entity, rule.field) ? String(rule.value) === 'true' : needsValue(rule) && typeof rule.value === 'string' ? rule.value.trim() : needsValue(rule) ? rule.value : '',
});

const SegmentForm: React.FC = () => {
  const navigate = useNavigate();
  const { id } = useParams<{ id: string }>();
  const [form, setForm] = useState({ name: '', description: '', status: 'active' as CustomerSegment['status'], tags: '' });
  const [segment, setSegment] = useState<CustomerSegment | null>(null);
  const [entity, setEntity] = useState<SegmentFilterCriteria['entity']>('contact');
  const [matchType, setMatchType] = useState<SegmentFilterCriteria['match_type']>('all');
  const [rules, setRules] = useState<SegmentFilterRule[]>([NEW_RULE]);
  const [members, setMembers] = useState<{ count: number; some: Contact[] } | null>(null);
  const [counting, setCounting] = useState(false);
  const [membersError, setMembersError] = useState('');
  const [loading, setLoading] = useState(Boolean(id));
  const [saving, setSaving] = useState(false);
  const [checked, setChecked] = useState(false);
  const [error, setError] = useState('');
  const [loadError, setLoadError] = useState('');
  const fixedList = segment?.segment_type === 'static';

  const load = useCallback(async () => {
    if (!id) return;
    setLoading(true);
    setLoadError('');
    try {
      const found = await ApiService.getSegment(id);
      setSegment(found);
      setForm({ name: found.name, description: found.description || '', status: found.status, tags: found.tags || '' });
      if (found.segment_type === 'static') {
        const list = await ApiService.getSegmentMembers(id, { limit: 100 });
        setMembers({ count: list.count, some: list.results || [] });
      } else {
        const criteria = found.filter_criteria || {};
        setEntity(criteria.entity || 'contact');
        setMatchType(criteria.match_type || 'all');
        setRules(criteria.rules?.length ? criteria.rules : [NEW_RULE]);
      }
    } catch (err: any) {
      logApiError('Failed to load segment:', err);
      setLoadError(err.response?.status === 404 ? 'This segment does not exist, or it was deleted.' : 'The segment could not be loaded.');
    } finally {
      setLoading(false);
    }
  }, [id]);
  useEffect(() => { load(); }, [load]);

  // Counts the members shortly after the last change, and only shows the newest answer.
  const latest = useRef(0);
  useEffect(() => {
    if (loading || fixedList) return undefined;
    const request = ++latest.current;
    setMembersError('');
    if (!rules.every(complete)) { setMembers(null); setCounting(false); return undefined; }
    setCounting(true);
    const timer = setTimeout(async () => {
      try {
        const answer = await ApiService.validateSegmentFilters({ entity, match_type: matchType, rules: rules.map((rule) => cleaned(entity, rule)) });
        if (request !== latest.current) return;
        if (answer.valid) setMembers({ count: answer.estimated_count || 0, some: answer.preview || [] });
        else { setMembers(null); setMembersError(answer.error || 'These rules do not work.'); }
      } catch (err) {
        if (request !== latest.current) return;
        logApiError('Failed to validate filters:', err);
        setMembers(null);
        setMembersError(apiErrorMessage(err, 'The members could not be counted.'));
      } finally {
        if (request === latest.current) setCounting(false);
      }
    }, 400);
    return () => clearTimeout(timer);
  }, [entity, matchType, rules, loading, fixedList]);

  const changeRule = (index: number, change: Partial<SegmentFilterRule>) => setRules(rules.map((rule, i) => (i === index ? { ...rule, ...change } : rule)));
  const chooseField = (index: number, field: string) => {
    const yesNo = isYesNo(entity, field);
    const was = isYesNo(entity, rules[index].field);
    changeRule(index, { field, ...(yesNo ? { operator: 'equals', value: 'true' } : was ? { value: '' } : {}) });
  };

  const save = async () => {
    setChecked(true);
    if (!form.name.trim() || (!fixedList && !rules.every(complete))) return;
    setSaving(true);
    setError('');
    try {
      const data: Partial<CustomerSegment> = {
        ...form, name: form.name.trim(),
        ...(!fixedList && { segment_type: 'dynamic', filter_criteria: { entity, match_type: matchType, rules: rules.map((rule) => cleaned(entity, rule)) } }),
      };
      if (id) await ApiService.updateSegment(id, data);
      else await ApiService.createSegment(data);
      navigate('/segments');
    } catch (err) {
      logApiError('Failed to save segment:', err);
      setError(apiErrorMessage(err, 'The segment could not be saved. Please try again.'));
      setSaving(false);
    }
  };

  const header = (actions?: React.ReactNode) => (
    <PageHeader
      title={id ? 'Edit segment' : 'New segment'} breadcrumbs={[{ label: 'Segments', to: '/segments' }]} actions={actions}
      subtitle={fixedList ? 'A fixed list of contacts.' : 'Contacts that match your rules. New contacts join by themselves.'}
    />
  );
  if (loadError) {
    return <Box>{header()}<Alert severity="error" action={<Button color="inherit" size="small" onClick={load}>Try again</Button>}>{loadError}</Alert></Box>;
  }
  if (loading) return <Box aria-busy="true"><Skeleton width="40%" height={48} /><Skeleton variant="rounded" height={260} sx={{ mt: 3 }} /></Box>;

  return (
    <Box>
      {header(<>
        <Button component={RouterLink} to="/segments" disabled={saving}>Cancel</Button>
        <Button variant="contained" onClick={save} disabled={saving}>{saving ? 'Saving…' : 'Save'}</Button>
      </>)}
      {error && <Alert severity="error" sx={{ mb: 2 }}>{error}</Alert>}
      <Box sx={{ display: 'grid', gap: 3, alignItems: 'start', gridTemplateColumns: { xs: 'minmax(0, 1fr)', md: 'minmax(0, 7fr) minmax(0, 4fr)' } }}>
        <Stack spacing={3}>
          <SectionCard title="Details">
            <Stack spacing={2.5}>
              <TextField
                label="Name" required fullWidth value={form.name} error={checked && !form.name.trim()} helperText={checked && !form.name.trim() ? 'Enter a name.' : undefined}
                onChange={(e) => setForm({ ...form, name: e.target.value })}
              />
              <TextField label="Description" fullWidth multiline minRows={2} value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} />
              <Stack direction={{ xs: 'column', sm: 'row' }} spacing={2.5}>
                <TextField select label="Status" fullWidth value={form.status} onChange={(e) => setForm({ ...form, status: e.target.value as CustomerSegment['status'] })}>
                  {AUTOMATION_STATUSES.map((s) => <MenuItem key={s.value} value={s.value}>{s.label}</MenuItem>)}
                </TextField>
                <TextField label="Tags" fullWidth value={form.tags} helperText="Separate them with commas." onChange={(e) => setForm({ ...form, tags: e.target.value })} />
              </Stack>
            </Stack>
          </SectionCard>

          {!fixedList && (
            <SectionCard title="Rules">
              <Stack spacing={2.5}>
                <FormControl>
                  <FormLabel id="look-at">Look at</FormLabel>
                  <RadioGroup row aria-labelledby="look-at" value={entity} onChange={(e) => { setEntity(e.target.value as typeof entity); setRules([NEW_RULE]); }}>
                    <FormControlLabel value="contact" control={<Radio />} label="Contacts" />
                    <FormControlLabel value="company" control={<Radio />} label="Companies, with all their contacts" />
                  </RadioGroup>
                </FormControl>
                <FormControl>
                  <FormLabel id="must-match">Must match</FormLabel>
                  <RadioGroup row aria-labelledby="must-match" value={matchType} onChange={(e) => setMatchType(e.target.value as typeof matchType)}>
                    <FormControlLabel value="all" control={<Radio />} label="All rules" />
                    <FormControlLabel value="any" control={<Radio />} label="At least one rule" />
                  </RadioGroup>
                </FormControl>
                {rules.map((rule, index) => (
                  <Box key={index} role="group" aria-label={`Rule ${index + 1}`} sx={{ display: 'flex', gap: 1, alignItems: 'flex-start' }}>
                    <Box sx={{ flex: 1, minWidth: 0, display: 'grid', gap: 1.5, gridTemplateColumns: { xs: 'minmax(0, 1fr)', sm: '4fr 3fr 4fr' } }}>
                      <TextField
                        select label="Field" fullWidth value={rule.field} error={checked && !rule.field} helperText={checked && !rule.field ? 'Choose a field.' : undefined}
                        onChange={(e) => chooseField(index, e.target.value)}
                      >
                        {FIELDS[entity].map((f) => <MenuItem key={f.value} value={f.value}>{f.label}</MenuItem>)}
                      </TextField>
                      <TextField select label="Rule" fullWidth value={rule.operator} onChange={(e) => changeRule(index, { operator: e.target.value as SegmentFilterRule['operator'] })}>
                        {OPERATORS.filter((o) => !isYesNo(entity, rule.field) || o.value === 'equals').map((o) => <MenuItem key={o.value} value={o.value}>{o.label}</MenuItem>)}
                      </TextField>
                      {isYesNo(entity, rule.field) ? (
                        <TextField select label="Value" fullWidth value={String(rule.value)} onChange={(e) => changeRule(index, { value: e.target.value })}>
                          <MenuItem value="true">Yes</MenuItem>
                          <MenuItem value="false">No</MenuItem>
                        </TextField>
                      ) : needsValue(rule) && (
                        <TextField
                          label="Value" fullWidth value={rule.value} error={checked && Boolean(rule.field) && !complete(rule)}
                          helperText={checked && rule.field && !complete(rule) ? 'Enter a value.' : undefined} onChange={(e) => changeRule(index, { value: e.target.value })}
                        />
                      )}
                    </Box>
                    <Tooltip title="Remove rule">
                      <span><IconButton size="small" aria-label={`Remove rule ${index + 1}`} disabled={rules.length === 1} onClick={() => setRules(rules.filter((_, i) => i !== index))}><DeleteOutlined fontSize="small" /></IconButton></span>
                    </Tooltip>
                  </Box>
                ))}
                <Box><Button startIcon={<Add />} onClick={() => setRules([...rules, NEW_RULE])}>Add Rule</Button></Box>
              </Stack>
            </SectionCard>
          )}
        </Stack>

        <SectionCard title={fixedList ? 'Members' : 'Members now'}>
          {membersError ? <Alert severity="error">{membersError}</Alert> : counting && !members ? <Skeleton width="50%" /> : !members ? (
            <Typography variant="body2" color="text.secondary">Fill in the rules to see who matches.</Typography>
          ) : (
            <Box sx={{ opacity: counting ? 0.6 : 1 }}>
              <Typography role="status" sx={{ fontSize: '1.5rem', fontWeight: 600 }}>{members.count.toLocaleString('en-US')} contact{members.count === 1 ? '' : 's'}</Typography>
              {members.count > members.some.length && members.some.length > 0 && <Typography variant="body2" color="text.secondary">The first {members.some.length}:</Typography>}
              {members.some.length > 0 && <Divider sx={{ my: 1 }} />}
              <List dense disablePadding sx={{ maxHeight: 420, overflowY: 'auto' }}>
                {members.some.map((contact) => (
                  <ListItem key={contact.id} disableGutters>
                    <ListItemText
                      primary={contact.name} secondary={[contact.company_name, contact.email || 'No email address'].filter(Boolean).join(', ')}
                      primaryTypographyProps={{ sx: { fontWeight: 500, overflowWrap: 'anywhere' } }} secondaryTypographyProps={{ sx: { overflowWrap: 'anywhere' } }}
                    />
                  </ListItem>
                ))}
              </List>
            </Box>
          )}
        </SectionCard>
      </Box>
    </Box>
  );
};

export default SegmentForm;
