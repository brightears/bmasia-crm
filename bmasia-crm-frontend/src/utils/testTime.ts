/**
 * For tests that open and close windows: call `inTestTime()` once at the top of the file.
 *
 * A window that closes takes a fifth of a second to go. Until then the page behind it is hidden from everybody, so
 * `getByRole` finds nothing there. `waitFor` gives up after one second on the real clock, and on a slow machine one look
 * at a large window took most of that second (CI, 25 Dec 2026). In test time every wait gets its twenty looks, and the
 * window closes between them, however slow the machine is.
 */
export const inTestTime = () => {
  beforeEach(() => { jest.useFakeTimers(); });
  afterEach(() => { jest.useRealTimers(); });
};
