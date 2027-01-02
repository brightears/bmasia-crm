import React, { useEffect, useRef, useState } from 'react';
import { Alert, Box, Button, Dialog, DialogActions, DialogContent, DialogTitle, TextField, Typography } from '@mui/material';
import { DatePicker } from '@mui/x-date-pickers/DatePicker';
import { LocalizationProvider } from '@mui/x-date-pickers/LocalizationProvider';
import { AdapterDateFns } from '@mui/x-date-pickers/AdapterDateFns';
import { useDiscardGuard } from '../hooks/useDiscardGuard';
import { RenewalRow, RenewalTracking, RenewalTrackingField, saveRenewalTracking } from '../services/renewals';
import { formatDate } from '../theme';
import { formatCalendarDate, parseCalendarDate } from '../utils/calendarDate';
import { lastContact } from '../utils/renewalsView';
import { apiErrorMessage } from '../utils/logApiError';

const REMARK_MAX = 500;
const FOLLOWUPS = [1, 2, 3, 4].map((n) => ({ key: `followup_${n}_on` as RenewalTrackingField, label: `Follow-up ${n}` }));
const FIELDS: RenewalTrackingField[] = ['reminder_sent_on', ...FOLLOWUPS.map((f) => f.key), 'music_off_on', 'remark'];
/** The names of the fields in the window. */
const LABELS = {
  reminder_sent_on: 'Auto-renewal reminder sent',
  ...Object.fromEntries(FOLLOWUPS.map((f) => [f.key, `${f.label} sent`])),
  music_off_on: 'Music off',
  remark: 'Remark',
} as Record<RenewalTrackingField, string>;
/** Stands for a date that is not typed completely; parseCalendarDate makes an invalid date of it. */
const INCOMPLETE = 'incomplete';
/** Digits typed month first (12302026) still make a date (12 Mar 2026): one this long ago gets a hint. */
const LONG_AGO_DAYS = 180;

/** Why the server refused a date, in the words of the window; null when it did not say which field. */
const refusedDate = (data: any): { field: RenewalTrackingField; text: string } | null => {
  const field = data?.field as RenewalTrackingField;
  if (!LABELS[field]) return null;
  const label = `“${LABELS[field]}”`;
  const previous = `“${LABELS[FOLLOWUPS[FOLLOWUPS.findIndex((f) => f.key === field) - 1]?.key]}”`;
  const text = {
    not_a_date: `${label} is not a complete date.`,
    too_early: `${label} is too long ago. Check the year.`,
    future: `${label} is in the future. Note only what has already been sent.`,
    gap: `Fill in ${previous} first.`,
    order: `${label} is before ${previous}.`,
  }[String(data.problem || data.code)];
  return text ? { field, text } : null;
};

