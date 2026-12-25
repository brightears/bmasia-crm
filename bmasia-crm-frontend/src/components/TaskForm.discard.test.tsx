import React from 'react';
import { fireEvent, render, screen, within } from '@testing-library/react';
import TaskForm from './TaskForm';

jest.mock('./CompanyRecordSelect', () => ({ __esModule: true, default: () => null }));

const show = () => {
  const onClose = jest.fn();
  render(<TaskForm open mode="create" users={[]} companies={[]} onClose={onClose} onSave={jest.fn()} />);
  return onClose;
};

test('an untouched task window closes at once', () => {
  const onClose = show();
  fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
  expect(onClose).toHaveBeenCalledTimes(1);
});

test('typed work is only lost after a question, also with Escape', async () => {
  const onClose = show();
  fireEvent.change(screen.getByLabelText(/Task Title/), { target: { value: 'Call the hotel' } });
  fireEvent.keyDown(screen.getByRole('dialog'), { key: 'Escape' });
  const question = await screen.findByRole('dialog', { name: 'Discard your changes?' });
  expect(onClose).not.toHaveBeenCalled();
  fireEvent.click(within(question).getByRole('button', { name: 'Keep Editing' }));
  expect(onClose).not.toHaveBeenCalled();
  expect(screen.getByLabelText(/Task Title/)).toHaveValue('Call the hotel');
});

test('a click beside the window does not close it', () => {
  const onClose = show();
  fireEvent.click(document.querySelector('.MuiDialog-container')!);
  expect(onClose).not.toHaveBeenCalled();
});
