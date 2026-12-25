import React, { useState, useEffect } from 'react';
import {
  Alert, Autocomplete, Button, CircularProgress, Dialog, DialogActions, DialogContent, DialogTitle, FormControl, GridLegacy as Grid,
  InputLabel, MenuItem, Select, TextField,
} from '@mui/material';
import { DatePicker } from '@mui/x-date-pickers';
import { LocalizationProvider } from '@mui/x-date-pickers/LocalizationProvider';
import { AdapterDateFns } from '@mui/x-date-pickers/AdapterDateFns';
import {
  Task,
  User,
  Company,
} from '../types';
import CompanyRecordSelect from './CompanyRecordSelect';
import { apiErrorMessage, logApiError } from '../utils/logApiError';
import { useDiscardGuard } from '../hooks/useDiscardGuard';
import { TASK_PRIORITIES, TASK_STATUSES, TASK_TYPES } from '../utils/taskList';

interface TaskFormProps {
  open: boolean;
  onClose: () => void;
  /** Rejects when the task was not saved; the form then stays open. */
  onSave: (task: Partial<Task>) => Promise<void>;
  task?: Task | null;
  mode: 'create' | 'edit';
  users: User[];
  companies: Company[];
}

const TaskForm: React.FC<TaskFormProps> = ({
  open,
  onClose,
  onSave,
  task,
  mode,
  users,
  companies,
}) => {
  const [formData, setFormData] = useState<Partial<Task>>({
    title: '',
    description: '',
    priority: 'Medium',
    status: 'To Do',
    task_type: 'Other',
    due_date: undefined,
    company: '',
    assigned_to: undefined,
    related_opportunity: undefined,
    related_contract: undefined,
    related_contact: undefined,
  });

  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const guard = useDiscardGuard(open, onClose);

  useEffect(() => {
    if (task) {
      setFormData({
        ...task,
        due_date: task.due_date || undefined,
      });
    } else {
      setFormData({
        title: '',
        description: '',
        priority: 'Medium',
        status: 'To Do',
        task_type: 'Other',
        due_date: undefined,
        company: '',
        assigned_to: undefined,
        related_opportunity: undefined,
        related_contract: undefined,
        related_contact: undefined,
      });
    }
    setError(null);
  }, [task, open]);

  const handleChange = (field: keyof Task, value: any) => {
    setFormData(prev => ({
      ...prev,
      [field]: value,
    }));
  };

  const handleCompanyChange = (company: string) => {
    setFormData(prev => (company === prev.company
      ? prev
      : { ...prev, company, related_opportunity: null, related_contract: null, related_contact: null }));
  };

  const handleSubmit = async (event: React.FormEvent) => {
    event.preventDefault();
    setLoading(true);
    setError(null);

    try {
      // Validation
      if (!formData.title?.trim()) {
        throw new Error('Title is required');
      }

      if (!formData.company) {
        throw new Error('Company is required');
      }

      // Prepare data for API
      const taskData = {
        ...formData,
        title: formData.title?.trim(),
        description: formData.description?.trim() || '',
        // null, because the API keeps the stored value when a field is left out
        due_date: formData.due_date || null,
        assigned_to: formData.assigned_to || null,
        related_opportunity: formData.related_opportunity || null,
        related_contract: formData.related_contract || null,
        related_contact: formData.related_contact || null,
      };

      await onSave(taskData);
      onClose();
    } catch (error: any) {
      logApiError('Error saving task:', error);
      setError(apiErrorMessage(error, error.response ? 'The task could not be saved.' : error.message || 'The task could not be saved.'));
    } finally {
      setLoading(false);
    }
  };

  const select = (label: string, field: 'priority' | 'status' | 'task_type', options: string[]) => (
    <FormControl fullWidth>
      <InputLabel id={`task-form-${field}`}>{label}</InputLabel>
      <Select
        labelId={`task-form-${field}`} label={label} value={formData[field] || ''} disabled={loading}
        onChange={(e) => handleChange(field, e.target.value)}
      >
        {options.map((option) => <MenuItem key={option} value={option}>{option}</MenuItem>)}
      </Select>
    </FormControl>
  );

  return (
    <LocalizationProvider dateAdapter={AdapterDateFns}>
      <Dialog
        open={open} onClose={(event, reason) => { if (!loading) guard.onDialogClose(event, reason); }} maxWidth="md" fullWidth aria-labelledby="task-form-title"
        PaperProps={{ component: 'form', onSubmit: handleSubmit }}
      >
        <DialogTitle id="task-form-title">{mode === 'create' ? 'New Task' : 'Edit Task'}</DialogTitle>

        <DialogContent dividers {...guard.contentProps}>
          {error && <Alert severity="error" sx={{ mb: 2 }}>{error}</Alert>}

          <Grid container spacing={2}>
            <Grid item xs={12}>
              <TextField
                required fullWidth label="Task Title" value={formData.title || ''} disabled={loading}
                onChange={(e) => handleChange('title', e.target.value)}
              />
            </Grid>
            <Grid item xs={12}>
              <TextField
                fullWidth multiline minRows={3} label="Description" value={formData.description || ''} disabled={loading}
                onChange={(e) => handleChange('description', e.target.value)}
              />
            </Grid>
            <Grid item xs={12} sm={6}>
              <Autocomplete
                options={companies} disabled={loading} disableClearable={Boolean(formData.company) as any}
                getOptionLabel={(company) => company.name}
                renderOption={(props, company) => <li {...props} key={company.id}>{company.name}</li>}
                value={companies.find((company) => company.id === formData.company) || null as any}
                onChange={(_, company: Company | null) => handleCompanyChange(company?.id || '')}
                renderInput={(params) => <TextField {...params} label="Company" required />}
              />
            </Grid>
            <Grid item xs={12} sm={6}>
              <FormControl fullWidth>
                <InputLabel id="task-form-assignee">Assignee</InputLabel>
                <Select
                  labelId="task-form-assignee" label="Assignee" value={formData.assigned_to || ''} disabled={loading}
                  onChange={(e) => handleChange('assigned_to', e.target.value)}
                >
                  <MenuItem value=""><em>Unassigned</em></MenuItem>
                  {formData.assigned_to && !users.some((user) => user.id === formData.assigned_to) && (
                    <MenuItem value={formData.assigned_to}>{formData.assigned_to_name || 'Current assignee'}</MenuItem>
                  )}
                  {users.map((user) => (
                    <MenuItem key={user.id} value={user.id}>{`${user.first_name} ${user.last_name}`.trim() || user.username}</MenuItem>
                  ))}
                </Select>
              </FormControl>
            </Grid>
            <Grid item xs={12} sm={6}>
              <DatePicker
                label="Due Date" format="d MMM yyyy" disabled={loading}
                value={formData.due_date ? new Date(formData.due_date) : null}
                onChange={(date) => handleChange('due_date', date && !Number.isNaN(date.getTime()) ? date.toISOString() : null)}
                slotProps={{ textField: { fullWidth: true }, field: { clearable: true } }}
              />
            </Grid>
            <Grid item xs={12} sm={6}>{select('Task Type', 'task_type', TASK_TYPES)}</Grid>
            <Grid item xs={12} sm={6}>{select('Priority', 'priority', TASK_PRIORITIES)}</Grid>
            <Grid item xs={12} sm={6}>{select('Status', 'status', TASK_STATUSES)}</Grid>

            <Grid item xs={12} sm={6}>
              <CompanyRecordSelect
                kind="opportunities"
                label="Related Opportunity"
                companyId={formData.company}
                value={formData.related_opportunity}
                valueName={formData.related_opportunity_name}
                getLabel={(opportunity) => opportunity.name}
                onChange={(id) => handleChange('related_opportunity', id)}
                disabled={loading}
              />
            </Grid>

            <Grid item xs={12} sm={6}>
              <CompanyRecordSelect
                kind="contracts"
                label="Related Contract"
                companyId={formData.company}
                value={formData.related_contract}
                valueName={formData.related_contract_number}
                getLabel={(contract) => contract.contract_number}
                onChange={(id) => handleChange('related_contract', id)}
                disabled={loading}
              />
            </Grid>

            <Grid item xs={12} sm={6}>
              <CompanyRecordSelect
                kind="contacts"
                label="Related Contact"
                companyId={formData.company}
                value={formData.related_contact}
                valueName={formData.related_contact_name}
                getLabel={(contact) => contact.name}
                onChange={(id) => handleChange('related_contact', id)}
                disabled={loading}
              />
            </Grid>
          </Grid>
        </DialogContent>

        <DialogActions>
          <Button onClick={guard.requestClose} disabled={loading}>
            Cancel
          </Button>
          <Button
            type="submit"
            variant="contained"
            disabled={loading || !formData.title?.trim() || !formData.company}
            startIcon={loading ? <CircularProgress size={16} /> : null}
          >
            {loading ? 'Saving…' : mode === 'create' ? 'Create Task' : 'Update Task'}
          </Button>
        </DialogActions>
      </Dialog>
      {guard.question}
    </LocalizationProvider>
  );
};

export default TaskForm;