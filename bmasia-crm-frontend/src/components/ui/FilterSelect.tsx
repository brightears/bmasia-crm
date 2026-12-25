import React, { useId } from 'react';
import { FormControl, InputLabel, MenuItem, Select } from '@mui/material';

export interface FilterOption {
  value: string;
  label: string;
}

interface FilterSelectProps {
  label: string;
  value: string;
  options: readonly FilterOption[];
  onChange: (value: string) => void;
  minWidth?: number;
}

/** A filter above a list. Two fit next to each other on a phone. */
const FilterSelect: React.FC<FilterSelectProps> = ({ label, value, options, onChange, minWidth = 130 }) => {
  const id = useId();
  return (
    <FormControl size="small" sx={{ minWidth, flex: { xs: '1 1 40%', sm: '0 1 auto' } }}>
      <InputLabel id={id} shrink>{label}</InputLabel>
      <Select labelId={id} label={label} value={value} onChange={(e) => onChange(e.target.value)} displayEmpty notched>
        {options.map((option) => <MenuItem key={option.value} value={option.value}>{option.label}</MenuItem>)}
      </Select>
    </FormControl>
  );
};

export default FilterSelect;
