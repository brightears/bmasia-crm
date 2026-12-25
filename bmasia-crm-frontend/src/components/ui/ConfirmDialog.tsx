import React, { useEffect, useId, useState } from 'react';
import { Alert, Button, Dialog, DialogActions, DialogContent, DialogContentText, DialogTitle } from '@mui/material';
import { apiErrorMessage, logApiError } from '../../utils/logApiError';

interface ConfirmDialogProps {
  open: boolean;
  title: React.ReactNode;
  children?: React.ReactNode;
  confirmLabel: string;
  cancelLabel?: string;
  /** Red for deleting; otherwise the normal main button. */
  destructive?: boolean;
  /** When it rejects, the dialog stays open and says why. */
  onConfirm: () => Promise<unknown> | void;
  onClose: () => void;
}

/** Asks before something that is hard to undo. */
const ConfirmDialog: React.FC<ConfirmDialogProps> = ({ open, title, children, confirmLabel, cancelLabel = 'Cancel', destructive, onConfirm, onClose }) => {
  const id = useId();
  const [working, setWorking] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => { if (open) setError(''); }, [open]);

  const confirm = async () => {
    setWorking(true);
    setError('');
    try {
      await onConfirm();
      onClose();
    } catch (err) {
      logApiError(`${confirmLabel} failed:`, err);
      setError(apiErrorMessage(err, 'That did not work. Please try again.'));
    } finally {
      setWorking(false);
    }
  };

  return (
    <Dialog open={open} onClose={working ? undefined : onClose} maxWidth="xs" fullWidth aria-labelledby={id}>
      <DialogTitle id={id} sx={{ overflowWrap: 'anywhere' }}>{title}</DialogTitle>
      <DialogContent>
        <DialogContentText component="div" sx={{ overflowWrap: 'anywhere' }}>{children}</DialogContentText>
        {error && <Alert severity="error" sx={{ mt: 2 }}>{error}</Alert>}
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose} disabled={working}>{cancelLabel}</Button>
        <Button color={destructive ? 'error' : 'primary'} variant="contained" onClick={confirm} disabled={working}>
          {working ? 'Working…' : confirmLabel}
        </Button>
      </DialogActions>
    </Dialog>
  );
};

export default ConfirmDialog;
