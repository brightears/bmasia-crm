import React, { useEffect, useRef, useState } from 'react';
import { Alert, Box, Button, Dialog, DialogActions, DialogContent, DialogTitle, TextField, Typography } from '@mui/material';
import { RenewalRow, RenewalTracking, RenewalTrackingField, saveRenewalTracking } from '../services/renewals';
import { formatDate } from '../theme';
import { lastContact } from '../utils/renewalsView';
import { apiErrorMessage } from '../utils/logApiError';

const REMARK_MAX = 500;
const FOLLOWUPS = [1, 2, 3, 4].map((n) => ({ key: `followup_${n}_on` as RenewalTrackingField, label: `Follow-up ${n}` }));
const FIELDS: RenewalTrackingField[] = ['reminder_sent_on', ...FOLLOWUPS.map((f) => f.key), 'music_off_on', 'remark'];

/** The last contact, music-off date and remark of a term, with the button that opens the window to edit them. */
export const RenewalNotes: React.FC<{ row: RenewalRow; onEdit: (row: RenewalRow) => void }> = ({ row, onEdit }) => {
  const t = row.tracking;
  if (!t || row.renewal.state === 'placeholder') return null; // an older server sends no tracking
  const contact = lastContact(t);
  const noted = Boolean(contact || t.music_off_on || t.remark);
  return (
    <Box sx={{ mt: 0.5 }}>
      {contact && (
        <Typography variant="caption" component="div" sx={{ lineHeight: 1.3 }}>
          {contact.label}: {formatDate(contact.date)}
        </Typography>
      )}
      {t.music_off_on && (
        <Typography variant="caption" component="div" sx={{ lineHeight: 1.3 }}>
          Music off: {formatDate(t.music_off_on)}
        </Typography>
      )}
      {t.remark && (
        <Typography
          variant="caption"
          color="text.secondary"
          title={t.remark}
          sx={{ lineHeight: 1.3, overflowWrap: 'anywhere', display: '-webkit-box', WebkitLineClamp: 2, WebkitBoxOrient: 'vertical', overflow: 'hidden' }}
        >
          {t.remark}
        </Typography>
      )}
      <Button
        size="small"
        onClick={() => onEdit(row)}
        aria-label={`${noted ? 'Edit' : 'Add'} follow-ups for ${row.company}, ${row.contract_number}`}
        sx={{ minWidth: 0, px: 0.5, py: 0, ml: -0.5, fontSize: '0.75rem' }}
      >
        {noted ? 'Edit' : 'Add follow-up'}
      </Button>
    </Box>
  );
};

interface DialogProps {
  row: RenewalRow | null;
  /** Today on the server's calendar (`as_of` of the list): what was sent cannot be dated later. */
  today: string;
  onClose: () => void;
  onSaved: (contractId: string, tracking: RenewalTracking) => void;
}

const valuesOf = (t?: RenewalTracking) =>
  Object.fromEntries(FIELDS.map((key) => [key, t?.[key] || ''])) as Record<RenewalTrackingField, string>;

export const RenewalNotesDialog: React.FC<DialogProps> = ({ row, today, onClose, onSaved }) => {
  const [base, setBase] = useState<RenewalTracking | undefined>(row?.tracking);
  const [values, setValues] = useState(valuesOf(row?.tracking));
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const inFlight = useRef(false);

  useEffect(() => {
    if (!row) return;
    setBase(row.tracking);
    setValues(valuesOf(row.tracking));
    setError('');
    // Only another term fills the fields again.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [row?.contract_id]);

  if (!row || !base) return null;
  const before = valuesOf(base);
  const changed = FIELDS.filter((key) => values[key].trim() !== before[key]);

  const save = async () => {
    if (inFlight.current || !changed.length) return;
    inFlight.current = true;
    setSaving(true);
    setError('');
    try {
      const body = Object.fromEntries(changed.map((key) => [key, values[key].trim() || (key === 'remark' ? '' : null)]));
      onSaved(row.contract_id, await saveRenewalTracking(row.contract_id, base.version, body));
      onClose();
    } catch (err: any) {
      const current = err?.response?.data?.current as RenewalTracking | undefined;
      if (err?.response?.status === 409 && current) {
        // Show what is stored now, keep what was typed in the other fields; nothing is saved until the next click.
        setValues({ ...valuesOf(current), ...Object.fromEntries(changed.map((key) => [key, values[key]])) });
        setBase(current);
        onSaved(row.contract_id, current);
        const now = changed
          .filter((key) => (current[key] || '') !== before[key] && current[key])
          .map((key) => (key === 'remark' ? `the remark is now “${current.remark}”` : `${labelOf(key)} is now ${formatDate(current[key])}`));
        setError(
          `${current.updated_by || 'Somebody'} changed this while the window was open${now.length ? `: ${now.join('; ')}` : ''}. ` +
            'Nothing was saved yet. Check the fields and save again.'
        );
      } else {
        setError(apiErrorMessage(err, 'The follow-ups could not be saved.'));
      }
    } finally {
      inFlight.current = false;
      setSaving(false);
    }
  };

  const dateField = (key: RenewalTrackingField, label: string, max?: string) => (
    <TextField
      key={key}
      type="date"
      size="small"
      label={label}
      value={values[key]}
      onChange={(e) => setValues({ ...values, [key]: e.target.value })}
      InputLabelProps={{ shrink: true }}
      inputProps={{ max }}
    />
  );

  return (
    <Dialog open onClose={saving ? undefined : onClose} maxWidth="sm" fullWidth aria-labelledby="renewal-notes-title">
      <DialogTitle id="renewal-notes-title">Follow-ups: {row.company}</DialogTitle>
      <DialogContent>
        <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
          {row.contract_number}, ends {formatDate(row.end_date)}. Saving changes nothing on the contract and sends no email.
        </Typography>
        {error && <Alert severity="error" sx={{ mb: 2 }}>{error}</Alert>}
        <Box sx={{ display: 'grid', gap: 2, gridTemplateColumns: { xs: '1fr', sm: '1fr 1fr' } }}>
          {(row.auto_renew || values.reminder_sent_on) && (
            <Box sx={{ gridColumn: '1 / -1', display: 'grid' }}>
              {dateField('reminder_sent_on', 'Auto-renewal reminder sent', today)}
            </Box>
          )}
          {FOLLOWUPS.map((f) => dateField(f.key, `${f.label} sent`, today))}
          {dateField('music_off_on', 'Music off')}
        </Box>
        <TextField
          fullWidth
          size="small"
          label="Remark"
          sx={{ mt: 2 }}
          value={values.remark}
          onChange={(e) => setValues({ ...values, remark: e.target.value.replace(/\s*[\r\n]+\s*/g, ' ') })}
          inputProps={{ maxLength: REMARK_MAX }}
          helperText="One line. Everybody who can open this page sees it."
        />
        {base.updated_at && (
          <Typography variant="caption" color="text.secondary" component="p" sx={{ mt: 1 }}>
            Last changed on {formatDate(base.updated_at)}
            {base.updated_by ? ` by ${base.updated_by}` : ''}
          </Typography>
        )}
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose} disabled={saving}>Cancel</Button>
        <Button variant="contained" onClick={save} disabled={saving || !changed.length}>
          {saving ? 'Saving…' : 'Save'}
        </Button>
      </DialogActions>
    </Dialog>
  );
};

const labelOf = (key: RenewalTrackingField) =>
  FOLLOWUPS.find((f) => f.key === key)?.label ?? (key === 'reminder_sent_on' ? 'the reminder' : 'music off');
