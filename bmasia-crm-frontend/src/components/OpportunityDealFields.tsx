import React, { useEffect, useState } from 'react';
import {
  Alert,
  Autocomplete,
  Checkbox,
  FormControlLabel,
  GridLegacy as Grid,
  MenuItem,
  TextField,
} from '@mui/material';
import { DatePicker } from '@mui/x-date-pickers/DatePicker';
import { Company, Opportunity } from '../types';
import ApiService from '../services/api';
import {
  CURRENCY_OPTIONS,
  DEAL_KIND_OPTIONS,
  LOST_REASON_OPTIONS,
  MARKET_OPTIONS,
  currencyForEntity,
} from '../constants/entities';
import { formatCalendarDate, parseCalendarDate } from '../utils/calendarDate';
import { logApiError } from '../utils/logApiError';

type Change = (field: keyof Opportunity, value: any) => void;

interface FieldsProps {
  formData: Partial<Opportunity>;
  companies: Company[];
  onChange: Change;
}

interface ChoiceProps {
  label: string;
  value?: string | null;
  options: { value: string; label: string }[];
  /** What a blank value means. */
  blank: string;
  helperText?: string;
  onChange: (value: string) => void;
}

const Choice: React.FC<ChoiceProps> = ({ label, value, options, blank, helperText, onChange }) => (
  <TextField
    select
    fullWidth
    label={label}
    value={value || ''}
    onChange={(e) => onChange(e.target.value)}
    helperText={helperText}
    SelectProps={{ displayEmpty: true }}
    InputLabelProps={{ shrink: true }}
  >
    <MenuItem value="">{blank}</MenuItem>
    {options.map((o) => (
      <MenuItem key={o.value} value={o.value}>
        {o.label}
      </MenuItem>
    ))}
  </TextField>
);

/** What the deal is: kind, market, zones, and whether a partner is involved. */
export const DealFields: React.FC<FieldsProps> = ({ formData, companies, onChange }) => (
  <>
    <Grid item xs={12} sm={6}>
      <Choice
        label="Kind of deal"
        value={formData.deal_kind}
        options={DEAL_KIND_OPTIONS}
        blank="Not set"
        helperText="Renewals and prospecting leads are counted apart from new business."
        onChange={(v) => onChange('deal_kind', v)}
      />
    </Grid>
    <Grid item xs={12} sm={6}>
      <Choice
        label="Market"
        value={formData.market}
        options={MARKET_OPTIONS}
        blank="From the company's country"
        helperText="Choose one only when the country gives the wrong answer."
        onChange={(v) => onChange('market', v)}
      />
    </Grid>
    <Grid item xs={12} sm={6}>
      <TextField
        fullWidth
        label="Zones"
        type="number"
        inputProps={{ min: 0, step: 1 }}
        value={formData.zone_count ?? ''}
        onChange={(e) => onChange('zone_count', e.target.value === '' ? null : Math.max(0, parseInt(e.target.value, 10) || 0))}
        helperText="Leave empty when the number is not known."
      />
    </Grid>
    <Grid item xs={12} sm={6}>
      <Autocomplete
        options={companies}
        getOptionLabel={(option) => option.name}
        isOptionEqualToValue={(a, b) => a.id === b.id}
        value={companies.find((c) => c.id === formData.partner_company) || null}
        onChange={(_e, company) => onChange('partner_company', company?.id ?? null)}
        renderInput={(params) => <TextField {...params} label="Brought in by partner" />}
      />
    </Grid>
    <Grid item xs={12}>
      <FormControlLabel
        control={<Checkbox checked={!!formData.is_partner} onChange={(e) => onChange('is_partner', e.target.checked)} />}
        label="This company is, or wants to be, a reseller or partner"
      />
    </Grid>
  </>
);

