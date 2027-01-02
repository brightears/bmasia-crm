import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { RenewalNotes, RenewalNotesDialog } from './RenewalNotes';
import { RenewalRow, RenewalTracking, saveRenewalTracking } from '../services/renewals';

jest.mock('../services/renewals', () => ({ __esModule: true, saveRenewalTracking: jest.fn() }));
const save = saveRenewalTracking as jest.Mock;

const tracking = (over: Partial<RenewalTracking> = {}): RenewalTracking => ({
  reminder_sent_on: null, followup_1_on: null, followup_2_on: null, followup_3_on: null, followup_4_on: null,
  music_off_on: null, remark: '', updated_at: null, updated_by: '', version: 'new', ...over,
});
const row = (t: RenewalTracking | undefined, over: object = {}) => ({
  contract_id: 'c-1', company: 'Fixture Hotel', contract_number: 'HK-CT99001', end_date: '2026-11-20', auto_renew: false,
  renewal: { state: 'sent' }, tracking: t, ...over,
}) as unknown as RenewalRow;

beforeEach(() => save.mockReset());

describe('in the list', () => {
  it('shows the last follow-up and the remark', () => {
    render(<RenewalNotes row={row(tracking({ followup_1_on: '2026-11-02', followup_2_on: '2026-11-09', remark: 'New GM' }))} onEdit={jest.fn()} />);
    expect(screen.getByText('Follow-up 2: 9 Nov 2026')).toBeInTheDocument();
    expect(screen.getByText('New GM')).toBeInTheDocument();
  });

  it('shows nothing for a server without follow-ups, and for a closed placeholder', () => {
    const { container, rerender } = render(<RenewalNotes row={row(undefined)} onEdit={jest.fn()} />);
    expect(container).toBeEmptyDOMElement();
    rerender(<RenewalNotes row={row(tracking(), { renewal: { state: 'placeholder' } })} onEdit={jest.fn()} />);
    expect(container).toBeEmptyDOMElement();
  });
});

describe('the window', () => {
  const open = (t = tracking(), over = {}) => {
    const onSaved = jest.fn();
    const onClose = jest.fn();
    render(<RenewalNotesDialog row={row(t, over)} today="2026-11-18" onClose={onClose} onSaved={onSaved} />);
    return { onSaved, onClose };
  };

  it('sends only what changed, with the version it read', async () => {
    const stored = tracking({ followup_1_on: '2026-11-02', version: 'v2' });
    save.mockResolvedValue(stored);
    const { onSaved, onClose } = open(tracking({ remark: 'Keep', version: 'v1' }));
    expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled();
    fireEvent.change(screen.getByLabelText('Follow-up 1 sent'), { target: { value: '2026-11-02' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(onClose).toHaveBeenCalled());
    expect(save).toHaveBeenCalledWith('c-1', 'v1', { followup_1_on: '2026-11-02' });
    expect(onSaved).toHaveBeenCalledWith('c-1', stored);
  });

  it('empties a date with null', async () => {
    save.mockResolvedValue(tracking());
    const { onClose } = open(tracking({ followup_1_on: '2026-11-02', version: 'v1' }));
    fireEvent.change(screen.getByLabelText('Follow-up 1 sent'), { target: { value: '' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(onClose).toHaveBeenCalled());
    expect(save).toHaveBeenCalledWith('c-1', 'v1', { followup_1_on: null });
  });

  it('asks for the reminder only when the term renews by itself', () => {
    open();
    expect(screen.queryByLabelText('Auto-renewal reminder sent')).toBeNull();
    open(tracking(), { auto_renew: true });
    expect(screen.getByLabelText('Auto-renewal reminder sent')).toBeInTheDocument();
  });

  it('keeps what was typed and shows what somebody else noted meanwhile', async () => {
    const theirs = tracking({ followup_1_on: '2026-11-03', remark: 'Theirs', updated_by: 'nikki', version: 'v2' });
    save.mockRejectedValueOnce({ response: { status: 409, data: { code: 'changed', current: theirs } } });
    const { onSaved, onClose } = open(tracking({ version: 'v1' }));
    fireEvent.change(screen.getByLabelText('Remark'), { target: { value: 'Mine' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    expect(await screen.findByText(/nikki changed this.*the remark is now “Theirs”/)).toBeInTheDocument();
    expect(onClose).not.toHaveBeenCalled();
    expect(screen.getByLabelText('Remark')).toHaveValue('Mine');
    expect(screen.getByLabelText('Follow-up 1 sent')).toHaveValue('2026-11-03');
    expect(onSaved).toHaveBeenCalledWith('c-1', theirs);
    save.mockResolvedValue(tracking());
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(save).toHaveBeenLastCalledWith('c-1', 'v2', { remark: 'Mine' }));
  });

  it('shows why the server refused', async () => {
    save.mockRejectedValue({ response: { status: 422, data: { code: 'gap', detail: 'Follow-up 2 needs the date of Follow-up 1 first' } } });
    open();
    fireEvent.change(screen.getByLabelText('Follow-up 2 sent'), { target: { value: '2026-11-02' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    expect(await screen.findByText('Follow-up 2 needs the date of Follow-up 1 first')).toBeInTheDocument();
  });
});
