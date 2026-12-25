import React, { useState, useEffect } from 'react';
import {
  Alert, Autocomplete, Box, Button, CircularProgress, Dialog, DialogActions, DialogContent, DialogTitle, Divider, FormControl,
  FormHelperText, GridLegacy as Grid, InputLabel, MenuItem, Select, Stack, TextField,
} from '@mui/material';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { Zone, Company, Device, DEVICE_TYPE_LABELS } from '../types';
import ApiService from '../services/api';
import { apiErrorMessage, logApiError } from '../utils/logApiError';
import { ZONE_STATUSES } from '../utils/zones';
import { PageHeader, SectionCard } from './ui';

interface ZoneFormProps {
  zone?: Zone | null;
  mode: 'create' | 'edit';
}

interface FormData {
  company: string;
  name: string;
  platform: 'soundtrack' | 'beatbreeze';
  status: Zone['status'];
  soundtrack_zone_id: string;
  device?: string;
  device_name: string;
  notes: string;
}

const ZoneForm: React.FC<ZoneFormProps> = ({ zone, mode }) => {
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const prefilledCompanyId = mode === 'create' ? (searchParams.get('company') || '') : '';
  const returnTo = searchParams.get('return_to') || (zone ? `/zones/${zone.id}` : '/zones');
  const [formData, setFormData] = useState<FormData>({
    company: prefilledCompanyId,
    name: '',
    platform: 'soundtrack',
    status: 'pending',
    soundtrack_zone_id: '',
    device: undefined,
    device_name: '',
    notes: '',
  });

  const [companies, setCompanies] = useState<Company[]>([]);
  const [devices, setDevices] = useState<Device[]>([]);
  const [loadingDevices, setLoadingDevices] = useState(false);
  const [loading, setLoading] = useState(true);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState('');
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [showNewDeviceDialog, setShowNewDeviceDialog] = useState(false);
  const [deviceError, setDeviceError] = useState('');
  const [newDevice, setNewDevice] = useState({ name: '', device_type: 'pc' as const, model_info: '', notes: '' });

  useEffect(() => {
    loadInitialData();
  }, []);

  useEffect(() => {
    if (zone && mode === 'edit') {
      setFormData({
        company: zone.company || '',
        name: zone.name || '',
        platform: zone.platform || 'soundtrack',
        status: zone.status || 'pending',
        soundtrack_zone_id: zone.soundtrack_zone_id || '',
        device: zone.device || undefined,
        device_name: zone.device_name || '',
        notes: zone.notes || '',
      });
    }
  }, [zone, mode]);

  useEffect(() => {
    if (formData.company) {
      loadDevicesForCompany(formData.company);
    } else {
      setDevices([]);
    }
  }, [formData.company]);

  const loadInitialData = async () => {
    try {
      setLoading(true);
      // The light list holds every company; the normal one answers 20 at a time.
      setCompanies(await ApiService.getCompaniesSimple({ is_active: true }) as Company[]);
    } catch (err: any) {
      logApiError('Load data error:', err);
      setError('The companies could not be loaded.');
    } finally {
      setLoading(false);
    }
  };

  const loadDevicesForCompany = async (companyId: string) => {
    setLoadingDevices(true);
    try {
      const data = await ApiService.getDevicesByCompany(companyId);
      setDevices(data);
    } catch (error) {
      logApiError('Failed to load devices:', error);
    } finally {
      setLoadingDevices(false);
    }
  };

  const handleCreateDevice = async () => {
    if (!formData.company || !newDevice.name) return;
    setDeviceError('');

    try {
      const created = await ApiService.createDevice({
        company: formData.company,
        ...newDevice
      });
      setDevices([...devices, created]);
      setFormData({ ...formData, device: created.id });
      setShowNewDeviceDialog(false);
      setNewDevice({ name: '', device_type: 'pc', model_info: '', notes: '' });
    } catch (error) {
      logApiError('Failed to create device:', error);
      setDeviceError(apiErrorMessage(error, 'The device could not be created.'));
    }
  };

  const validateForm = (): boolean => {
    const newErrors: Record<string, string> = {};

    if (!formData.company) {
      newErrors.company = 'Company is required';
    }
    if (!formData.name?.trim()) {
      newErrors.name = 'Zone name is required';
    }
    if (formData.name && formData.name.length > 100) {
      newErrors.name = 'Zone name must be 100 characters or less';
    }
    if (!formData.platform) {
      newErrors.platform = 'Platform is required';
    }
    if (!formData.status) {
      newErrors.status = 'Status is required';
    }

    setErrors(newErrors);
    return Object.keys(newErrors).length === 0;
  };

  const handleSubmit = async () => {
    if (!validateForm()) return;

    setSubmitting(true);
    setError('');

    try {
      const submitData = {
        company: formData.company,
        name: formData.name,
        platform: formData.platform,
        status: formData.status,
        soundtrack_zone_id: formData.soundtrack_zone_id || '',
        // null removes the stored device; a field that is left out keeps it
        device: formData.device || null,
        device_name: formData.device_name || '',
        notes: formData.notes || '',
      };

      if (mode === 'edit' && zone?.id) {
        const updated = await ApiService.updateZone(zone.id, submitData);
        if (!updated?.id) {
          throw new Error('Zone update returned no record');
        }
      } else {
        const created = await ApiService.createZone(submitData);
        if (!created?.id) {
          throw new Error('Zone create returned no record');
        }
      }

      navigate(returnTo);
    } catch (err: any) {
      logApiError('Submit error:', err);
      const answers = Object.entries(err.response?.data || {}).map(([field, text]) => [field, String(Array.isArray(text) ? text[0] : text)]);
      const known = answers.filter(([field]) => field in formData);
      setErrors(Object.fromEntries(known));
      // Anything that does not belong to a field on this form is shown above it.
      if (known.length < answers.length || answers.length === 0) {
        const other = answers.find(([field]) => !(field in formData));
        setError(other && typeof err.response.data === 'object' ? other[1] : 'The zone could not be saved. Please try again.');
      }
    } finally {
      setSubmitting(false);
    }
  };

  const handleFieldChange = (field: keyof FormData, value: any) => {
    setFormData((prev) => ({ ...prev, [field]: value }));
    if (errors[field]) {
      setErrors((prev) => ({ ...prev, [field]: '' }));
    }
  };

  if (loading) {
    return <Box sx={{ display: 'flex', justifyContent: 'center', alignItems: 'center', minHeight: '60vh' }}><CircularProgress /></Box>;
  }

  // The list holds active companies; the zone's own company is always shown.
  const options = zone?.company && !companies.some((c) => c.id === zone.company)
    ? [{ id: zone.company, name: zone.company_name || 'Current company' } as Company, ...companies]
    : companies;

  return (
    <Box>
      <PageHeader
        breadcrumbs={[{ label: 'Music zones', to: '/zones' }, ...(zone ? [{ label: zone.name, to: `/zones/${zone.id}` }] : []), { label: zone ? 'Edit' : 'New zone' }]}
        title={zone ? `Edit ${zone.name}` : 'New Zone'}
        subtitle="One place where a client plays music, for example a lobby or a pool bar."
      />
      {error && <Alert severity="error" sx={{ mb: 2 }} onClose={() => setError('')}>{error}</Alert>}

      <SectionCard sx={{ maxWidth: 960 }}>
        <Grid container spacing={2}>
          <Grid item xs={12} sm={6}>
            <Autocomplete
              options={options}
              getOptionLabel={(option) => option.name}
              renderOption={(props, option) => <li {...props} key={option.id}>{option.name}</li>}
              value={options.find((c) => c.id === formData.company) || null}
              onChange={(e, newValue) => {
                handleFieldChange('company', newValue?.id || '');
                // A device belongs to one company.
                if (newValue?.id !== formData.company) handleFieldChange('device', undefined);
              }}
              renderInput={(params) => <TextField {...params} label="Company" required error={!!errors.company} helperText={errors.company} />}
            />
          </Grid>
          <Grid item xs={12} sm={6}>
            <TextField
              fullWidth required label="Zone Name" value={formData.name} onChange={(e) => handleFieldChange('name', e.target.value)}
              error={!!errors.name} helperText={errors.name || 'For example Pool Bar, Main Restaurant or Lobby'} inputProps={{ maxLength: 100 }}
            />
          </Grid>
          <Grid item xs={12} sm={6}>
            <FormControl fullWidth error={!!errors.platform} required>
              <InputLabel id="zone-product">Product</InputLabel>
              <Select labelId="zone-product" label="Product" value={formData.platform} onChange={(e) => handleFieldChange('platform', e.target.value)}>
                <MenuItem value="soundtrack">Soundtrack</MenuItem>
                <MenuItem value="beatbreeze">Beat Breeze</MenuItem>
              </Select>
              {errors.platform && <FormHelperText>{errors.platform}</FormHelperText>}
            </FormControl>
          </Grid>
          <Grid item xs={12} sm={6}>
            <FormControl fullWidth error={!!errors.status} required>
              <InputLabel id="zone-status">Status</InputLabel>
              <Select labelId="zone-status" label="Status" value={formData.status} onChange={(e) => handleFieldChange('status', e.target.value)}>
                {ZONE_STATUSES.map((status) => <MenuItem key={status.value} value={status.value}>{status.label}</MenuItem>)}
              </Select>
              <FormHelperText>{errors.status || (formData.platform === 'soundtrack' && formData.soundtrack_zone_id ? 'Updated by Soundtrack at the next check' : '')}</FormHelperText>
            </FormControl>
          </Grid>
          {formData.platform === 'soundtrack' && (
            <Grid item xs={12}>
              <TextField
                fullWidth label="Soundtrack Zone ID" value={formData.soundtrack_zone_id} onChange={(e) => handleFieldChange('soundtrack_zone_id', e.target.value)}
                error={!!errors.soundtrack_zone_id} helperText={errors.soundtrack_zone_id || 'From Soundtrack Your Brand. Without it the zone is not checked automatically.'}
              />
            </Grid>
          )}
          <Grid item xs={12} sm={6}>
            <TextField
              select fullWidth label="Device" value={formData.device || ''}
              onChange={(e) => (e.target.value === 'new' ? setShowNewDeviceDialog(true) : handleFieldChange('device', e.target.value || undefined))}
              disabled={!formData.company || loadingDevices} helperText={formData.company ? 'The player this zone runs on' : 'Select a company first'}
            >
              <MenuItem value=""><em>No device</em></MenuItem>
              {formData.device && !devices.some((d) => d.id === formData.device) && <MenuItem value={formData.device}>{zone?.device_name || 'Current device'}</MenuItem>}
              {devices.map((device) => (
                <MenuItem key={device.id} value={device.id}>{device.name} ({DEVICE_TYPE_LABELS[device.device_type]})</MenuItem>
              ))}
              <Divider />
              <MenuItem value="new">Create new device…</MenuItem>
            </TextField>
          </Grid>
          <Grid item xs={12} sm={6}>
            <TextField
              fullWidth label="Device Name" value={formData.device_name} onChange={(e) => handleFieldChange('device_name', e.target.value)}
              error={!!errors.device_name} helperText={errors.device_name || 'When the player is not in the list'}
            />
          </Grid>
          <Grid item xs={12}>
            <TextField fullWidth multiline minRows={3} label="Notes" value={formData.notes} onChange={(e) => handleFieldChange('notes', e.target.value)} />
          </Grid>
        </Grid>
        <Box sx={{ display: 'flex', gap: 1, justifyContent: 'flex-end', mt: 3 }}>
          <Button onClick={() => navigate(returnTo)} disabled={submitting}>Cancel</Button>
          <Button variant="contained" onClick={handleSubmit} disabled={submitting}>{submitting ? 'Saving…' : zone ? 'Update Zone' : 'Create Zone'}</Button>
        </Box>
      </SectionCard>

      {/* New Device Dialog */}
      <Dialog open={showNewDeviceDialog} onClose={() => setShowNewDeviceDialog(false)} maxWidth="sm" fullWidth>
        <DialogTitle>New device</DialogTitle>
        <DialogContent>
          {deviceError && <Alert severity="error" sx={{ mb: 1 }}>{deviceError}</Alert>}
          <Stack spacing={2} sx={{ mt: 1 }}>
            <TextField
              fullWidth
              required
              label="Device Name"
              value={newDevice.name}
              onChange={(e) => setNewDevice({ ...newDevice, name: e.target.value })}
              placeholder="e.g., Lobby PC, Restaurant Tablet"
            />
            <TextField
              select
              fullWidth
              label="Device Type"
              value={newDevice.device_type}
              onChange={(e) => setNewDevice({ ...newDevice, device_type: e.target.value as any })}
            >
              <MenuItem value="pc">PC / Computer</MenuItem>
              <MenuItem value="tablet">Tablet</MenuItem>
              <MenuItem value="music_player">Music Player Box</MenuItem>
              <MenuItem value="other">Other</MenuItem>
            </TextField>
            <TextField
              fullWidth
              label="Model Info"
              value={newDevice.model_info}
              onChange={(e) => setNewDevice({ ...newDevice, model_info: e.target.value })}
              placeholder="Model name, serial number, etc."
            />
            <TextField
              fullWidth
              multiline
              rows={2}
              label="Notes"
              value={newDevice.notes}
              onChange={(e) => setNewDevice({ ...newDevice, notes: e.target.value })}
            />
          </Stack>
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setShowNewDeviceDialog(false)}>Cancel</Button>
          <Button
            variant="contained"
            onClick={handleCreateDevice}
            disabled={!newDevice.name}
          >
            Create Device
          </Button>
        </DialogActions>
      </Dialog>
    </Box>
  );
};

export default ZoneForm;
