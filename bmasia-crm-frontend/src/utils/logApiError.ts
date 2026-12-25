/**
 * Log a failed request without the error object itself.
 *
 * An axios error carries the request's headers (the Authorization token) and, for saves,
 * the whole request body. Only the status, method, path and the server's own message are
 * printed. consoleHygiene.test.tsx fails when a raw error object is logged again.
 */
const MAX_MESSAGE = 200;

/** A refused delete also tells programs which request to make instead; people get the sentence without it. */
const withoutRequest = (text: string): string => text.replace(/: (?:PATCH|PUT|POST|DELETE) \/api\/\S+(?: \{[^}]*\})?/g, '');

const serverMessage = (data: unknown): string => {
  if (typeof data === 'string') return data.trim().startsWith('<') ? '' : withoutRequest(data);
  if (data && typeof data === 'object') {
    const d = data as Record<string, unknown>;
    for (const key of ['error', 'detail', 'message']) {
      if (typeof d[key] === 'string') return withoutRequest(d[key] as string);
    }
  }
  return '';
};

const pathOf = (url: unknown): string => {
  if (typeof url !== 'string' || !url) return '';
  try {
    return new URL(url, 'http://local').pathname;
  } catch {
    return url.split('?')[0];
  }
};

export const describeApiError = (err: unknown): string => {
  const e = err as any;
  if (e && typeof e === 'object' && (e.isAxiosError || e.response || e.config)) {
    const parts = [
      e.response?.status ? String(e.response.status) : (e.code || 'no response'),
      e.config?.method ? String(e.config.method).toUpperCase() : '',
      pathOf(e.config?.url),
      serverMessage(e.response?.data),
    ].filter(Boolean);
    return parts.join(' ').slice(0, MAX_MESSAGE);
  }
  if (err instanceof Error) return err.message.slice(0, MAX_MESSAGE);
  return String(err).slice(0, MAX_MESSAGE);
};

export const logApiError = (context: string, err: unknown): void => {
  // eslint-disable-next-line no-console
  console.error(context, describeApiError(err));
};

/** Django's answer to a refused form: { field: ['reason'] }. Reasons without a field come as non_field_errors. */
const fieldMessages = (data: unknown): string => {
  if (!data || typeof data !== 'object' || Array.isArray(data)) return '';
  return Object.entries(data as Record<string, unknown>)
    .filter(([, reasons]) => Array.isArray(reasons) && typeof reasons[0] === 'string')
    .map(([field, reasons]) => {
      const name = field.replace(/_/g, ' ');
      const reason = (reasons as string[])[0];
      return field === 'non_field_errors' ? reason : `${name.charAt(0).toUpperCase()}${name.slice(1)}: ${reason}`;
    })
    .join(' ');
};

/** The server's own explanation of a refused request (for example a refused delete), or the fallback. */
export const apiErrorMessage = (err: unknown, fallback: string): string => {
  const data = (err as any)?.response?.data;
  return serverMessage(data) || fieldMessages(data) || fallback;
};
