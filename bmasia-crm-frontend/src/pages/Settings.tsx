import React, { useCallback, useEffect, useState } from 'react';
import {
  Alert, Box, Button, Dialog, DialogActions, DialogContent, DialogTitle, FormControl, IconButton, InputLabel, MenuItem,
  Select, Skeleton, Snackbar, Table, TableBody, TableCell, TableContainer, TableHead, TableRow, TextField, Typography,
} from '@mui/material';
import { Add, CalendarMonthOutlined, DeleteOutline, EditOutlined } from '@mui/icons-material';
import { ConfirmDialog, EmptyState, PageHeader, SectionCard } from '../components/ui';
import { formatDate, visuallyHidden } from '../theme';
import { SeasonalTriggerDate } from '../types';
import api from '../services/api';
import { apiErrorMessage, logApiError } from '../utils/logApiError';

const HOLIDAYS = [
  { value: 'auto_seasonal_cny', label: 'Chinese New Year', countries: 'Asia' },
  { value: 'auto_seasonal_ramadan', label: 'Ramadan', countries: 'Middle East' },
  { value: 'auto_seasonal_loy_krathong', label: 'Loy Krathong', countries: 'Thailand' },
  { value: 'auto_seasonal_diwali', label: 'Diwali', countries: 'India, Southeast Asia' },
  { value: 'auto_seasonal_mid_autumn', label: 'Mid-Autumn Festival', countries: 'China, Vietnam' },
  { value: 'auto_seasonal_eid_fitr', label: 'Eid al-Fitr', countries: 'Indonesia, Malaysia' },
];
const holidayOf = (type: string) => HOLIDAYS.find((h) => h.value === type) || { label: type, countries: '' };

const emptyForm = () => ({
  holiday_type: 'auto_seasonal_cny' as SeasonalTriggerDate['holiday_type'],
  year: String(new Date().getFullYear()),
  trigger_date: '',
  holiday_date: '',
  notes: '',
});

const hideBelowMd = { display: { xs: 'none', md: 'table-cell' } };

