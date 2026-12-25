import React, { useState, useEffect } from 'react';
import {
  Alert, Autocomplete, Box, Button, CircularProgress, FormControl, FormHelperText, GridLegacy as Grid, InputLabel, MenuItem, Select,
  TextField, Typography,
} from '@mui/material';
import { addDays } from 'date-fns';
import { DateTimePicker } from '@mui/x-date-pickers/DateTimePicker';
import { LocalizationProvider } from '@mui/x-date-pickers/LocalizationProvider';
import { AdapterDateFns } from '@mui/x-date-pickers/AdapterDateFns';
import { useNavigate, useParams, useSearchParams } from 'react-router-dom';
import CompanyRecordSelect from '../components/CompanyRecordSelect';
import RichTextEditor from '../components/RichTextEditor';
import { PageHeader, SectionCard } from '../components/ui';
import ApiService from '../services/api';
import { Company, Ticket, User } from '../types';
import { apiErrorMessage, logApiError } from '../utils/logApiError';
import { peopleOptions } from '../utils/people';
import { TICKET_CATEGORIES, TICKET_PRIORITIES } from '../utils/tickets';

const TicketForm: React.FC = () => {
  const navigate = useNavigate();
  const { id } = useParams<{ id: string }>();
  const [searchParams] = useSearchParams();
  const isEditMode = Boolean(id);

  // Form state
  const [company, setCompany] = useState('');
  const [contact, setContact] = useState<string | null>(null);
  const [subject, setSubject] = useState('');
  const [description, setDescription] = useState('');
  const [priority, setPriority] = useState<Ticket['priority']>('medium');
  const [category, setCategory] = useState<Ticket['category']>('general');
  const [assignedTo, setAssignedTo] = useState<string | null>(null);
  const [dueDate, setDueDate] = useState<Date | null>(addDays(new Date(), 3));
  const [tags, setTags] = useState('');
  const [zone, setZone] = useState<string | null>(null);

  /** The ticket as stored, when editing. */
  const [stored, setStored] = useState<Ticket | null>(null);

  // Data state
  const [companies, setCompanies] = useState<Company[]>([]);
  const [users, setUsers] = useState<User[]>([]);
  const [zones, setZones] = useState<any[]>([]);
  const selectedCompany = companies.find(c => c.id === company) || null;

  // UI state
  const [loading, setLoading] = useState(false);
  const [initialLoading, setInitialLoading] = useState(isEditMode);
  const [error, setError] = useState('');
  const [validationErrors, setValidationErrors] = useState<Record<string, string>>({});

  // Load companies
  useEffect(() => {
    loadCompanies();
  }, []);

  // Load users
  useEffect(() => {
    loadUsers();
  }, []);

  // Load zones when company changes
  useEffect(() => {
    if (company) {
      loadZones(company);
    } else {
      setZones([]);
      setZone(null);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [company]);

  // Load existing ticket in edit mode
  useEffect(() => {
    if (isEditMode && id) {
      loadTicket();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id, isEditMode]);

  const loadCompanies = async () => {
    try {
      const companiesData = await ApiService.getCompaniesSimple();
      setCompanies(companiesData as any[]);

      // Auto-select company from query param (e.g., /tickets/new?company=uuid)
      const preselectedCompanyId = searchParams.get('company');
      if (preselectedCompanyId && !isEditMode) {
        const found = companiesData.find((c: any) => c.id === preselectedCompanyId);
        if (found) {
          setCompany(found.id);
        }
      }
    } catch (err: any) {
      logApiError('Failed to load companies:', err);
      setError('Failed to load companies');
    }
  };

  const loadUsers = async () => {
    try {
      const response = await ApiService.getUsers({ page_size: 1000 });
      setUsers(response.results);
    } catch (err: any) {
      logApiError('Failed to load users:', err);
      setError('Failed to load users');
    }
  };

  const loadZones = async (companyId: string) => {
    try {
      const response = await ApiService.getZones({ company: companyId, page_size: 200 });
      setZones(response.results || []);

      // Auto-select zone from query param (e.g., /tickets/new?company=uuid&zone=uuid)
      const preselectedZoneId = searchParams.get('zone');
      if (preselectedZoneId && !isEditMode && !zone) {
        const found = (response.results || []).find((z: any) => z.id === preselectedZoneId);
        if (found) {
          setZone(found.id);
        }
      }
    } catch (err: any) {
      logApiError('Failed to load zones:', err);
    }
  };

  const loadTicket = async () => {
    try {
      setInitialLoading(true);
      const ticket: Ticket = await ApiService.getTicket(id!);

      setStored(ticket);
      setCompany(ticket.company);
      setContact(ticket.contact);
      setSubject(ticket.subject);
      setDescription(ticket.description);
      setPriority(ticket.priority);
      setCategory(ticket.category);
      setAssignedTo(ticket.assigned_to);
      setDueDate(ticket.due_date ? new Date(ticket.due_date) : null);
      setTags(ticket.tags || '');
      setZone(ticket.zone || null);
    } catch (err: any) {
      logApiError('Failed to load ticket:', err);
      setError('This ticket could not be opened. It may have been deleted.');
    } finally {
      setInitialLoading(false);
    }
  };

  const validate = (): boolean => {
    const errors: Record<string, string> = {};

    if (!company.trim()) {
      errors.company = 'Company is required';
    }

    if (!subject.trim()) {
      errors.subject = 'Subject is required';
    } else if (subject.length > 200) {
      errors.subject = 'Subject must be 200 characters or less';
    }

    // A screenshot on its own is a description too.
    const strippedDesc = /<img/i.test(description) ? 'image' : description.replace(/<[^>]*>/g, '').trim();
    if (!strippedDesc) {
      errors.description = 'Description is required';
    }

    if (!priority) {
      errors.priority = 'Priority is required';
    }

    if (!category) {
      errors.category = 'Category is required';
    }

    setValidationErrors(errors);
    return Object.keys(errors).length === 0;
  };

  const handleSubmit = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!validate()) {
      return;
    }

    try {
      setLoading(true);
      setError('');

      // Prepare data for submission
      const submitData = {
        company,
        contact: contact || null,
        subject,
        description,
        priority,
        category,
        assigned_to: assignedTo || null,
        due_date: dueDate && !Number.isNaN(dueDate.getTime()) ? dueDate.toISOString() : null,
        tags,
        zone: zone || null,
      };

      if (isEditMode && id) {
        // Update existing ticket
        await ApiService.updateTicket(id, submitData);
        navigate(`/tickets/${id}`, { replace: true });
      } else {
        // Create new ticket
        const response = await ApiService.createTicket(submitData);
        navigate(`/tickets/${response.id}`, { replace: true });
      }
    } catch (err: any) {
      logApiError('Failed to save ticket:', err);
      setError(apiErrorMessage(err, 'The ticket could not be saved.'));
      setLoading(false);
    }
  };

  const handleCancel = () => {
    navigate(isEditMode ? `/tickets/${id}` : '/tickets');
  };

  const handleCompanyChange = (_: any, value: Company | null) => {
    setCompany(value?.id || '');
    setContact(null); // Reset contact when company changes
    setZone(null); // Reset zone when company changes
  };

  if (initialLoading) {
    return (
      <Box display="flex" justifyContent="center" alignItems="center" minHeight="400px"><CircularProgress /></Box>
    );
  }
  if (isEditMode && !stored) {
    return <Alert severity="error" action={<Button color="inherit" onClick={() => navigate('/tickets')}>Back to tickets</Button>}>{error}</Alert>;
  }

  const listed = zones.some((z) => z.id === zone);

  return (
    <Box component="form" onSubmit={handleSubmit} noValidate>
      <PageHeader
        breadcrumbs={[
          { label: 'Tickets', to: '/tickets' },
          ...(stored ? [{ label: stored.ticket_number, to: `/tickets/${stored.id}` }] : []),
          { label: stored ? 'Edit' : 'New ticket' },
        ]}
        title={stored ? `Edit ${stored.ticket_number}` : 'New Ticket'}
        subtitle={stored ? stored.subject : 'Record a problem or question from a client.'}
      />

      {error && <Alert severity="error" onClose={() => setError('')} sx={{ mb: 2 }}>{error}</Alert>}

      <SectionCard sx={{ maxWidth: 960 }}>
        <Grid container spacing={2}>
          <Grid item xs={12} sm={6}>
            <Autocomplete
              options={companies}
              value={selectedCompany}
              onChange={handleCompanyChange}
              getOptionLabel={(option) => `${option.name}${option.country ? ` (${option.country})` : ''}`}
              renderOption={(props, option) => <li {...props} key={option.id}>{option.name}{option.country ? ` (${option.country})` : ''}</li>}
              renderInput={(params) => (
                <TextField {...params} label="Company" required error={Boolean(validationErrors.company)} helperText={validationErrors.company} />
              )}
              disabled={loading}
            />
          </Grid>
          <Grid item xs={12} sm={6}>
            <CompanyRecordSelect
              kind="contacts"
              label="Contact"
              companyId={company}
              value={contact}
              valueName={stored?.contact_name}
              getLabel={(option) => `${option.name} (${option.email})`}
              onChange={setContact}
              disabled={loading}
              helperText={company ? undefined : 'Select a company first'}
            />
          </Grid>
          <Grid item xs={12}>
            <TextField
              fullWidth required label="Subject" value={subject} onChange={(e) => setSubject(e.target.value)} disabled={loading}
              error={Boolean(validationErrors.subject)} helperText={validationErrors.subject || (subject.length > 150 ? `${subject.length} of 200 characters` : undefined)}
              inputProps={{ maxLength: 200 }}
            />
          </Grid>
          <Grid item xs={12}>
            <RichTextEditor
              label="Description" required value={description} onChange={setDescription} disabled={loading} error={validationErrors.description}
              placeholder="What happened, since when, and in which zone? You can paste screenshots."
            />
          </Grid>
          <Grid item xs={12} sm={6}>
            <FormControl fullWidth required disabled={loading}>
              <InputLabel id="ticket-priority">Priority</InputLabel>
              <Select labelId="ticket-priority" label="Priority" value={priority} onChange={(e) => setPriority(e.target.value as Ticket['priority'])}>
                {TICKET_PRIORITIES.map((option) => <MenuItem key={option.value} value={option.value}>{option.label}</MenuItem>)}
              </Select>
            </FormControl>
          </Grid>
          <Grid item xs={12} sm={6}>
            <FormControl fullWidth required disabled={loading}>
              <InputLabel id="ticket-category">Category</InputLabel>
              <Select
                labelId="ticket-category" label="Category" value={category} onChange={(e) => setCategory(e.target.value as Ticket['category'])}
                renderValue={(value) => TICKET_CATEGORIES.find((option) => option.value === value)?.label || value}
              >
                {TICKET_CATEGORIES.map((option) => (
                  <MenuItem key={option.value} value={option.value}>
                    <Box>
                      <Typography variant="body1">{option.label}</Typography>
                      <Typography variant="caption" color="text.secondary">{option.description}</Typography>
                    </Box>
                  </MenuItem>
                ))}
              </Select>
            </FormControl>
          </Grid>
          <Grid item xs={12} sm={6}>
            <FormControl fullWidth disabled={!company || loading}>
              <InputLabel id="ticket-zone">Music zone</InputLabel>
              <Select labelId="ticket-zone" label="Music zone" value={zone || ''} onChange={(e) => setZone(e.target.value || null)}>
                <MenuItem value=""><em>None</em></MenuItem>
                {zone && !listed && <MenuItem value={zone}>{stored?.zone_name || 'Selected zone'}</MenuItem>}
                {zones.map((z: any) => (
                  <MenuItem key={z.id} value={z.id}>{z.name} · {z.platform === 'soundtrack' ? 'Soundtrack' : 'Beat Breeze'}</MenuItem>
                ))}
              </Select>
              {!company && <FormHelperText>Select a company first</FormHelperText>}
            </FormControl>
          </Grid>
          <Grid item xs={12} sm={6}>
            <FormControl fullWidth disabled={loading}>
              <InputLabel id="ticket-form-assignee">Assignee</InputLabel>
              <Select labelId="ticket-form-assignee" label="Assignee" value={assignedTo || ''} onChange={(e) => setAssignedTo(e.target.value || null)}>
                <MenuItem value=""><em>Unassigned</em></MenuItem>
                {peopleOptions(users, stored?.assigned_to, stored?.assigned_to_name).map((person) => (
                  <MenuItem key={person.value} value={person.value}>{person.label}</MenuItem>
                ))}
              </Select>
            </FormControl>
          </Grid>
          <Grid item xs={12} sm={6}>
            <LocalizationProvider dateAdapter={AdapterDateFns}>
              <DateTimePicker
                label="Due" ampm={false} format="d MMM yyyy HH:mm" value={dueDate} onChange={setDueDate} disabled={loading}
                slotProps={{ textField: { fullWidth: true }, field: { clearable: true } }}
              />
            </LocalizationProvider>
          </Grid>
          <Grid item xs={12} sm={6}>
            <TextField fullWidth label="Tags" value={tags} onChange={(e) => setTags(e.target.value)} helperText="Separate tags with commas" disabled={loading} />
          </Grid>
        </Grid>
        <Box sx={{ display: 'flex', justifyContent: 'flex-end', gap: 1, mt: 3 }}>
          <Button onClick={handleCancel} disabled={loading}>Cancel</Button>
          <Button type="submit" variant="contained" disabled={loading}>{loading ? 'Saving…' : stored ? 'Update Ticket' : 'Create Ticket'}</Button>
        </Box>
      </SectionCard>
    </Box>
  );
};

export default TicketForm;
