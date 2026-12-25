import { useCallback, useEffect, useState } from 'react';

/**
 * Runs `load` whenever it changes (a new filter, page or search) and whenever the returned function is called.
 * `load` asks isCurrent() after every answer: false means the page has moved on and the answer must be dropped.
 * An action that finishes after the filters were changed reloads what is chosen now, not what was chosen then.
 */
export const useCurrentLoad = (load: (isCurrent: () => boolean) => Promise<void>): (() => void) => {
  const [version, setVersion] = useState(0);
  useEffect(() => {
    let current = true;
    load(() => current);
    return () => { current = false; };
  }, [load, version]);
  return useCallback(() => setVersion((v) => v + 1), []);
};
