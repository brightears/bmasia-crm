import React from 'react';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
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
const dateInput = (label: string) => screen.getByRole('group', { name: label }).parentElement!.querySelector('input')!;
const typeDate = (label: string, value: string) => fireEvent.change(dateInput(label), { target: { value } });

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
    typeDate('Follow-up 1 sent', '2 Nov 2026');
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(onClose).toHaveBeenCalled());
    expect(save).toHaveBeenCalledWith('c-1', 'v1', { followup_1_on: '2026-11-02' });
    expect(onSaved).toHaveBeenCalledWith('c-1', stored);
  });

  it('empties a date with null', async () => {
    save.mockResolvedValue(tracking());
    const { onClose } = open(tracking({ followup_1_on: '2026-11-02', version: 'v1' }));
    typeDate('Follow-up 1 sent', '');
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(onClose).toHaveBeenCalled());
    expect(save).toHaveBeenCalledWith('c-1', 'v1', { followup_1_on: null });
  });

  it('asks for the reminder only when the term renews by itself', () => {
    open();
    expect(screen.queryByRole('group', { name: 'Auto-renewal reminder sent' })).toBeNull();
    open(tracking(), { auto_renew: true });
    expect(screen.getByRole('group', { name: 'Auto-renewal reminder sent' })).toBeInTheDocument();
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
    expect(dateInput('Follow-up 1 sent')).toHaveValue('03 Nov 2026');
    expect(onSaved).toHaveBeenCalledWith('c-1', theirs);
    save.mockResolvedValue(tracking());
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(save).toHaveBeenLastCalledWith('c-1', 'v2', { remark: 'Mine' }));
  });

  it('shows why the server refused', async () => {
    save.mockRejectedValue({ response: { status: 422, data: { code: 'gap', detail: 'Follow-up 2 needs the date of Follow-up 1 first' } } });
    open();
    typeDate('Follow-up 2 sent', '2 Nov 2026');
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    expect(await screen.findByText('Follow-up 2 needs the date of Follow-up 1 first')).toBeInTheDocument();
  });

  it.each([
    [400, { code: 'invalid', field: 'followup_2_on', problem: 'future', detail: 'followup_2_on is in the future; only what was sent is noted' },
      '“Follow-up 2 sent” is in the future. Note only what has already been sent.'],
    [400, { code: 'invalid', field: 'followup_2_on', problem: 'too_early', detail: 'followup_2_on is too long ago' },
      '“Follow-up 2 sent” is too long ago. Check the year.'],
    [422, { code: 'gap', field: 'followup_2_on', detail: 'Follow-up 2 needs the date of Follow-up 1 first' }, 'Fill in “Follow-up 1 sent” first.'],
    [422, { code: 'order', field: 'followup_2_on', detail: 'Follow-up 2 is before Follow-up 1' }, '“Follow-up 2 sent” is before “Follow-up 1 sent”.'],
  ])('puts a refused date next to its field, in plain words (%i %j)', async (status, data, text) => {
    save.mockRejectedValue({ response: { status, data } });
    open();
    typeDate('Follow-up 2 sent', '2 Nov 2026');
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    expect(await screen.findByText(text)).toHaveClass('MuiFormHelperText-root');
    expect(screen.getByText(text).closest('.MuiFormControl-root')).toContainElement(dateInput('Follow-up 2 sent'));
    expect(document.body).not.toHaveTextContent('followup_2_on');
    typeDate('Follow-up 2 sent', '1 Nov 2026');
    expect(screen.queryByText(text)).toBeNull();
  });

  it('never shows the name of a field as the API has it', async () => {
    save.mockRejectedValue({ response: { status: 400, data: { code: 'invalid', detail: 'followup_2_on is too long ago' } } });
    open();
    typeDate('Follow-up 2 sent', '2 Nov 2026');
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    expect(await screen.findByText('“Follow-up 2 sent” is too long ago')).toBeInTheDocument();
  });

  it('shows dates day first with the month in letters', () => {
    open(tracking({ followup_1_on: '2026-11-02' }));
    expect(dateInput('Follow-up 1 sent')).toHaveValue('02 Nov 2026');
  });

  it('points out a date that is long ago, and still lets it be saved', () => {
    open(tracking({ followup_1_on: '2026-01-05' }));
    expect(screen.queryByText(/More than six months ago/)).toBeNull();
    typeDate('Follow-up 2 sent', '12 Mar 2026');
    expect(screen.getByText('More than six months ago. Check the day and month.')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Save' })).toBeEnabled();
  });

  it.each([
    ['in an empty field', null, 'Day', 'ArrowUp'],
    ['left of a stored date', '2026-11-02', 'Month', 'Delete'],
  ])('does not save a date that is not complete: %s', async (_case, stored, part, key) => {
    const { onClose } = open(tracking({ followup_1_on: stored, version: 'v1' }));
    fireEvent.change(screen.getByLabelText('Remark'), { target: { value: 'Call again' } });
    const section = within(screen.getByRole('group', { name: 'Follow-up 1 sent' })).getByRole('spinbutton', { name: part });
    act(() => section.focus());
    fireEvent.keyDown(section, { key });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    expect(screen.getByText('“Follow-up 1 sent” is not a complete date.')).toBeInTheDocument();
    expect(save).not.toHaveBeenCalled();
    expect(onClose).not.toHaveBeenCalled();
  });

  it('asks before typed text is lost, and a click beside the window does nothing', async () => {
    const { onClose } = open();
    fireEvent.change(screen.getByLabelText('Remark'), { target: { value: 'Call again' } });
    fireEvent.click(document.querySelector('.MuiDialog-container')!);
    expect(onClose).not.toHaveBeenCalled();
    fireEvent.keyDown(screen.getByRole('dialog'), { key: 'Escape' });
    const question = await screen.findByRole('dialog', { name: 'Discard your changes?' });
    expect(onClose).not.toHaveBeenCalled();
    fireEvent.click(within(question).getByRole('button', { name: 'Keep Editing' }));
    expect(screen.getByLabelText('Remark')).toHaveValue('Call again');
    fireEvent.click(screen.getByRole('button', { name: 'Cancel', hidden: true }));
    fireEvent.click(await screen.findByRole('button', { name: 'Discard' }));
    await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
  });

  it('asks for a typed date too, and not when nothing differs from what is stored', async () => {
    const { onClose } = open(tracking({ followup_1_on: '2026-11-02' }));
    typeDate('Follow-up 1 sent', '3 Nov 2026');
    fireEvent.keyDown(screen.getByRole('dialog'), { key: 'Escape' });
    fireEvent.click(await screen.findByRole('button', { name: 'Keep Editing' }));
    expect(onClose).not.toHaveBeenCalled();
    await waitFor(() => expect(screen.queryByText('Discard your changes?')).toBeNull());
    typeDate('Follow-up 1 sent', '2 Nov 2026');
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it.each([['Sam Tester', 'by Sam Tester'], ['', 'by sam.t'], [undefined, 'by sam.t']])('names who changed it last (name %j)', (name, shown) => {
    open(tracking({ updated_at: '2026-11-02T03:00:00Z', updated_by: 'sam.t', updated_by_name: name }));
    expect(screen.getByText(/^Last changed on/)).toHaveTextContent(shown);
  });
});
