import React, { useState, useEffect, useMemo } from 'react';
import {
  Dialog,
  DialogTitle,
  DialogContent,
  DialogActions,
  Button,
  TextField,
  FormGroup,
  FormControlLabel,
  Checkbox,
  Box,
  Typography,
  Alert,
  CircularProgress,
  Divider,
  Chip,
} from '@mui/material';
import {
  Email as EmailIcon,
  Send as SendIcon,
  Close as CloseIcon,
} from '@mui/icons-material';
import { Contact } from '../types';
import { defaultRecipients, DocumentKind, EMAIL_SETTING } from '../utils/defaultRecipients';
import { canBeEmailed, describeSend, NoAnswerError, SendAnswer } from '../utils/documentEmail';
import { trackSend } from '../utils/unansweredSends';
import { useSendAgain } from '../hooks/useSendAgain';
import { isTemporaryInvoiceNumber } from '../utils/invoiceNumber';
import MailSender from './MailSender';

export interface EmailSendData {
  recipients: string[];
  cc: string[];
  /** Left out to have the server use its standard subject and text. */
  subject?: string;
  body?: string;
}

interface EmailSendDialogProps {
  open: boolean;
  onClose: () => void;
  documentType: DocumentKind;
  documentId: string;
  documentNumber: string;
  /** For a receipt: the number of its invoice, which the receipt names. */
  invoiceNumber?: string;
  companyName: string;
  /** All contacts of the company; the dialog itself leaves out inactive ones and those without an address. */
  contacts: Contact[];
  /** Called with a sentence that says who got it. `warn`: not everyone did, or no answer came; show it until it is dismissed. */
  onSendSuccess: (result: string, warn?: boolean) => void;
  onSendEmail: (data: EmailSendData) => Promise<SendAnswer | void>;
  documentDetails?: {
    currency?: string;
    totalValue?: number;
    validUntil?: string;
    startDate?: string;
    endDate?: string;
  };
  /**
   * Send the server's standard email for the document (its subject, text and
   * attachment): only the recipients are chosen here, so the email cannot drift
   * from a normal send. Subject and message are not shown and not posted.
   */
  standardEmail?: boolean;
  /** Opened because the server refused to choose the recipients: nobody is ticked. */
  chooseRecipients?: boolean;
}

/** The contacts the picker offers: active contacts with an email address. Inactive ones are left out. */
export function pickableContacts(contacts: Contact[]): Contact[] {
  return contacts.filter(canBeEmailed);
}