const Settings: React.FC = () => {
  const [dates, setDates] = useState<SeasonalTriggerDate[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');
  const [dialogOpen, setDialogOpen] = useState(false);
  const [editing, setEditing] = useState<SeasonalTriggerDate | null>(null);
  const [form, setForm] = useState(emptyForm);
  const [formError, setFormError] = useState('');
  const [saving, setSaving] = useState(false);
  const [toDelete, setToDelete] = useState<SeasonalTriggerDate | null>(null);

  const load = useCallback(async () => {
    try {
      setDates(await api.getSeasonalTriggerDates());
      setError('');
    } catch (err) {
      logApiError('Failed to load seasonal dates:', err);
      setError('The seasonal email dates could not be loaded.');
    } finally {
      setLoading(false);
    }
  }, []);
  useEffect(() => { load(); }, [load]);

  const openForm = (date: SeasonalTriggerDate | null) => {
    setEditing(date);
    setForm(date
      ? { holiday_type: date.holiday_type, year: String(date.year), trigger_date: date.trigger_date, holiday_date: date.holiday_date, notes: date.notes || '' }
      : emptyForm());
    setFormError('');
    setDialogOpen(true);
  };

  const setHolidayDate = (value: string) => setForm((f) => ({ ...f, holiday_date: value, ...(/^20\d\d-/.test(value) && { year: value.slice(0, 4) }) }));

  const save = async () => {
    if (form.trigger_date > form.holiday_date) {
      setFormError('The send date is after the holiday.');
      return;
    }
    setSaving(true);
    setFormError('');
    try {
      const data = { ...form, year: Number(form.year) };
      if (editing) await api.updateSeasonalTriggerDate(editing.id, data);
      else await api.createSeasonalTriggerDate(data);
      setDialogOpen(false);
      setMessage(editing ? 'Holiday date saved' : 'Holiday date added');
      load();
    } catch (err) {
      logApiError('Failed to save seasonal date:', err);
      const reason = apiErrorMessage(err, 'The holiday date could not be saved.');
      setFormError(reason.includes('unique set') ? `${holidayOf(form.holiday_type).label} ${form.year} is already in the list. Edit that line instead.` : reason);
    } finally {
      setSaving(false);
    }
  };

  return (
    <Box>
      <PageHeader
        title="Settings"
        subtitle="Dates used across the CRM."
        actions={<Button variant="contained" startIcon={<Add />} onClick={() => openForm(null)}>Add Date</Button>}
      />
      {error && <Alert severity="error" sx={{ mb: 2 }} action={<Button color="inherit" size="small" onClick={load}>Try again</Button>}>{error}</Alert>}

      <SectionCard
        title="Seasonal email dates"
        subtitle="Holidays that fall on a different date each year. The email is planned for the send date, usually two weeks before the holiday."
        disablePadding
      >
        <TableContainer sx={{ borderRadius: 0 }}>
          <Table aria-label="Seasonal email dates">
            <TableHead>
              <TableRow>
                <TableCell>Holiday</TableCell>
                <TableCell>Send date</TableCell>
                <TableCell sx={hideBelowMd}>Holiday date</TableCell>
                <TableCell sx={hideBelowMd}>Notes</TableCell>
                <TableCell align="right"><Box component="span" sx={visuallyHidden}>Actions</Box></TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {loading ? [0, 1, 2].map((i) => (
                <TableRow key={i}><TableCell colSpan={5}><Skeleton width={`${70 - i * 10}%`} /></TableCell></TableRow>
              )) : dates.length === 0 ? (
                <TableRow><TableCell colSpan={5}>
                  <EmptyState icon={<CalendarMonthOutlined />} title="No holiday dates yet" description="Add the dates of Chinese New Year, Ramadan and Loy Krathong for the coming year." />
                </TableCell></TableRow>
              ) : dates.map((date) => {
                const holiday = holidayOf(date.holiday_type);
                const name = `${holiday.label} ${date.year}`;
                return (
                  <TableRow key={date.id} hover>
                    <TableCell>
                      <Typography sx={{ fontWeight: 600, fontSize: '0.875rem' }}>{name}</Typography>
                      <Typography variant="body2" color="text.secondary">{holiday.countries}</Typography>
                    </TableCell>
                    <TableCell>{formatDate(date.trigger_date)}</TableCell>
                    <TableCell sx={hideBelowMd}>{formatDate(date.holiday_date)}</TableCell>
                    <TableCell sx={{ ...hideBelowMd, color: 'text.secondary', overflowWrap: 'anywhere' }}>{date.notes || '—'}</TableCell>
                    <TableCell align="right" sx={{ whiteSpace: 'nowrap' }}>
                      <IconButton size="small" aria-label={`Edit ${name}`} onClick={() => openForm(date)}><EditOutlined fontSize="small" /></IconButton>
                      <IconButton size="small" aria-label={`Delete ${name}`} onClick={() => setToDelete(date)}><DeleteOutline fontSize="small" /></IconButton>
                    </TableCell>
                  </TableRow>
                );
              })}
            </TableBody>
          </Table>
        </TableContainer>
      </SectionCard>

      <Dialog open={dialogOpen} onClose={(_, reason) => { if (reason !== 'backdropClick') setDialogOpen(false); }} maxWidth="sm" fullWidth aria-labelledby="holiday-dialog">
        <DialogTitle id="holiday-dialog">{editing ? 'Edit holiday date' : 'Add holiday date'}</DialogTitle>
        <DialogContent>
          <Box sx={{ display: 'grid', gridTemplateColumns: { xs: '1fr', sm: '1fr 1fr' }, gap: 2, mt: 1 }}>
            <FormControl fullWidth>
              <InputLabel id="holiday">Holiday</InputLabel>
              <Select labelId="holiday" label="Holiday" value={form.holiday_type} onChange={(e) => setForm({ ...form, holiday_type: e.target.value as SeasonalTriggerDate['holiday_type'] })}>
                {HOLIDAYS.map((h) => <MenuItem key={h.value} value={h.value}>{h.label} ({h.countries})</MenuItem>)}
              </Select>
            </FormControl>
            <TextField label="Year" type="number" value={form.year} onChange={(e) => setForm({ ...form, year: e.target.value })} fullWidth />
            <TextField label="Holiday date" type="date" value={form.holiday_date} onChange={(e) => setHolidayDate(e.target.value)} fullWidth InputLabelProps={{ shrink: true }} />
            <TextField label="Send date" type="date" value={form.trigger_date} onChange={(e) => setForm({ ...form, trigger_date: e.target.value })} fullWidth InputLabelProps={{ shrink: true }} helperText="Usually two weeks before the holiday" />
            <TextField sx={{ gridColumn: '1 / -1' }} label="Notes" multiline rows={2} value={form.notes} onChange={(e) => setForm({ ...form, notes: e.target.value })} fullWidth />
          </Box>
          {formError && <Alert severity="error" sx={{ mt: 2 }}>{formError}</Alert>}
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setDialogOpen(false)}>Cancel</Button>
          <Button variant="contained" onClick={save} disabled={saving || !form.trigger_date || !form.holiday_date || !/^\d{4}$/.test(form.year)}>
            {saving ? 'Saving…' : editing ? 'Save' : 'Add'}
          </Button>
        </DialogActions>
      </Dialog>

      <ConfirmDialog
        open={Boolean(toDelete)} title="Delete this holiday date?" confirmLabel="Delete" destructive onClose={() => setToDelete(null)}
        onConfirm={async () => {
          if (!toDelete) return;
          await api.deleteSeasonalTriggerDate(toDelete.id);
          setMessage('Holiday date deleted');
          load();
        }}
      >
        {toDelete && `${holidayOf(toDelete.holiday_type).label} ${toDelete.year} will have no send date.`}
      </ConfirmDialog>
      <Snackbar open={Boolean(message)} autoHideDuration={4000} onClose={() => setMessage('')} message={message} />
    </Box>
  );
};

export default Settings;
