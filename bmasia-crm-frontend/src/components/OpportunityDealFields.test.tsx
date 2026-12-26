import React, { useState } from 'react';
import { fireEvent, render, screen } from '@testing-library/react';
import { LocalizationProvider } from '@mui/x-date-pickers/LocalizationProvider';
import { AdapterDateFns } from '@mui/x-date-pickers/AdapterDateFns';
import { ClosingFields, DealFields } from './OpportunityDealFields';
import { Opportunity } from '../types';

jest.mock('../services/api', () => ({
  __esModule: true,
  default: { getOpportunities: () => Promise.resolve({ results: [], count: 0 }) },
}));

let latest: Partial<Opportunity>;
const Form: React.FC<{ start: Partial<Opportunity> }> = ({ start }) => {
  const [data, setData] = useState(start);
  latest = data;
  const onChange = (field: keyof Opportunity, value: any) => setData((d) => ({ ...d, [field]: value }));
  return (
    <LocalizationProvider dateAdapter={AdapterDateFns}>
      <DealFields formData={data} companies={[]} onChange={onChange} />
      <ClosingFields formData={data} onChange={onChange} />
    </LocalizationProvider>
  );
};

const choose = (label: string, option: string) => {
  fireEvent.mouseDown(screen.getByRole('combobox', { name: new RegExp(`^${label}`) }));
  fireEvent.click(screen.getByRole('option', { name: option }));
};

it('an unknown zone count stays empty, it does not become 0', () => {
  render(<Form start={{ stage: 'Contacted', zone_count: 4 }} />);
  fireEvent.change(screen.getByLabelText('Zones'), { target: { value: '' } });
  expect(latest.zone_count).toBeNull();
});

it('asks for a closing date and a reason only once a deal is closed', () => {
  const { unmount } = render(<Form start={{ stage: 'Contacted' }} />);
  expect(screen.queryByText('Why it was lost')).toBeNull();
  unmount();
  render(<Form start={{ stage: 'Lost' }} />);
  choose('Why it was lost', 'Chose another supplier');
  expect(latest.lost_reason).toBe('competitor');
  expect(screen.queryByLabelText('Duplicate of')).toBeNull();
});

it('a duplicate names the deal that is kept, and another reason drops that link', () => {
  render(<Form start={{ stage: 'Lost', lost_reason: 'duplicate', duplicate_of: 'o-9', duplicate_of_name: 'Kept deal' }} />);
  expect(screen.getByLabelText('Duplicate of')).toHaveValue('Kept deal');
  expect(screen.getByText(/left out of every sales figure/i)).toBeInTheDocument();
  choose('Why it was lost', 'Price');
  expect(latest.duplicate_of).toBeNull();
});

it('says so when a duplicate has no kept deal yet', () => {
  render(
    <LocalizationProvider dateAdapter={AdapterDateFns}>
      <ClosingFields formData={{ stage: 'Lost', lost_reason: 'duplicate' }} onChange={() => {}} error="Choose the deal that is kept" />
    </LocalizationProvider>
  );
  expect(screen.getByLabelText('Duplicate of')).toBeInvalid();
  expect(screen.getByText('Choose the deal that is kept')).toBeInTheDocument();
});
