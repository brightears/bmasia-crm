import React from 'react';
import { Autocomplete, TextField } from '@mui/material';
import { Company } from '../types';

interface CompanyFilterProps {
  companies: Pick<Company, 'id' | 'name'>[];
  /** A company id, or '' for all. */
  value: string;
  onChange: (companyId: string) => void;
}

/** Filter by company: type a part of the name instead of scrolling through hundreds. */
const CompanyFilter: React.FC<CompanyFilterProps> = ({ companies, value, onChange }) => (
  <Autocomplete
    size="small"
    sx={{ flex: { xs: '1 1 100%', sm: '0 1 240px' } }}
    options={companies}
    getOptionLabel={(company) => company.name}
    isOptionEqualToValue={(option, selected) => option.id === selected.id}
    renderOption={(props, company) => <li {...props} key={company.id}>{company.name}</li>}
    value={companies.find((company) => company.id === value) || null}
    onChange={(_, company) => onChange(company?.id || '')}
    renderInput={(params) => <TextField {...params} label="Company" placeholder="All" InputLabelProps={{ ...params.InputLabelProps, shrink: true }} />}
  />
);

export default CompanyFilter;