const EmailSendDialog: React.FC<EmailSendDialogProps> = ({
  open,
  onClose,
  documentType,
  documentId,
  documentNumber,
  invoiceNumber,
  companyName,
  contacts: companyContacts,
  onSendSuccess,
  onSendEmail,
  documentDetails = {},
  standardEmail = false,
  chooseRecipients = false,
}) => {
  const contacts = useMemo(() => pickableContacts(companyContacts), [companyContacts]);
  const preselected = useMemo(() => (chooseRecipients ? [] : defaultRecipients(companyContacts, documentType)),
    [chooseRecipients, companyContacts, documentType]);
  const [selectedContacts, setSelectedContacts] = useState<string[]>([]);
  const [ccContacts, setCcContacts] = useState<string[]>([]);
  const [ccExternal, setCcExternal] = useState('');
  const [subject, setSubject] = useState('');
  const [body, setBody] = useState('');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  /** Set when some of the addresses did not get the email; the window then stays open to say so. */
  const [partial, setPartial] = useState('');
  const [unanswered, setUnanswered] = useState(false);
  const sendAgain = useSendAgain(documentType, documentId, open);

  // Initialize default values when dialog opens or document changes
  useEffect(() => {
    if (open) {
      // Also with no contacts: nobody ticked for the document before may stay ticked for this one.
      setSelectedContacts(preselected);

      // Reset CC
      setCcContacts([]);
      setCcExternal('');

      // Set default subject
      const subjectPrefix = documentType.charAt(0).toUpperCase() + documentType.slice(1);
      setSubject(`${subjectPrefix} ${documentNumber} from BMAsia Music`);

      // Set default body based on document type
      setBody(getDefaultEmailBody());

      // Reset error
      setError('');
      setPartial('');
      setUnanswered(false);
    }
  }, [open, documentType, documentNumber, companyName, preselected]);

  const getDefaultEmailBody = (): string => {
    const { currency, totalValue, validUntil, startDate, endDate } = documentDetails;

    switch (documentType) {
      case 'quote':
        return `Dear Valued Customer,

Please find attached quote ${documentNumber} for ${companyName}.

${totalValue ? `Total Amount: ${currency || 'USD'} ${formatCurrency(totalValue)}` : ''}
${validUntil ? `Valid Until: ${formatDate(validUntil)}` : ''}

If you have any questions, please don't hesitate to contact us.

Best regards,
BMAsia Music Team`;

      case 'contract':
        return `Dear Valued Customer,

Please find attached contract ${documentNumber} for ${companyName}.

${totalValue ? `Contract Value: ${currency || 'USD'} ${formatCurrency(totalValue)}` : ''}
${startDate && endDate ? `Contract Period: ${formatDate(startDate)} - ${formatDate(endDate)}` : ''}

Please review and sign at your earliest convenience.

Best regards,
BMAsia Music Team`;

      case 'invoice':
        return `Dear Valued Customer,

Please find attached invoice ${documentNumber} for ${companyName}.

${totalValue ? `Total Amount: ${currency || 'USD'} ${formatCurrency(totalValue)}` : ''}

Payment is requested at your earliest convenience.

Best regards,
BMAsia Music Team`;

      case 'receipt':
        return `Dear Valued Customer,

Thank you for your payment. Please find attached your Receipt/Tax Invoice ${documentNumber} for ${companyName}.

${totalValue ? `Amount Paid: ${currency || 'USD'} ${formatCurrency(totalValue)}` : ''}

If you have any questions, please don't hesitate to contact us.

Best regards,
BMAsia Music Team`;

      default:
        return '';
    }
  };

  const formatCurrency = (value: number): string => {
    return new Intl.NumberFormat('en-US', {
      minimumFractionDigits: 2,
      maximumFractionDigits: 2,
    }).format(value);
  };

  const formatDate = (dateString: string): string => {
    return new Date(dateString).toLocaleDateString('en-US', {
      year: 'numeric',
      month: 'long',
      day: 'numeric',
    });
  };

  const handleContactToggle = (email: string) => {
    setSelectedContacts(prev => {
      const newSelected = prev.includes(email)
        ? prev.filter(e => e !== email)
        : [...prev, email];
      // Remove from CC if being added to To
      if (newSelected.includes(email)) {
        setCcContacts(ccPrev => ccPrev.filter(e => e !== email));
      }
      return newSelected;
    });
  };

  const handleCcContactToggle = (email: string) => {
    setCcContacts(prev =>
      prev.includes(email)
        ? prev.filter(e => e !== email)
        : [...prev, email]
    );
  };

  // Contacts not selected as To recipients — available for CC
  const availableCcContacts = contacts.filter(
    c => !selectedContacts.includes(c.email)
  );

  const settingOffChip = (contact: Contact) => contact[EMAIL_SETTING[documentType].key] === false && (
    <Chip label={EMAIL_SETTING[documentType].offLabel} size="small" color="warning" variant="outlined" sx={{ ml: 1 }} />
  );

  const handleSend = async () => {
    // Validation
    if (selectedContacts.length === 0) {
      setError('Please select at least one recipient');
      return;
    }

    if (!standardEmail && !subject.trim()) {
      setError('Please enter a subject');
      return;
    }

    if (!standardEmail && !body.trim()) {
      setError('Please enter a message body');
      return;
    }

    // Parse and validate external CC emails
    const externalCcList = ccExternal
      .split(',')
      .map(e => e.trim())
      .filter(Boolean);
    const badCc = externalCcList.filter(e => !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(e));
    if (badCc.length > 0) {
      setError(`Not a valid CC address: ${badCc.join(', ')}. Nothing was sent.`);
      return;
    }

    const allCc = [...ccContacts, ...externalCcList];

    try {
      setLoading(true);
      setError('');

      // In standard mode no subject or message is posted: the server uses its standard ones.
      const answer = await trackSend(documentType, documentId, () => onSendEmail(standardEmail
        ? { recipients: selectedContacts, cc: allCc }
        : { recipients: selectedContacts, cc: allCc, subject: subject.trim(), body: body.trim() }));

      const name = documentType.charAt(0).toUpperCase() + documentType.slice(1);
      const result = describeSend(name, selectedContacts, answer);
      if (result.partial) {
        setPartial(result.text);
        return;
      }
      onSendSuccess(result.text);
      handleClose();
    } catch (err: any) {
      if (err instanceof NoAnswerError) {
        // Not "failed": the server may have sent it. No second Send here, only the way to find out.
        const kind = documentType === 'receipt' ? 'invoice' : documentType;
        setUnanswered(true);
        setPartial(`No answer came from the server. ${documentNumber} may or may not have been sent to ${[...selectedContacts, ...allCc].join(', ')}. Wait a minute and look at the email history of this ${kind} before sending it again.`);
        return;
      }
      if ((standardEmail && err.response?.data?.code !== 'number_needed') || err.response?.status >= 500) {
        // Never the server's raw text (a mail server's reply); the fixed message instead.
        setError(`Failed to send ${documentType}`);
        return;
      }
      setError(err.response?.data?.error || err.message || 'Failed to send email');
    } finally {
      setLoading(false);
    }
  };

  const handleClose = () => {
    if (!loading) {
      if (partial) onSendSuccess(partial, true);
      onClose();
    }
  };

  if (partial) {
    return (
      <Dialog open={open} onClose={handleClose} maxWidth="sm" fullWidth aria-labelledby="partly-sent-title">
        <DialogTitle id="partly-sent-title">{unanswered ? 'The email may have gone out' : 'Not everyone got the email'}</DialogTitle>
        <DialogContent><Alert severity="warning" sx={{ overflowWrap: 'anywhere' }}>{partial}</Alert></DialogContent>
        <DialogActions><Button variant="contained" onClick={handleClose}>Close</Button></DialogActions>
      </Dialog>
    );
  }

  const namedInvoice = documentType === 'invoice' ? documentNumber : documentType === 'receipt' ? invoiceNumber : undefined;
  if (namedInvoice !== undefined && isTemporaryInvoiceNumber(namedInvoice)) {
    return (
      <Dialog open={open} onClose={handleClose} maxWidth="sm" fullWidth aria-labelledby="number-needed-title">
        <DialogTitle id="number-needed-title">{documentType === 'receipt' ? 'The invoice of this receipt' : 'This invoice'} needs its QuickBooks number first</DialogTitle>
        <DialogContent>
          <Alert severity="warning" sx={{ mb: 2 }}>
            {namedInvoice || 'The empty number'} is a temporary number of the CRM{documentType === 'receipt' && ', and the receipt names it'}. Customers must not receive it.
          </Alert>
          <Typography variant="body2">
            1. Issue the invoice in QuickBooks.<br />
            2. Choose Edit here and put the QuickBooks number in "Invoice Number".<br />
            3. Send {documentType === 'receipt' ? 'the receipt' : 'it'}.
          </Typography>
        </DialogContent>
        <DialogActions><Button variant="contained" onClick={handleClose}>Close</Button></DialogActions>
      </Dialog>
    );
  }

  return (
    <Dialog
      open={open}
      onClose={handleClose}
      maxWidth="md"
      fullWidth
      PaperProps={{
        sx: {
          minHeight: '600px',
        },
      }}
    >
      <DialogTitle>
        <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
          <Box sx={{ display: 'flex', alignItems: 'center' }}>
            <EmailIcon sx={{ mr: 1, color: 'primary.main' }} />
            <Typography variant="h6">
              Send {documentType.charAt(0).toUpperCase() + documentType.slice(1)}
            </Typography>
          </Box>
          <Box>
            <Chip
              label={documentNumber}
              size="small"
              sx={{ mr: 1, bgcolor: 'primary.main', color: 'white', fontWeight: 600 }}
            />
          </Box>
        </Box>
      </DialogTitle>

      <Divider />

      <DialogContent>
        {error && (
          <Alert severity="error" sx={{ mb: 2 }} onClose={() => setError('')}>
            {error}
          </Alert>
        )}

        {sendAgain.notice}

        {documentType === 'contract' && /^(DRAFT-|C-)/.test(documentNumber) && (
          <Alert severity="info" sx={{ mb: 2 }}>
            {documentNumber} is a temporary number. The contract gets its real number when you send it, and the email
            and the PDF show that one.
          </Alert>
        )}

        {/* Company Info */}
        <Box sx={{ mb: 3, p: 2, bgcolor: 'grey.50', borderRadius: 1 }}>
          <Typography variant="body2" color="text.secondary">
            <strong>Company:</strong> {companyName}
          </Typography>
          <Typography variant="body2" color="text.secondary">
            <strong>Document:</strong> {documentNumber}
          </Typography>
        </Box>

        {/* Above the recipients, so nobody has to scroll to see who the email comes from */}
        {open && <MailSender sx={{ mb: 2 }} />}

        {/* To Recipients */}
        <Box sx={{ mb: 2 }}>
          <Typography variant="subtitle2" sx={{ mb: 1, fontWeight: 600 }}>
            To *
          </Typography>
          {contacts.length === 0 ? (
            <Alert severity="warning">
              This company has no active contact with an email address. Activate or add one before sending emails.
            </Alert>
          ) : (<>
            {/* It stays when somebody is ticked: the list must not move under a second click. */}
            {preselected.length === 0 && (
              <Alert severity="info" sx={{ mb: 1 }}>
                Nobody was ticked in advance: the contacts this {documentType} would go to have these emails switched off, or no address. Choose who gets it.
              </Alert>
            )}
            <FormGroup>
              {contacts.map((contact) => (
                <FormControlLabel
                  key={contact.id}
                  control={
                    <Checkbox
                      checked={selectedContacts.includes(contact.email)}
                      onChange={() => handleContactToggle(contact.email)}
                      disabled={loading}
                      sx={{
                        color: 'primary.main',
                        '&.Mui-checked': {
                          color: 'primary.main',
                        },
                      }}
                    />
                  }
                  label={
                    <Box>
                      <Typography variant="body2">
                        {contact.name} ({contact.email})
                      </Typography>
                      <Typography variant="caption" color="text.secondary">
                        {contact.contact_type}
                        {contact.title ? ` - ${contact.title}` : ''}
                      </Typography>
                      {settingOffChip(contact)}
                    </Box>
                  }
                />
              ))}
            </FormGroup>
          </>)}
        </Box>

        {/* CC Recipients */}
        <Box sx={{ mb: 3 }}>
          <Typography variant="subtitle2" sx={{ mb: 1, fontWeight: 600 }}>
            CC
          </Typography>

          {/* Company contacts available for CC */}
          {availableCcContacts.length > 0 && (
            <FormGroup>
              {availableCcContacts.map((contact) => (
                <FormControlLabel
                  key={contact.id}
                  control={
                    <Checkbox
                      checked={ccContacts.includes(contact.email)}
                      onChange={() => handleCcContactToggle(contact.email)}
                      disabled={loading}
                      size="small"
                      sx={{
                        color: '#90CAF9',
                        '&.Mui-checked': {
                          color: '#2196F3',
                        },
                      }}
                    />
                  }
                  label={
                    <Box>
                      <Typography variant="body2" sx={{ fontSize: '0.85rem' }}>
                        {contact.name} ({contact.email})
                      </Typography>
                      <Typography variant="caption" color="text.secondary">
                        {contact.contact_type}
                        {contact.title ? ` - ${contact.title}` : ''}
                      </Typography>
                      {settingOffChip(contact)}
                    </Box>
                  }
                />
              ))}
            </FormGroup>
          )}

          {/* External CC addresses */}
          <TextField
            fullWidth
            size="small"
            label="Additional CC emails"
            value={ccExternal}
            onChange={(e) => setCcExternal(e.target.value)}
            disabled={loading}
            placeholder="external@example.com, another@example.com"
            sx={{ mt: 1 }}
            helperText="Separate multiple emails with commas"
          />
        </Box>

        {standardEmail ? (
          <Alert severity="info" sx={{ mb: 2 }}>
            The standard {documentType} email is sent, with the PDF attached. Only the recipients are chosen here.
          </Alert>
        ) : (<>
        {/* Subject */}
        <Box sx={{ mb: 3 }}>
          <TextField
            fullWidth
            label="Subject *"
            value={subject}
            onChange={(e) => setSubject(e.target.value)}
            disabled={loading}
            variant="outlined"
            error={!subject.trim() && !!error}
          />
        </Box>

        {/* Body */}
        <Box sx={{ mb: 2 }}>
          <TextField
            fullWidth
            label="Message *"
            value={body}
            onChange={(e) => setBody(e.target.value)}
            disabled={loading}
            variant="outlined"
            multiline
            rows={12}
            error={!body.trim() && !!error}
            helperText="The document will be automatically attached as a PDF"
          />
        </Box>
        </>)}
      </DialogContent>

      <Divider />

      <DialogActions sx={{ p: 2 }}>
        <Button
          onClick={handleClose}
          disabled={loading}
          startIcon={<CloseIcon />}
        >
          Cancel
        </Button>
        <Button
          onClick={handleSend}
          variant="contained"
          disabled={loading || selectedContacts.length === 0 || sendAgain.blocked}
          startIcon={loading ? <CircularProgress size={20} /> : <SendIcon />}
          sx={{
            bgcolor: 'primary.main',
            '&:hover': {
              bgcolor: '#FF8C00',
            },
          }}
        >
          {loading ? 'Sending...' : sendAgain.label('Send Email')}
        </Button>
      </DialogActions>
    </Dialog>
  );
};

export default EmailSendDialog;
