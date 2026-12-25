import React, { useEffect, useState } from 'react';
import {
  Alert, Autocomplete, Box, Button, FormControl, InputLabel, MenuItem, Paper, Select, Step, StepLabel, Stepper, TextField,
} from '@mui/material';
import { useNavigate } from 'react-router-dom';
import AudienceSelector from '../components/AudienceSelector';
import { DetailField, PageHeader } from '../components/ui';
import ApiService from '../services/api';
import { EmailTemplate } from '../types';
import { CAMPAIGN_TYPES } from '../utils/campaigns';
import { apiErrorMessage, logApiError } from '../utils/logApiError';

const STEPS = ['Email', 'Recipients', 'Check'];

const CampaignCreate: React.FC = () => {
  const navigate = useNavigate();
  const [step, setStep] = useState(0);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const [name, setName] = useState('');
  const [type, setType] = useState<string>('newsletter');
  const [subject, setSubject] = useState('');
  const [body, setBody] = useState('');
  const [contactIds, setContactIds] = useState<string[]>([]);
  const [template, setTemplate] = useState<EmailTemplate | null>(null);
  const [templates, setTemplates] = useState<EmailTemplate[]>([]);

  useEffect(() => {
    ApiService.getEmailTemplates({ is_active: true, page_size: 1000 })
      .then((response) => setTemplates(response.results || []))
      .catch((err) => logApiError('Failed to load templates:', err));
  }, []);

  const chooseTemplate = (chosen: EmailTemplate | null) => {
    setTemplate(chosen);
    if (!chosen) return;
    setSubject(chosen.subject || '');
    setBody(chosen.body_text || '');
  };

  const problem = () => {
    if (step === 0 && !(name.trim() && subject.trim() && body.trim())) return 'Fill in the name, the subject and the text.';
    if (step === 1 && contactIds.length === 0) return 'Choose at least one contact.';
    return '';
  };
  const next = () => {
    const found = problem();
    setError(found);
    if (!found) setStep(step + 1);
  };

  const create = async () => {
    setSaving(true);
    setError('');
    try {
      const campaign = await ApiService.createCampaign({
        name: name.trim(), campaign_type: type, subject: subject.trim(), target_audience: { custom_body: body }, template: template?.id || null,
        send_immediately: false, scheduled_send_date: null, contact_ids: contactIds,
      });
      navigate(`/campaigns/${campaign.id}`, { replace: true });
    } catch (err) {
      logApiError('Campaign creation failed:', err);
      setError(apiErrorMessage(err, 'The campaign could not be saved.'));
      setSaving(false);
    }
  };

  return (
    <Box>
      <PageHeader
        title="New campaign" subtitle="This makes a draft. You send or schedule it on the next page."
        breadcrumbs={[{ label: 'Campaigns', to: '/campaigns' }, { label: 'New' }]}
      />
      <Paper sx={{ p: { xs: 2, sm: 3 }, maxWidth: 860 }}>
        <Stepper activeStep={step} alternativeLabel sx={{ mb: 3 }}>
          {STEPS.map((label) => <Step key={label}><StepLabel>{label}</StepLabel></Step>)}
        </Stepper>

        {step === 0 && (
          <Box sx={{ display: 'grid', gridTemplateColumns: { xs: 'minmax(0, 1fr)', sm: 'repeat(2, minmax(0, 1fr))' }, gap: 2.5 }}>
            <TextField fullWidth required label="Campaign Name" value={name} onChange={(e) => setName(e.target.value)} helperText="Only the team sees this" />
            <FormControl fullWidth required>
              <InputLabel id="campaign-type">Type</InputLabel>
              <Select labelId="campaign-type" label="Type" value={type} onChange={(e) => setType(e.target.value)}>
                {CAMPAIGN_TYPES.map((t) => <MenuItem key={t.value} value={t.value}>{t.label}</MenuItem>)}
              </Select>
            </FormControl>
            <Autocomplete
              sx={{ gridColumn: '1 / -1' }} options={templates} value={template} onChange={(_, chosen) => chooseTemplate(chosen)}
              getOptionLabel={(option) => option.name} isOptionEqualToValue={(a, b) => a.id === b.id}
              renderOption={(props, option) => <li {...props} key={option.id}>{option.name}</li>}
              renderInput={(params) => <TextField {...params} label="Start from a Template" helperText="Fills in the subject and the text below" />}
            />
            <TextField sx={{ gridColumn: '1 / -1' }} fullWidth required label="Subject" value={subject} onChange={(e) => setSubject(e.target.value)} />
            <TextField sx={{ gridColumn: '1 / -1' }} fullWidth required multiline minRows={10} label="Text" value={body} onChange={(e) => setBody(e.target.value)} />
          </Box>
        )}
        {step === 1 && <AudienceSelector campaignType={type} selectedContactIds={contactIds} onSelectionChange={setContactIds} />}
        {step === 2 && (
          <Box sx={{ display: 'grid', gap: 2 }}>
            <DetailField label="Campaign">{name}</DetailField>
            <DetailField label="Type">{CAMPAIGN_TYPES.find((t) => t.value === type)?.label}</DetailField>
            <DetailField label="Recipients">{`${contactIds.length} ${contactIds.length === 1 ? 'contact' : 'contacts'}`}</DetailField>
            <DetailField label="Subject">{subject}</DetailField>
            <DetailField label="Text"><Box sx={{ whiteSpace: 'pre-wrap' }}>{body}</Box></DetailField>
          </Box>
        )}

        {error && <Alert severity="error" sx={{ mt: 3 }}>{error}</Alert>}
        <Box sx={{ display: 'flex', justifyContent: 'flex-end', gap: 1, mt: 3 }}>
          <Button onClick={() => { setError(''); if (step === 0) navigate('/campaigns'); else setStep(step - 1); }} disabled={saving}>{step === 0 ? 'Cancel' : 'Back'}</Button>
          {step < 2
            ? <Button variant="contained" onClick={next}>Next</Button>
            : <Button variant="contained" onClick={create} disabled={saving}>{saving ? 'Saving…' : 'Save Draft'}</Button>}
        </Box>
      </Paper>
    </Box>
  );
};

export default CampaignCreate;
