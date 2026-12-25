import { NoAnswerError } from './documentEmail';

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

/**
 * Every send goes through here. It is remembered from the start, so that a page loaded again in the middle of it knows
 * too, and forgotten once it was sent. A refusal says nothing about an earlier send: that reminder stays.
 */
export const trackSend = async <T>(kind: SendKind, id: string | undefined, send: () => T | Promise<T>): Promise<T> => {
  if (!id) return send();
  const key = `${kind}:${id}`;
  const before = unansweredSince(kind, id);
  rememberUnanswered(kind, id);
  try {
    const answer = await send();
    change((sends) => { delete sends[key]; });
    return answer;
  } catch (err) {
    if (!(err instanceof NoAnswerError)) {
      change((sends) => {
        if (before) sends[key] = before;
        else delete sends[key];
      });
    }
    throw err;
  }
};