/** The currency of the amounts; blank follows the billing entity. */
export const DealCurrencyField: React.FC<FieldsProps> = ({ formData, companies, onChange }) => {
  const entity = companies.find((c) => c.id === formData.company)?.billing_entity;
  return (
    <Choice
      label="Currency"
      value={formData.currency}
      options={CURRENCY_OPTIONS.map((c) => ({ value: c, label: c }))}
      blank={entity ? `${currencyForEntity(entity)} (billing entity)` : "The billing entity's currency"}
      onChange={(v) => onChange('currency', v)}
    />
  );
};

interface ClosingProps {
  formData: Partial<Opportunity>;
  onChange: Change;
  /** What is wrong with the choice of the kept deal. */
  error?: string;
}

/** Search for the deal that is kept when this one is a second copy. */
const DuplicateOfField: React.FC<ClosingProps> = ({ formData, onChange, error }) => {
  const [text, setText] = useState('');
  const [options, setOptions] = useState<Opportunity[]>([]);

  useEffect(() => {
    let current = true;
    const timer = setTimeout(() => {
      ApiService.getOpportunities({ search: text || formData.company_name || '', is_duplicate: false, page_size: 20 })
        .then((r) => current && setOptions(r.results.filter((o) => o.id !== formData.id)))
        .catch((err) => logApiError('Failed to search opportunities:', err));
    }, 300);
    return () => {
      current = false;
      clearTimeout(timer);
    };
  }, [text, formData.id, formData.company_name]);

  const kept = formData.duplicate_of
    ? options.find((o) => o.id === formData.duplicate_of) ??
      ({ id: formData.duplicate_of, name: formData.duplicate_of_name || 'The kept deal', company_name: '' } as Opportunity)
    : null;

  return (
    <Autocomplete
      options={options}
      filterOptions={(all) => all}
      getOptionLabel={(o) => (o.company_name ? `${o.name} (${o.company_name})` : o.name)}
      isOptionEqualToValue={(a, b) => a.id === b.id}
      getOptionKey={(o) => o.id}
      value={kept}
      onInputChange={(_e, value, reason) => reason === 'input' && setText(value)}
      onChange={(_e, deal) => {
        onChange('duplicate_of', deal?.id ?? null);
        onChange('duplicate_of_name', deal?.name ?? null);
      }}
      renderInput={(params) => (
        <TextField
          {...params}
          label="Duplicate of"
          error={!!error}
          helperText={error || 'The deal to keep. Type to search.'}
        />
      )}
    />
  );
};

/** Shown once the stage is Won or Lost: when it closed and, for a lost deal, why. */
export const ClosingFields: React.FC<ClosingProps> = ({ formData, onChange, error }) => {
  if (formData.stage !== 'Won' && formData.stage !== 'Lost') return null;
  const lost = formData.stage === 'Lost';
  const duplicate = lost && (formData.lost_reason === 'duplicate' || !!formData.duplicate_of);
  return (
    <>
      <Grid item xs={12} sm={6}>
        <DatePicker
          label={lost ? 'Lost on' : 'Won on'}
          value={parseCalendarDate(formData.actual_close_date ?? undefined)}
          onChange={(value) => onChange('actual_close_date', value ? formatCalendarDate(value) : null)}
          slotProps={{ textField: { fullWidth: true, helperText: 'Decides the month and year it counts in.' } }}
        />
      </Grid>
      {lost && (
        <Grid item xs={12} sm={6}>
          <Choice
            label="Why it was lost"
            value={formData.lost_reason}
            options={LOST_REASON_OPTIONS}
            blank="Not set"
            onChange={(v) => {
              onChange('lost_reason', v);
              if (v !== 'duplicate') onChange('duplicate_of', null);
            }}
          />
        </Grid>
      )}
      {duplicate && (
        <Grid item xs={12}>
          <DuplicateOfField formData={formData} onChange={onChange} error={error} />
          <Alert severity="info" sx={{ mt: 1.5 }}>
            A duplicate is left out of every sales figure, including lost deals and the win rate.
          </Alert>
        </Grid>
      )}
    </>
  );
};
