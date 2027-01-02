import React, { useEffect, useState } from 'react';
import { Alert, Button, Dialog, DialogActions, DialogContent, Typography } from '@mui/material';
import EmailSendDialog, { EmailSendData } from './EmailSendDialog';
import ApiService from '../services/api';
import { logApiError } from '../utils/logApiError';
import { Contact, Invoice, Quote } from '../types';

type SendDocumentDialogProps = {
  onClose: () => void;
  /** Gets the sentence that says who got the email. `warn`: show it as a warning until it is dismissed. */
  onSent: (result: string, warn?: boolean) => void;
  /** Opened because the server refused to choose the recipients: nobody is ticked. */
  chooseRecipients?: boolean;
} & ({ type: 'quote'; document: Quote } | { type: 'invoice' | 'receipt'; document: Invoice });

const SEND = {
  quote: (id: string, data: EmailSendData) => ApiService.sendQuoteEmail(id, data),
  invoice: (id: string, data: EmailSendData) => ApiService.sendInvoiceEmail(id, data),
  receipt: (id: string, data: EmailSendData) => ApiService.sendReceiptEmail(id, data),
};

const documentNumber = (props: SendDocumentDialogProps): string => {
  if (props.type === 'quote') return props.document.quote_number;
  return (props.type === 'receipt' && props.document.receipt_number) || props.document.invoice_number;
};

/**
 * Lets the user check the recipients and the text before a quote, invoice or receipt is emailed.
 *
 * Calling the send endpoint without recipients emails the customer's default contacts at once, so a button
 * that sends opens this instead.
 *
 * Contacts are kept together with the company they belong to, and only those of this document's company are
 * offered: neither the contacts of the document before nor an answer that arrives late can be ticked.
 */
const SendDocumentDialog: React.FC<SendDocumentDialogProps> = (props) => {
  const { type, document, onClose, onSent, chooseRecipients } = props;
  /** The answer for one company; without contacts when they could not be loaded. */
  const [answer, setAnswer] = useState<{ company: string; contacts?: Contact[] } | null>(null);

  useEffect(() => {
    let current = true;
    setAnswer(null);
    ApiService.getCompany(document.company)
      .then((company) => { if (current) setAnswer({ company: document.company, contacts: company.contacts || [] }); })
      .catch((err) => {
        logApiError('Failed to load the contacts to send to:', err);
        if (current) setAnswer({ company: document.company });
      });
    return () => { current = false; };
  }, [document.company]);

  if (answer?.company !== document.company) {
    return (
      <Dialog open onClose={onClose}>
        <DialogContent><Typography role="status">Loading the contacts of {document.company_name || 'the company'}…</Typography></DialogContent>
        <DialogActions><Button onClick={onClose}>Cancel</Button></DialogActions>
      </Dialog>
    );
  }
  if (!answer.contacts) {
    return (
      <Dialog open onClose={onClose}>
        <DialogContent>
          <Alert severity="error">The company's contacts could not be loaded, so nothing was sent. Please try again.</Alert>
        </DialogContent>
        <DialogActions><Button onClick={onClose}>Close</Button></DialogActions>
      </Dialog>
    );
  }

  return (
    <EmailSendDialog
      open
      onClose={onClose}
      documentType={type}
      documentId={document.id}
      documentNumber={documentNumber(props)}
      invoiceNumber={props.type === 'quote' ? undefined : props.document.invoice_number}
      companyName={document.company_name || ''}
      contacts={answer.contacts}
      chooseRecipients={chooseRecipients}
      onSendEmail={(data) => SEND[type](document.id, data)}
      onSendSuccess={onSent}
      documentDetails={props.type === 'quote'
        ? { currency: props.document.currency, totalValue: props.document.total_value, validUntil: props.document.valid_until }
        : { currency: props.document.currency, totalValue: props.document.total_amount }}
    />
  );
};

export default SendDocumentDialog;
