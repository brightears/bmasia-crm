import { useCallback, useRef } from 'react';

/**
 * For a list page whose last row was deleted: the server answers 404 ("Invalid page"). The returned function
 * then opens the page before it, never one beyond the last known page, and returns true. False: another failure.
 */
export const useMissingPage = (count: number, size: number, goTo: (page: number) => void) => {
  const latest = useRef({ count, size, goTo });
  latest.current = { count, size, goTo };
  return useCallback((err: any, page: number): boolean => {
    if (err?.response?.status !== 404 || page === 0) return false;
    const now = latest.current;
    now.goTo(Math.min(page - 1, Math.max(0, Math.ceil(now.count / now.size) - 1)));
    return true;
  }, []);
};
