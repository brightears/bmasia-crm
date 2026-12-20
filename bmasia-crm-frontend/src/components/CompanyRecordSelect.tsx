import React, { useId } from 'react';
import { FormControl, FormHelperText, InputLabel, MenuItem, Select } from '@mui/material';
import { CompanyRecordKind, CompanyRecords, useCompanyRecords } from '../hooks/useCompanyRecords';

interface CompanyRecordSelectProps<K extends CompanyRecordKind> {
  kind: K;
  label: string;
  companyId: string | undefined;
  value: string | null | undefined;
  /** What to show for the value while its record is not in the list. */
  valueName: string | null | undefined;
  getLabel: (record: CompanyRecords[K]) => string;
  onChange: (id: string | null) => void;
  /** Name of the choice without a record. */
  emptyLabel?: string;
  disabled?: boolean;
  helperText?: string;
}

/** Dropdown of one company's records. The list only offers choices; it never changes the value. */
function CompanyRecordSelect<K extends CompanyRecordKind>({
  kind, label, companyId, value, valueName, getLabel, onChange, emptyLabel = 'None', disabled, helperText,
}: CompanyRecordSelectProps<K>) {
  const labelId = useId();
  const { records, loading, failed } = useCompanyRecords(kind, companyId);
  const help = failed ? `The company's ${kind} could not be loaded.` : helperText;

  return (
    <FormControl fullWidth disabled={disabled || !companyId} error={failed}>
      <InputLabel id={labelId}>{label}</InputLabel>
      <Select labelId={labelId} label={label} value={value || ''} onChange={(e) => onChange(e.target.value || null)}>
        <MenuItem value="">
          <em>{emptyLabel}</em>
        </MenuItem>
        {value && !records.some((record) => record.id === value) && (
          <MenuItem value={value}>{valueName || 'Selected record'}</MenuItem>
        )}
        {loading && <MenuItem disabled>Loading…</MenuItem>}
        {records.map((record) => (
          <MenuItem key={record.id} value={record.id}>{getLabel(record)}</MenuItem>
        ))}
      </Select>
      {help && <FormHelperText>{help}</FormHelperText>}
    </FormControl>
  );
}

export default CompanyRecordSelect;
