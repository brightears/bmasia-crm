import React, { useState } from 'react';
import { act, fireEvent, render, screen } from '@testing-library/react';
import { inTestTime } from '../utils/testTime';
import { useDiscardGuard } from './useDiscardGuard';

jest.mock('../services/authService', () => ({ __esModule: true, default: {}, authApi: {} }));

inTestTime();

let saved: () => void;
const Form: React.FC = () => {
  const [open, setOpen] = useState(true);
  const guard = useDiscardGuard(open, () => setOpen(false));
  saved = () => setOpen(false);
  return (
    <>
      {open && <div {...guard.contentProps}><input aria-label="Name" /></div>}
      <button onClick={guard.requestClose}>Cancel</button>
      <button onClick={() => setOpen(true)}>Open</button>
      {guard.question}
    </>
  );
};
const settle = async () => {
  await act(async () => {}); // what was clicked has been done
  await act(async () => { jest.advanceTimersByTime(1000); }); // the window has gone
};

test('the question goes when the form is saved and closed, and does not come back with the next form', async () => {
  render(<Form />);
  fireEvent.change(screen.getByLabelText('Name'), { target: { value: 'typed' } });
  fireEvent.click(screen.getByText('Cancel'));
  expect(screen.getByRole('dialog', { name: 'Discard your changes?' })).toBeInTheDocument();

  act(() => saved()); // the save that was under way has worked
  await settle();
  expect(screen.queryByText('Discard your changes?')).toBeNull();

  fireEvent.click(screen.getByText('Open'));
  await settle();
  expect(screen.queryByText('Discard your changes?')).toBeNull();
  // Nothing typed in the new form: it closes without a question.
  fireEvent.click(screen.getByText('Cancel'));
  await settle();
  expect(screen.queryByLabelText('Name')).toBeNull();
});

test('Discard closes the form, Keep Editing leaves it', async () => {
  render(<Form />);
  fireEvent.change(screen.getByLabelText('Name'), { target: { value: 'typed' } });
  fireEvent.click(screen.getByText('Cancel'));
  fireEvent.click(screen.getByRole('button', { name: 'Keep Editing' }));
  await settle();
  expect(screen.getByLabelText('Name')).toHaveValue('typed');
  fireEvent.click(screen.getByText('Cancel'));
  fireEvent.click(screen.getByRole('button', { name: 'Discard' }));
  await settle();
  expect(screen.queryByLabelText('Name')).toBeNull();
  expect(screen.queryByText('Discard your changes?')).toBeNull();
});
