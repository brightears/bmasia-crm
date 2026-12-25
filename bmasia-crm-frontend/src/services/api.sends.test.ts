import ApiService from './api';
import { authApi } from './authService';
import { NoAnswerError } from '../utils/documentEmail';

jest.mock('./authService', () => ({ __esModule: true, authApi: { get: jest.fn(), post: jest.fn() }, default: {} }));

const post = (authApi as any).post as jest.Mock;
const mail = { recipients: ['a@example.com'], cc: [] };
const api = ApiService as any;
const SENDS: Array<[string, () => Promise<any>]> = [
  ['quote', () => api.sendQuoteEmail('1', mail)],
  ['quote, standard', () => api.sendQuote('1')],
  ['contract', () => api.sendContractEmail('1', mail)],
  ['invoice', () => api.sendInvoiceEmail('1', mail)],
  ['invoice, after saving', () => api.sendInvoice('1')],
  ['receipt', () => api.sendReceiptEmail('1', mail)],
  ['payment with receipt', () => api.markInvoicePaid('1', { send_receipt: true })],
  ['campaign', () => api.sendCampaign('1')],
  ['sequence step', () => api.sendSequenceStepNow('1')],
  ['AI draft', () => api.approveAIEmailDraft('1')],
  ['AI draft, edited', () => api.editAndApproveAIEmailDraft('1', { subject: 's', body_html: 'b' })],
  ['win-back email', () => api.approveWinBack('1', { subject: 's', body_html: 'b' })],
];

// The other requests give up after 10 seconds. Making a PDF and handing over an email can take longer.
test.each(SENDS)('sending waits a minute for the server: %s', async (_name, send) => {
  post.mockReset().mockResolvedValue({ data: {} });
  await send();
  expect(post.mock.calls[0][2]).toMatchObject({ timeout: 60000 });
});

test.each(SENDS)('no answer is not the same as "not sent": %s', async (_name, send) => {
  for (const unanswered of [{ code: 'ECONNABORTED', message: 'timeout of 60000ms exceeded' }, { code: 'ERR_NETWORK', message: 'Network Error' }, { response: { status: 502, data: '<html>' } }, { response: { status: 504 } }]) {
    post.mockReset().mockRejectedValue(Object.assign(new Error('x'), unanswered));
    // eslint-disable-next-line no-await-in-loop
    await expect(send()).rejects.toBeInstanceOf(NoAnswerError);
  }
  const refused = Object.assign(new Error('x'), { response: { status: 400, data: { reason: 'refused' } } });
  post.mockReset().mockRejectedValue(refused);
  await expect(send()).rejects.toBe(refused);
});
