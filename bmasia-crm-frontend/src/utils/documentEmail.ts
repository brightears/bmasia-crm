import { Contact } from '../types';

/** Contacts who can be written to: not marked as having left, and with an address. The same rule as in the send window's own list. */
export const canBeEmailed = (contact: Contact): boolean => Boolean(contact.email) && contact.is_active !== false;

/** The answer of the endpoints that send a quote, contract, invoice or receipt. The newest attempt per address comes first. */
export interface SendAnswer {
  message?: string;
  email_details?: { to_email: string; status: string }[];
}
export interface SendResult {
  text: string;
  /** At least one address did not get the email. */
  partial: boolean;
}

/** Tells who got the email. The server answers "sent" as soon as one of the addresses worked. */
export const describeSend = (documentName: string, recipients: string[], answer?: SendAnswer | void): SendResult => {
  const details = (answer && answer.email_details) || [];
  const failed = recipients.filter((address) => {
    const latest = details.find((d) => d.to_email.toLowerCase() === address.toLowerCase());
    return latest?.status === 'failed' || latest?.status === 'bounced';
  });
  const sent = recipients.filter((address) => !failed.includes(address));
  if (failed.length > 0) {
    return { partial: true, text: `${documentName} ${sent.length ? `sent to ${sent.join(', ')}, but ` : ''}not delivered to ${failed.join(', ')}.` };
  }
  // For contracts and receipts the server gives only the number of addresses that worked.
  const count = Number(/ to (\d+) recipient/.exec((answer && answer.message) || '')?.[1] ?? recipients.length);
  if (count < recipients.length) {
    return { partial: true, text: `${documentName} sent to only ${count} of ${recipients.length} addresses (${recipients.join(', ')}). The company's email history shows which one failed.` };
  }
  return { partial: false, text: `${documentName} sent to ${recipients.join(', ')}` };
};

/** A request that sends an email got no answer: the email may have gone out all the same, so it is never "not sent". */
export class NoAnswerError extends Error {
  constructor() {
    super('No answer came from the server. The email may have gone out all the same: check before sending it again.');
    this.name = 'NoAnswerError';
    Object.setPrototypeOf(this, NoAnswerError.prototype);
  }
}

/** Timed out, connection lost, or the web host gave up waiting for the server (502 and 504). */
export const isUnanswered = (error: any): boolean => (error?.response
  ? error.response.status === 502 || error.response.status === 504
  : ['ECONNABORTED', 'ETIMEDOUT', 'ERR_NETWORK'].includes(error?.code));

/** A save without an answer: never "was not saved". Saving a new record again could make it exist twice. */
export const maybeSavedMessage = (name: string, isNew: boolean): string => `No answer came from the server. ${name} may have been saved all the same. `
  + `Check the list before you save again${isNew ? ', or it could exist twice' : ''}.`;