/** Any other refusal, with the labels of the window instead of the API's field names. */
const inPlainWords = (message: string) => FIELDS.reduce((text, key) => text.replace(new RegExp(`\\b${key}\\b`, 'g'), `“${LABELS[key]}”`), message);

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
  const [fieldErrors, setFieldErrors] = useState<Partial<Record<RenewalTrackingField, string>>>({});
  const inFlight = useRef(false);
  const before = valuesOf(base);
  const changed = FIELDS.filter((key) => values[key].trim() !== before[key]);
  const inputs = useRef<Partial<Record<RenewalTrackingField, HTMLInputElement | null>>>({});
  // The date field reports nothing while only the day or month is typed into an empty field; what it shows tells.
  const isIncomplete = (key: RenewalTrackingField) => values[key] === INCOMPLETE || (!values[key] && Boolean(inputs.current[key]?.value));
  const guard = useDiscardGuard(Boolean(row), onClose, () => changed.length > 0 || FIELDS.some(isIncomplete));

  useEffect(() => {
    if (!row) return;
    setBase(row.tracking);
    setValues(valuesOf(row.tracking));
    setError('');
    setFieldErrors({});
    // Only another term fills the fields again.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [row?.contract_id]);

  if (!row || !base) return null;

  const change = (key: RenewalTrackingField, value: string) => {
    setValues({ ...values, [key]: value });
    setFieldErrors({});
  };

  const save = async () => {
    if (inFlight.current || !changed.length) return;
    setError('');
    const incomplete = FIELDS.filter(isIncomplete);
    setFieldErrors(Object.fromEntries(incomplete.map((key) => [key, `“${LABELS[key]}” is not a complete date.`])));
    if (incomplete.length) return;
    inFlight.current = true;
    setSaving(true);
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
          `${current.updated_by_name || current.updated_by || 'Somebody'} changed this while the window was open${now.length ? `: ${now.join('; ')}` : ''}. ` +
            'Nothing was saved yet. Check the fields and save again.'
        );
      } else {
        const refused = refusedDate(err?.response?.data);
        if (refused) setFieldErrors({ [refused.field]: refused.text });
        else setError(inPlainWords(apiErrorMessage(err, 'The follow-ups could not be saved.')));
      }
    } finally {
      inFlight.current = false;
      setSaving(false);
    }
  };

  const hintFor = (key: RenewalTrackingField, max?: string) => {
    const latest = parseCalendarDate(max);
    const date = changed.includes(key) ? parseCalendarDate(values[key]) : null;
    return date && latest && latest.getTime() - date.getTime() > LONG_AGO_DAYS * 86400000
      ? 'More than six months ago. Check the day and month.' : undefined;
  };
  // The month in letters: 12 and 3 cannot change places, whatever the computer's own date order is.
  const dateField = (key: RenewalTrackingField, max?: string) => (
    <DatePicker
      key={key}
      label={LABELS[key]}
      format="d MMM yyyy"
      value={parseCalendarDate(values[key])}
      onChange={(date) => change(key, !date ? '' : Number.isNaN(date.getTime()) ? INCOMPLETE : formatCalendarDate(date))}
      maxDate={parseCalendarDate(max) || undefined}
      slotProps={{
        textField: { size: 'small', fullWidth: true, inputRef: (el: HTMLInputElement | null) => { inputs.current[key] = el; }, helperText: fieldErrors[key] || hintFor(key, max), ...(fieldErrors[key] && { error: true }) },
        field: { clearable: true },
      }}
    />
  );

  return (
    <LocalizationProvider dateAdapter={AdapterDateFns}>
    <Dialog open onClose={(event, reason) => { if (!saving) guard.onDialogClose(event, reason); }} maxWidth="sm" fullWidth aria-labelledby="renewal-notes-title">
      <DialogTitle id="renewal-notes-title">Follow-ups: {row.company}</DialogTitle>
      <DialogContent {...guard.contentProps}>
        <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
          {row.contract_number}, ends {formatDate(row.end_date)}. Saving changes nothing on the contract and sends no email.
        </Typography>
        {error && <Alert severity="error" sx={{ mb: 2 }}>{error}</Alert>}
        <Box sx={{ display: 'grid', gap: 2, gridTemplateColumns: { xs: '1fr', sm: '1fr 1fr' } }}>
          {(row.auto_renew || values.reminder_sent_on) && (
            <Box sx={{ gridColumn: '1 / -1', display: 'grid' }}>
              {dateField('reminder_sent_on', today)}
            </Box>
          )}
          {FOLLOWUPS.map((f) => dateField(f.key, today))}
          {dateField('music_off_on')}
        </Box>
        <TextField
          fullWidth
          size="small"
          label="Remark"
          sx={{ mt: 2 }}
          value={values.remark}
          onChange={(e) => change('remark', e.target.value.replace(/\s*[\r\n]+\s*/g, ' '))}
          inputProps={{ maxLength: REMARK_MAX }}
          helperText="One line. Everybody who can open this page sees it."
        />
        {base.updated_at && (
          <Typography variant="caption" color="text.secondary" component="p" sx={{ mt: 1 }}>
            Last changed on {formatDate(base.updated_at)}
            {base.updated_by ? ` by ${base.updated_by_name || base.updated_by}` : ''}
          </Typography>
        )}
      </DialogContent>
      <DialogActions>
        <Button onClick={guard.requestClose} disabled={saving}>Cancel</Button>
        <Button variant="contained" onClick={save} disabled={saving || !changed.length}>
          {saving ? 'Saving…' : 'Save'}
        </Button>
      </DialogActions>
    </Dialog>
    {guard.question}
    </LocalizationProvider>
  );
};

const labelOf = (key: RenewalTrackingField) =>
  FOLLOWUPS.find((f) => f.key === key)?.label ?? (key === 'reminder_sent_on' ? 'the reminder' : 'music off');
