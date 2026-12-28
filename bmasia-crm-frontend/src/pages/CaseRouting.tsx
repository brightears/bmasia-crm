import React, { useCallback, useEffect, useState } from 'react';
import {
  Alert, Autocomplete, Box, Button, Chip, Dialog, DialogActions, DialogContent, DialogTitle, FormControl, FormControlLabel, IconButton,
  InputLabel, MenuItem, Select, Skeleton, Snackbar, Switch, Table, TableBody, TableCell, TableContainer, TableHead, TableRow, TextField,
  Typography,
} from '@mui/material';
import { Add, AltRouteOutlined, DeleteOutline, EditOutlined } from '@mui/icons-material';
import { EmptyState, PageHeader, SectionCard } from '../components/ui';
import ApiService from '../services/api';
import { formatDate, visuallyHidden } from '../theme';
import { CaseQuietDay, CaseRoutingRule, CaseRoutingStatus, User } from '../types';
import { apiErrorMessage, logApiError } from '../utils/logApiError';
import { peopleOptions } from '../utils/people';

const TEAMS = [['Sales', 'Sales'], ['Finance', 'Finance'], ['Tech', 'Tech support'], ['Music', 'Music design'], ['Admin', 'Admin']];
type RuleForm = Omit<CaseRoutingRule, 'id' | 'topic_label' | 'agent_name' | 'person_name'> & Partial<CaseRoutingRule>;
const emptyRule: RuleForm = { name: '', topic: '', company: null, company_name: null, agent: null, person: null, team: '', tell_person: true, is_active: true, note: '' };

const hideBelowMd = { display: { xs: 'none', md: 'table-cell' } };

