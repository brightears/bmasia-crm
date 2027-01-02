import React, { useState } from 'react';
import { Alert, Button, Dialog, DialogActions, DialogContent, DialogTitle, Typography } from '@mui/material';
import { Invoice } from '../types';
import ApiService from '../services/api';
import { formatMoney } from '../theme';
import { apiErrorMessage, logApiError } from '../utils/logApiError';

/** Sent and unpaid: these can be cancelled on screen. A draft is deleted instead; a paid invoice stays. */
export const canCancelInvoice = (invoice?: Invoice | null): boolean =>
  invoice?.status === 'Sent' || invoice?.status === 'Overdue';

interface CancelInvoiceDialogProps {
  invoice: Invoice;
  onClose: () => void;
  onCancelled: () => void;
  /** The server refused or gave no answer: the page should load the invoice again. */
  onRefused: () => void;
}

const CancelInvoiceDialog: React.FC<CancelInvoiceDialogProps> = ({ invoice, onClose, onCancelled, onRefused }) => {
  const [working, setWorking] = useState(false);
  const [error, setError] = useState('');

  const confirm = async () => {
    setWorking(true);
    setError('');
    try {
      await ApiService.cancelInvoice(invoice.id);
      onCancelled();
    } catch (err) {
      logApiError('Failed to cancel the invoice:', err);
      setError(apiErrorMessage(err, 'The invoice could not be cancelled.'));
      onRefused();
    } finally {
      setWorking(false);
    }
  };

  return (
    <Dialog open onClose={() => { if (!working) onClose(); }} maxWidth="sm" fullWidth aria-labelledby="cancel-invoice-title">
      <DialogTitle id="cancel-invoice-title">Cancel invoice {invoice.invoice_number}?</DialogTitle>
      <DialogContent>
        {error && <Alert severity="error" sx={{ mb: 2 }}>{error}</Alert>}
        <Typography sx={{ mb: 2 }}>
          {invoice.company_name} · {formatMoney(invoice.total_amount, invoice.currency)}
        </Typography>
        <Typography variant="body2">
          The invoice stays in the list as Cancelled and no longer counts as owed. The customer gets no email about it,
          and QuickBooks is not changed: cancel it there as well. Only an administrator can reopen it.
        </Typography>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose} disabled={working}>Keep invoice</Button>
        {!error && <Button color="error" variant="contained" onClick={confirm} disabled={working}>Cancel invoice</Button>}
      </DialogActions>
    </Dialog>
  );
};

export default CancelInvoiceDialog;
