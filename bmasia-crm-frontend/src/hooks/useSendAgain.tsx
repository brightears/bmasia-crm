import React, { useEffect, useMemo, useState } from 'react';
import { Alert, Checkbox, FormControlLabel } from '@mui/material';
import { formatDateTime } from '../theme';
import { SendKind, unansweredSince } from '../utils/unansweredSends';

/**
 * For every window that sends an email: when an earlier send of the same thing got no answer, `notice` says so, the
 * button reads "Send anyway" and stays off until the user has checked the email history.
 */
export const useSendAgain = (kind: SendKind, id: string | undefined, open: boolean) => {
  // Read when the window opens. A send that gets no answer while it is open is told by the window itself.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const since = useMemo(() => (open ? unansweredSince(kind, id) : ''), [kind, id, open]);
  const [checked, setChecked] = useState(false);
  useEffect(() => setChecked(false), [kind, id, open]);

  return {
    blocked: Boolean(since) && !checked,
    label: (normal: string) => (since ? 'Send anyway' : normal),
    notice: since ? (
      <Alert severity="warning" sx={{ my: 2 }}>
        An earlier send ({formatDateTime(since)}) got no answer, so the email may have gone out. Look at the email history first.
        <FormControlLabel
          sx={{ display: 'flex', mt: 0.5 }}
          control={<Checkbox size="small" checked={checked} onChange={(e) => setChecked(e.target.checked)} />}
          label="I have checked the email history and want to send it"
        />
      </Alert>
    ) : null,
  };
};
