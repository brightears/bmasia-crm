import React, { useState } from 'react';
import { Alert, Button, Dialog, DialogActions, DialogContent, DialogTitle, TextField, Typography } from '@mui/material';
import { Contract } from '../types';
import ApiService from '../services/api';
import { apiErrorMessage, logApiError } from '../utils/logApiError';
import { bangkokToday } from './MarkPaidDialog';

interface MarkSignedDialogProps {
  contract: Contract;
  onClose: () => void;
  onSigned: () => void;
}

/** "Mark as Signed": asks for the day on the signed copy, so the contract is never Active without it. */
const MarkSignedDialog: React.FC<MarkSignedDialogProps> = ({ contract, onClose, onSigned }) => {
  const today = bangkokToday();
  const [signedDate, setSignedDate] = useState(contract.signed_date || today);
  const [working, setWorking] = useState(false);
  const [error, setError] = useState('');
  const problem = !signedDate ? 'Enter the date the contract was signed.'
    : signedDate > today ? 'The signing date cannot be in the future (Bangkok date).' : '';

  const save = async () => {
    setWorking(true);
    setError('');
    try {
      await ApiService.updateContract(contract.id, { status: 'Active', signed_date: signedDate });
      onSigned();
    } catch (err) {
      logApiError('Failed to mark the contract as signed:', err);
      setError(apiErrorMessage(err, 'The contract could not be marked as signed.'));
      setWorking(false);
    }
  };

  return (
    <Dialog open onClose={() => { if (!working) onClose(); }} maxWidth="xs" fullWidth aria-labelledby="mark-signed-title">
      <DialogTitle id="mark-signed-title">Mark as signed</DialogTitle>
      <DialogContent>
        {error && <Alert severity="error" sx={{ mb: 2 }}>{error}</Alert>}
        <Typography variant="body2" sx={{ mb: 2 }}>{contract.contract_number} becomes Active.</Typography>
        <TextField
          label="Date signed" type="date" value={signedDate} onChange={(e) => setSignedDate(e.target.value)}
          inputProps={{ max: today }} InputLabelProps={{ shrink: true }} error={Boolean(problem)}
          helperText={problem || 'The date on the signed copy.'} required fullWidth
        />
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose} disabled={working}>Cancel</Button>
        <Button variant="contained" onClick={save} disabled={working || Boolean(problem)}>Mark as signed</Button>
      </DialogActions>
    </Dialog>
  );
};

export default MarkSignedDialog;
