/**
 * Emails whose sending got no answer from the server, so they may have gone out. Remembered for this browser tab, by
 * kind and id only, so that opening the document again does not offer a plain second send.
 */
export type SendKind = 'quote' | 'contract' | 'invoice' | 'receipt' | 'campaign' | 'draft' | 'step' | 'winback';

const KEY = 'unanswered_sends';
const read = (): Record<string, string> => {
  try {
    return JSON.parse(sessionStorage.getItem(KEY) || '{}');
  } catch {
    return {};
  }
};
const change = (edit: (sends: Record<string, string>) => void) => {
  const sends = read();
  edit(sends);
  try {
    sessionStorage.setItem(KEY, JSON.stringify(sends));
  } catch {
    // A full or blocked storage only loses the reminder.
  }
};

/** When the unanswered send was tried, or '' when there is none. */
export const unansweredSince = (kind: SendKind, id?: string): string => (id && read()[`${kind}:${id}`]) || '';
export const rememberUnanswered = (kind: SendKind, id: string) => change((sends) => { sends[`${kind}:${id}`] = new Date().toISOString(); });
/** After any send that got an answer. */
export const forgetUnanswered = (kind: SendKind, id: string) => change((sends) => { delete sends[`${kind}:${id}`]; });
