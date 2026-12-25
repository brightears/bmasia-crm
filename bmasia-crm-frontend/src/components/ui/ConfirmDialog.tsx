import React, { useEffect, useId, useState } from 'react';
import { Alert, Button, Dialog, DialogActions, DialogContent, DialogContentText, DialogTitle } from '@mui/material';
import { NoAnswerError } from '../../utils/documentEmail';
import { useSendAgain } from '../../hooks/useSendAgain';
import { forgetUnanswered, rememberUnanswered, SendKind } from '../../utils/unansweredSends';
import { apiErrorMessage, logApiError } from '../../utils/logApiError';

interface ConfirmDialogProps {
  open: boolean;
  title: React.ReactNode;
  children?: React.ReactNode;
  confirmLabel: string;
  cancelLabel?: string;
  /** Red for deleting; otherwise the normal main button. */
  destructive?: boolean;
  /** Set when confirming sends an email: which one, so that a send without an answer is not simply repeated. */
  sendKey?: { kind: SendKind; id?: string };
  /** When it rejects, the dialog stays open and says why. */
  onConfirm: () => Promise<unknown> | void;
  onClose: () => void;
}

/** Asks before something that is hard to undo. */
const ConfirmDialog: React.FC<ConfirmDialogProps> = ({ open, title, children, confirmLabel, cancelLabel = 'Cancel', destructive, sendKey, onConfirm, onClose }) => {
  const id = useId();
  const [working, setWorking] = useState(false);
  const [error, setError] = useState('');
  /** Set when an email may have gone out: then there is no second try here. */
  const [unanswered, setUnanswered] = useState(false);

  const sendAgain = useSendAgain(sendKey?.kind || 'campaign', sendKey?.id, open);

  useEffect(() => { if (open) { setError(''); setUnanswered(false); } }, [open]);

  const confirm = async () => {
    setWorking(true);
    setError('');
    try {
      await onConfirm();
      if (sendKey?.id) forgetUnanswered(sendKey.kind, sendKey.id);
      onClose();
    } catch (err) {
      logApiError(`${confirmLabel} failed:`, err);
      if (err instanceof NoAnswerError && sendKey?.id) rememberUnanswered(sendKey.kind, sendKey.id);
      setUnanswered(err instanceof NoAnswerError);
      setError(err instanceof NoAnswerError ? err.message : apiErrorMessage(err, 'That did not work. Please try again.'));
    } finally {
      setWorking(false);
    }
  };

  return (
    <Dialog open={open} onClose={working ? undefined : onClose} maxWidth="xs" fullWidth aria-labelledby={id}>
      <DialogTitle id={id} sx={{ overflowWrap: 'anywhere' }}>{title}</DialogTitle>
      <DialogContent>
        <DialogContentText component="div" sx={{ overflowWrap: 'anywhere' }}>{children}</DialogContentText>
        {!unanswered && sendAgain.notice}
        {error && <Alert severity="error" sx={{ mt: 2 }}>{error}</Alert>}
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose} disabled={working}>{unanswered ? 'Close' : cancelLabel}</Button>
        {!unanswered && <Button color={destructive ? 'error' : 'primary'} variant="contained" onClick={confirm} disabled={working || sendAgain.blocked}>
          {working ? 'Working…' : sendAgain.label(confirmLabel)}
        </Button>}
      </DialogActions>
    </Dialog>
  );
};

export default ConfirmDialog;
