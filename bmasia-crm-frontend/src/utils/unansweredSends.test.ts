// What is remembered about an email while it is sent and after. Invented ids only.
import { NoAnswerError } from './documentEmail';
import { rememberUnanswered, trackSend, unansweredSince } from './unansweredSends';

beforeEach(() => sessionStorage.clear());
const since = () => unansweredSince('invoice', 'i-1');

test('a page that is loaded again in the middle of a send still knows about it', () => {
  trackSend('invoice', 'i-1', () => new Promise(() => {}));
  expect(since()).not.toBe('');
  expect(unansweredSince('invoice', 'i-2')).toBe('');
});

test('an answer settles it, no answer does not', async () => {
  await expect(trackSend('invoice', 'i-1', () => Promise.reject(new NoAnswerError()))).rejects.toThrow();
  expect(since()).not.toBe('');
  await expect(trackSend('invoice', 'i-1', async () => 'sent')).resolves.toBe('sent');
  expect(since()).toBe('');
});

test('a refusal leaves no reminder of its own, and keeps the one of an earlier send', async () => {
  const refused = () => Promise.reject(new Error('refused'));
  await expect(trackSend('invoice', 'i-1', refused)).rejects.toThrow('refused');
  expect(since()).toBe('');
  rememberUnanswered('invoice', 'i-1');
  const before = since();
  await expect(trackSend('invoice', 'i-1', refused)).rejects.toThrow('refused');
  expect(since()).toBe(before);
});

test('without an id it only sends', async () => {
  await expect(trackSend('campaign', undefined, async () => 'sent')).resolves.toBe('sent');
  expect(sessionStorage.length).toBe(0);
});