const CaseRouting: React.FC = () => {
  const [status, setStatus] = useState<CaseRoutingStatus | null>(null);
  const [rules, setRules] = useState<CaseRoutingRule[]>([]);
  const [days, setDays] = useState<CaseQuietDay[]>([]);
  const [users, setUsers] = useState<User[]>([]);
  const [companies, setCompanies] = useState<{ id: string; name: string }[]>([]);
  const [loading, setLoading] = useState(true);
  const [loaded, setLoaded] = useState(false);
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');
  const [form, setForm] = useState<RuleForm | null>(null);
  const [formError, setFormError] = useState('');
  const [saving, setSaving] = useState(false);
  const [day, setDay] = useState({ date: '', name: '' });

  const load = useCallback(async () => {
    try {
      const [nextStatus, nextRules, nextDays] = await Promise.all([
        ApiService.getCaseRoutingStatus(), ApiService.getCaseRoutingRules(), ApiService.getCaseQuietDays(),
      ]);
      setStatus(nextStatus);
      setRules(nextRules);
      setDays(nextDays);
      setLoaded(true);
      setError('');
    } catch (err) {
      logApiError('Failed to load case routing:', err);
      setLoaded(false); // what is on screen may be old, so nothing is changed from it
      setError(apiErrorMessage(err, 'Case routing could not be loaded.'));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
    ApiService.getUsers({ page_size: 1000 }).then((r) => setUsers(r.results || [])).catch((err) => logApiError('Failed to load users:', err));
    ApiService.getCompaniesSimple().then((list: any) => setCompanies(list || [])).catch((err) => logApiError('Failed to load companies:', err));
  }, [load]);

  const change = (fields: Partial<RuleForm>) => setForm((current) => current && { ...current, ...fields });
  const openForm = (rule: RuleForm) => { setFormError(''); setForm(rule); };

  const save = async () => {
    if (!form) return;
    setSaving(true);
    setFormError('');
    try {
      const { name, topic, company, agent, person, team, tell_person, is_active, note } = form;
      await ApiService.saveCaseRoutingRule(form.id || null, { name: name.trim(), topic, company, agent, person, team, tell_person, is_active, note });
      setForm(null);
      setMessage('Rule saved');
      await load();
    } catch (err) {
      logApiError('Failed to save the rule:', err);
      setFormError(apiErrorMessage(err, 'The rule could not be saved.'));
    } finally {
      setSaving(false);
    }
  };

  const changeDays = async (action: () => Promise<unknown>, done: string) => {
    try {
      await action();
      setDay({ date: '', name: '' });
      setMessage(done);
      await load();
    } catch (err) {
      logApiError('Failed to change the quiet days:', err);
      setError(apiErrorMessage(err, 'The quiet days could not be changed.'));
    }
  };

  const account = (label: string, key: 'agent' | 'person', help: string, options: { value: string; label: string }[]) => form && (
    <FormControl fullWidth>
      <InputLabel id={`rule-${key}`} shrink>{label}</InputLabel>
      <Select labelId={`rule-${key}`} label={label} displayEmpty notched value={form[key] || ''} onChange={(e) => change({ [key]: e.target.value || null })}>
        <MenuItem value="">None</MenuItem>
        {options.map((option) => <MenuItem key={option.value} value={option.value}>{option.label}</MenuItem>)}
      </Select>
      <Typography variant="caption" color="text.secondary" sx={{ mt: 0.5 }}>{help}</Typography>
    </FormControl>
  );

  const agents = status?.agents || [];
  const agentOptions = form?.agent && !agents.some((option) => option.value === form.agent)
    ? [{ value: form.agent, label: form.agent_name || 'Current agent' }, ...agents]
    : agents;

  return (
    <Box>
      <PageHeader
        title="Case routing"
        subtitle="Who gets a case when an agent or the CRM finds something. A rule for a company comes before a rule for a topic."
        actions={loaded ? <Button variant="contained" startIcon={<Add />} onClick={() => openForm(emptyRule)}>Add rule</Button> : undefined}
      />
      {error && <Alert severity="error" sx={{ mb: 2 }} action={<Button color="inherit" size="small" onClick={load}>Try again</Button>}>{error}</Alert>}
      {status && (
        <Alert severity="info" sx={{ mb: 2 }}>
          Opening cases is switched {status.routing_enabled ? 'on' : 'off'}. Emails to people are switched {status.notifications_enabled ? 'on' : 'off'}.
        </Alert>
      )}
      {status && status.problems.length > 0 && (
        <Alert severity="warning" sx={{ mb: 2 }}>
          <Box component="ul" sx={{ m: 0, pl: 2 }}>{status.problems.map((problem) => <li key={problem}>{problem}</li>)}</Box>
        </Alert>
      )}

      {(loading || loaded) && <Box sx={{ display: 'grid', gap: 2.5 }}>
        <SectionCard title="Rules" disablePadding>
          <TableContainer sx={{ borderRadius: 0 }}>
            <Table aria-label="Routing rules">
              <TableHead>
                <TableRow>
                  <TableCell>Rule</TableCell>
                  <TableCell>Agent</TableCell>
                  <TableCell>Person</TableCell>
                  <TableCell sx={hideBelowMd}>Email to the person</TableCell>
                  <TableCell align="right"><Box component="span" sx={visuallyHidden}>Actions</Box></TableCell>
                </TableRow>
              </TableHead>
              <TableBody>
                {loading ? [0, 1, 2].map((i) => (
                  <TableRow key={i}><TableCell colSpan={5}><Skeleton width={`${70 - i * 10}%`} /></TableCell></TableRow>
                )) : rules.length === 0 ? (
                  <TableRow><TableCell colSpan={5}>
                    <EmptyState icon={<AltRouteOutlined />} title="No rules yet" description="Start with the rule for unclear cases: it names the person who gets everything no other rule covers." />
                  </TableCell></TableRow>
                ) : rules.map((rule) => (
                  <TableRow key={rule.id} hover>
                    <TableCell>
                      <Typography sx={{ fontWeight: 600, fontSize: '0.875rem' }}>{rule.name}{!rule.is_active && <Chip size="small" label="Off" sx={{ ml: 1 }} />}</Typography>
                      <Typography variant="body2" color="text.secondary">
                        {rule.company_name ? `${rule.company_name} and the companies below it · ` : ''}{rule.topic ? rule.topic_label : 'All topics'}
                      </Typography>
                    </TableCell>
                    <TableCell>{rule.agent_name || '—'}</TableCell>
                    <TableCell>{rule.person_name || '—'}</TableCell>
                    <TableCell sx={hideBelowMd}>{!rule.person ? '—' : rule.tell_person || !rule.agent ? 'When a case is opened' : 'When it is urgent or the agent does not answer'}</TableCell>
                    <TableCell align="right">
                      <IconButton size="small" aria-label={`Edit ${rule.name}`} onClick={() => openForm(rule)}><EditOutlined fontSize="small" /></IconButton>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </TableContainer>
        </SectionCard>

        <SectionCard title="Quiet days" subtitle="On these days, and on Saturdays and Sundays, only urgent cases are emailed.">
          {days.map((item) => (
            <Box key={item.id} sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
              <Typography variant="body2" sx={{ flex: 1 }}>{formatDate(item.date)}{item.name && ` · ${item.name}`}</Typography>
              <IconButton size="small" aria-label={`Remove ${formatDate(item.date)}`} onClick={() => changeDays(() => ApiService.deleteCaseQuietDay(item.id), 'Quiet day removed')}><DeleteOutline fontSize="small" /></IconButton>
            </Box>
          ))}
          <Box sx={{ display: 'flex', flexWrap: 'wrap', gap: 1.5, mt: days.length ? 2 : 0 }}>
            <TextField label="Date" type="date" size="small" sx={{ colorScheme: (theme) => theme.palette.mode }} value={day.date} onChange={(e) => setDay({ ...day, date: e.target.value })} InputLabelProps={{ shrink: true }} />
            <TextField label="Name" size="small" value={day.name} onChange={(e) => setDay({ ...day, name: e.target.value })} />
            <Button variant="outlined" disabled={!day.date} onClick={() => changeDays(() => ApiService.addCaseQuietDay(day), 'Quiet day added')}>Add day</Button>
          </Box>
        </SectionCard>
      </Box>}

      <Dialog open={Boolean(form)} onClose={(_, reason) => { if (reason !== 'backdropClick') setForm(null); }} maxWidth="sm" fullWidth aria-labelledby="rule-dialog">
        <DialogTitle id="rule-dialog">{form?.id ? 'Edit rule' : 'Add rule'}</DialogTitle>
        {form && (
          <DialogContent>
            <Box sx={{ display: 'grid', gap: 2, mt: 1 }}>
              <TextField label="Name" required value={form.name} onChange={(e) => change({ name: e.target.value })} fullWidth />
              <FormControl fullWidth>
                <InputLabel id="rule-topic" shrink>Topic</InputLabel>
                <Select labelId="rule-topic" label="Topic" displayEmpty notched value={form.topic} onChange={(e) => change({ topic: e.target.value })}>
                  <MenuItem value="">All topics (for a company)</MenuItem>
                  {(status?.topics || []).map((topic) => <MenuItem key={topic.value} value={topic.value}>{topic.label}</MenuItem>)}
                </Select>
              </FormControl>
              <Autocomplete
                options={companies} getOptionLabel={(option) => option.name} isOptionEqualToValue={(a, b) => a.id === b.id}
                value={form.company ? { id: form.company, name: form.company_name || 'Chosen company' } : null}
                onChange={(_, value) => change({ company: value?.id || null, company_name: value?.name || null })}
                renderOption={(props, option) => <li {...props} key={option.id}>{option.name}</li>}
                renderInput={(params) => <TextField {...params} label="Company" helperText="Leave empty for a rule about a topic. Also covers the companies below it in the group." />}
              />
              {account('Agent', 'agent', 'Fetches the case itself and gets no email.', agentOptions)}
              {account('Person', 'person', 'Gets the case, or stands behind the agent.', peopleOptions(users, form.person, form.person_name))}
              <FormControl fullWidth>
                <InputLabel id="rule-team" shrink>Team on the ticket</InputLabel>
                <Select labelId="rule-team" label="Team on the ticket" displayEmpty notched value={form.team} onChange={(e) => change({ team: e.target.value })}>
                  <MenuItem value="">{form.company ? 'Same as the holder’s role' : 'Same as the case’s topic'}</MenuItem>
                  {TEAMS.map(([value, label]) => <MenuItem key={value} value={value}>{label}</MenuItem>)}
                </Select>
              </FormControl>
              <FormControlLabel control={<Switch checked={form.tell_person} onChange={(e) => change({ tell_person: e.target.checked })} />} label="Email the person about every new case, also when an agent works on it. If off, only urgent and unanswered ones." />
              <FormControlLabel control={<Switch checked={form.is_active} onChange={(e) => change({ is_active: e.target.checked })} />} label="Rule is on" />
            </Box>
            {formError && <Alert severity="error" sx={{ mt: 2 }}>{formError}</Alert>}
          </DialogContent>
        )}
        <DialogActions>
          <Button onClick={() => setForm(null)}>Cancel</Button>
          <Button variant="contained" onClick={save} disabled={saving || !form?.name.trim()}>{saving ? 'Saving…' : 'Save'}</Button>
        </DialogActions>
      </Dialog>
      <Snackbar open={Boolean(message)} autoHideDuration={4000} onClose={() => setMessage('')} message={message} />
    </Box>
  );
};

export default CaseRouting;
