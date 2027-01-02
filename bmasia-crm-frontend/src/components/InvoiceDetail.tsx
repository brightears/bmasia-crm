import React, { useState, useEffect, useRef } from 'react';
import {
  Dialog,
  DialogTitle,
  DialogContent,
  DialogActions,
  Button,
  Box,
  Typography,
  Paper,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  Chip,
  Divider,
  IconButton,
  Alert,
  GridLegacy as Grid,
  Card,
  CardContent,
  List,
  ListItem,
  ListItemIcon,
  ListItemText,
} from '@mui/material';
import {
  Close,
  Send,
  GetApp,
  Visibility,
  Payment,
  Receipt,
  Business,
  Schedule,
  Description,
  CheckCircle,
  Cancel,
  Email,
} from '@mui/icons-material';
import { Invoice, EmailLogEntry } from '../types';
import ApiService, { MarkInvoicePaidResult } from '../services/api';
import SendDocumentDialog from './SendDocumentDialog';
import CancelInvoiceDialog, { canCancelInvoice } from './CancelInvoiceDialog';
import MarkPaidDialog, { describeMarkPaidResult } from './MarkPaidDialog';
import { formatDate as formatDisplayDate, formatMoney } from '../theme';
import { useAuth } from '../contexts/AuthContext';
import { canDo } from '../utils/access';

interface InvoiceDetailProps {
  open: boolean;
  onClose: () => void;
  invoice: Invoice | null;
  onInvoiceUpdate: () => void;
}

const InvoiceDetail: React.FC<InvoiceDetailProps> = ({
  open,
  onClose,
  invoice: givenInvoice,
  onInvoiceUpdate,
}) => {
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [success, setSuccess] = useState('');
  /** About one document or email; it stays until it is dismissed, also when the list is loaded again. */
  const [warning, setWarning] = useState('');
  /** Which email the send window is open for. It loads the contacts itself, for this invoice's company only. */
  // A new object each time, so that a send that finishes late closes only its own window.
  const [sendWindow, setSendWindow] = useState<{ type: 'invoice' | 'receipt' } | null>(null);
  const closeSendWindow = () => setSendWindow((current) => (current === sendWindow ? null : current));
  const [emailLogs, setEmailLogs] = useState<EmailLogEntry[]>([]);

  // The invoice whose receipt found nobody to go to when the payment was recorded.
  const [receiptRefusedFor, setReceiptRefusedFor] = useState<string | null>(null);

  // Record payment ("Mark as Paid"): the dialog asks whether to email the receipt.
  const [markPaidOpen, setMarkPaidOpen] = useState(false);
  const [cancelOpen, setCancelOpen] = useState(false);
  // Recording payments is for Finance and Admin (role table in utils/access.ts).
  const canRecordPayment = canDo(useAuth().user, 'invoice-money');

  // This window stays in place while one invoice after the other is shown in it: nothing of the invoice before stays.
  const invoiceId = givenInvoice?.id;
  // The page hands over a row of its list, which may be old. The invoice is loaded again when the window opens and
  // after a change here, and shown as it is now.
  const [freshInvoice, setFreshInvoice] = useState<Invoice | null>(null);
  const invoice = freshInvoice && freshInvoice.id === invoiceId ? freshInvoice : givenInvoice;
  const [refresh, setRefresh] = useState<'done' | 'running' | 'failed'>('running');
  const lastRefresh = useRef(0);
  // Until then the buttons that send or record something stay off: they could do it twice, or for another company.
  const mayBeOutdated = loading || refresh !== 'done';
  useEffect(() => { setFreshInvoice(null); }, [givenInvoice]);
  useEffect(() => {
    lastRefresh.current += 1;
    setFreshInvoice(null);
    setMarkPaidOpen(false);
    setCancelOpen(false);
    setSendWindow(null);
    setEmailLogs([]);
    setSuccess('');
    setWarning('');
    setError('');
    setLoading(false);
    if (open && invoiceId) reloadInvoice(invoiceId);
  }, [open, invoiceId]);

  const shownInvoice = useRef(invoiceId);
  shownInvoice.current = invoiceId;
  const loadEmailLogs = (id: string) => ApiService.getEmailLogs({ invoice: id })
    .then((logs) => { if (shownInvoice.current === id) setEmailLogs(logs); })
    .catch(() => {});

  useEffect(() => {
    if (open && givenInvoice) loadEmailLogs(givenInvoice.id);
  }, [open, givenInvoice]);

  /** After invoice `id` was changed or sent. The message is shown only while that invoice is still the open one. */
  const showChange = async (id: string, message: string, warn = false) => {
    onInvoiceUpdate();
    if (shownInvoice.current !== id) return;
    setSuccess(warn ? '' : message);
    setWarning(warn ? message : '');
    loadEmailLogs(id);
    return reloadInvoice(id);
  };

  const reloadInvoice = async (id: string) => {
    const request = ++lastRefresh.current;
    const isCurrent = () => request === lastRefresh.current && shownInvoice.current === id;
    setRefresh('running');
    setError('');
    try {
      const now = await ApiService.getInvoice(id);
      if (!isCurrent()) return;
      setFreshInvoice(now);
      setRefresh('done');
    } catch {
      if (!isCurrent()) return;
      setRefresh('failed');
    }
  };

  const handleMarkAsSent = async () => {
    if (!invoice) return;

    try {
      setLoading(true);
      await ApiService.updateInvoice(invoice.id, { status: 'Sent' });
      showChange(invoice.id, 'Invoice marked as sent');
    } catch (err: any) {
      if (shownInvoice.current !== invoice.id) return;
      const data = err?.response?.data;
      const reason = Array.isArray(data?.status) ? data.status.join(' ') : data?.status || data?.error;
      setError(typeof reason === 'string' && reason ? reason : 'Failed to update invoice status');
    } finally {
      if (shownInvoice.current === invoice.id) setLoading(false);
    }
  };

  const handlePaymentRecorded = (result: MarkInvoicePaidResult) => {
    if (!invoice) return;
    if (shownInvoice.current === invoice.id) setMarkPaidOpen(false);
    setReceiptRefusedFor(result.receipt_email_refusal?.code === 'no_recipient' ? invoice.id : null);
    showChange(invoice.id, describeMarkPaidResult(result));
  };

  const handlePreviewPDF = async () => {
    if (!invoice) return;

    try {
      setLoading(true);
      const blob = await ApiService.previewInvoicePDF(invoice.id);
      const url = window.URL.createObjectURL(blob);
      window.open(url, '_blank');
    } catch (err) {
      if (shownInvoice.current === invoice.id) setError('Failed to preview PDF');
    } finally {
      if (shownInvoice.current === invoice.id) setLoading(false);
    }
  };

  const handleDownloadPDF = async () => {
    if (!invoice) return;

    try {
      setLoading(true);
      const blob = await ApiService.downloadInvoicePDF(invoice.id);
      const url = window.URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = url;
      link.download = `Invoice_${invoice.invoice_number}.pdf`;
      document.body.appendChild(link);
      link.click();
      document.body.removeChild(link);
      window.URL.revokeObjectURL(url);
    } catch (err) {
      if (shownInvoice.current === invoice.id) setError('Failed to download PDF');
    } finally {
      if (shownInvoice.current === invoice.id) setLoading(false);
    }
  };

  const handleDownloadReceipt = async () => {
    if (!invoice) return;

    try {
      setLoading(true);
      const blob = await ApiService.downloadReceiptPDF(invoice.id);
      const url = window.URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = url;
      link.download = `Receipt_Tax_Invoice_${invoice.receipt_number}.pdf`;
      document.body.appendChild(link);
      link.click();
      document.body.removeChild(link);
      window.URL.revokeObjectURL(url);
    } catch (err) {
      if (shownInvoice.current === invoice.id) setError('Failed to download receipt PDF');
    } finally {
      if (shownInvoice.current === invoice.id) setLoading(false);
    }
  };

  const handlePreviewReceipt = async () => {
    if (!invoice) return;

    try {
      setLoading(true);
      const blob = await ApiService.downloadReceiptPDF(invoice.id);
      const url = window.URL.createObjectURL(blob);
      window.open(url, '_blank');
    } catch (err) {
      if (shownInvoice.current === invoice.id) setError('Failed to preview receipt PDF');
    } finally {
      if (shownInvoice.current === invoice.id) setLoading(false);
    }
  };

  // Amounts use the invoice's own currency (was always shown in dollars).
  const formatCurrency = (value: number): string => formatMoney(value, invoice?.currency || 'USD');

  const formatDate = (dateString: string): string => formatDisplayDate(dateString);

  const getStatusColor = (status: string): string => {
    const colors: { [key: string]: string } = {
      'Draft': '#9e9e9e',
      'Sent': '#2196f3',
      'Paid': '#4caf50',
      'Overdue': '#f44336',
      'Cancelled': '#f44336',
      'Refunded': '#9c27b0',
    };
    return colors[status] || '#2196f3';
  };


  if (!invoice) return null;

  return (
    <Dialog
      open={open}
      onClose={onClose}
      maxWidth="lg"
      fullWidth
      scroll="body"
    >
      <DialogTitle sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
        <Box sx={{ display: 'flex', alignItems: 'center' }}>
          <Receipt sx={{ mr: 1 }} />
          <Typography variant="h6">
            Invoice Details - {invoice.invoice_number}
          </Typography>
        </Box>
        <IconButton onClick={onClose} size="small">
          <Close />
        </IconButton>
      </DialogTitle>

      <DialogContent>
        <Box sx={{ mt: 2 }}>
          {refresh === 'failed' && (
            <Alert severity="error" sx={{ mb: 2 }} action={<Button color="inherit" size="small" onClick={() => reloadInvoice(invoice.id)}>Try again</Button>}>
              This invoice could not be refreshed, so it may still show the state from before. Until it is, it cannot be sent or marked from here.
            </Alert>
          )}

          {error && (
            <Alert severity="error" sx={{ mb: 2 }} onClose={() => setError('')}>
              {error}
            </Alert>
          )}

          {warning && <Alert severity="warning" sx={{ mb: 2, overflowWrap: 'anywhere' }} onClose={() => setWarning('')}>{warning}</Alert>}

          {success && (
            <Alert severity="success" sx={{ mb: 2 }} onClose={() => setSuccess('')}>
              {success}
            </Alert>
          )}

          {/* Invoice Header */}
          <Grid container spacing={3} sx={{ mb: 3 }}>
            <Grid item xs={12} md={8}>
              <Card>
                <CardContent>
                  <Typography variant="h5" gutterBottom>
                    {invoice.invoice_number}
                  </Typography>
                  <List dense>
                    <ListItem>
                      <ListItemIcon>
                        <Business />
                      </ListItemIcon>
                      <ListItemText
                        primary="Company"
                        secondary={invoice.company_name}
                      />
                    </ListItem>
                    <ListItem>
                      <ListItemIcon>
                        <Description />
                      </ListItemIcon>
                      <ListItemText
                        primary="Contract"
                        secondary={invoice.contract_number}
                      />
                    </ListItem>
                    <ListItem>
                      <ListItemIcon>
                        <Schedule />
                      </ListItemIcon>
                      <ListItemText
                        primary="Issue Date"
                        secondary={formatDate(invoice.issue_date)}
                      />
                    </ListItem>
                    <ListItem>
                      <ListItemIcon>
                        <Schedule />
                      </ListItemIcon>
                      <ListItemText
                        primary="Due Date"
                        secondary={
                          <Box>
                            {formatDate(invoice.due_date)}
                            {invoice.is_overdue && (
                              <Typography variant="caption" color="error" display="block">
                                {invoice.days_overdue} days overdue
                              </Typography>
                            )}
                          </Box>
                        }
                      />
                    </ListItem>
                    {invoice.receipt_number && (
                      <ListItem>
                        <ListItemIcon>
                          <Receipt />
                        </ListItemIcon>
                        <ListItemText
                          primary="Receipt No."
                          secondary={invoice.receipt_number}
                        />
                      </ListItem>
                    )}
                    {invoice.status === 'Paid' && invoice.paid_date && (
                      <ListItem>
                        <ListItemIcon>
                          <Payment />
                        </ListItemIcon>
                        <ListItemText
                          primary="Paid Date"
                          secondary={formatDate(invoice.paid_date)}
                        />
                      </ListItem>
                    )}
                    {invoice.status === 'Paid' && (
                      <ListItem>
                        <ListItemIcon>
                          <Payment />
                        </ListItemIcon>
                        <ListItemText
                          primary="Payment Method"
                          secondary={invoice.payment_method || '-'}
                        />
                      </ListItem>
                    )}
                    {invoice.status === 'Paid' && invoice.transaction_id && (
                      <ListItem>
                        <ListItemIcon>
                          <Payment />
                        </ListItemIcon>
                        <ListItemText
                          primary="Payment Reference"
                          secondary={invoice.transaction_id}
                        />
                      </ListItem>
                    )}
                    {invoice.status === 'Paid' && invoice.receipt_number && (
                      <ListItem>
                        <ListItemIcon>
                          <Email />
                        </ListItemIcon>
                        <ListItemText
                          primary="Receipt Email"
                          secondary={
                            <Chip
                              label={invoice.receipt_sent ? 'Sent' : 'Not Sent'}
                              color={invoice.receipt_sent ? 'success' : 'default'}
                              variant="outlined"
                              size="small"
                            />
                          }
                        />
                      </ListItem>
                    )}
                  </List>
                </CardContent>
              </Card>
            </Grid>
            <Grid item xs={12} md={4}>
              <Card>
                <CardContent>
                  <Box sx={{ display: 'flex', alignItems: 'center', mb: 2 }}>
                    <Typography variant="h6">Status</Typography>
                    <Box sx={{ ml: 'auto' }}>
                      <Chip
                        label={invoice.status}
                        sx={{
                          backgroundColor: getStatusColor(invoice.status),
                          color: 'white',
                          fontWeight: 600
                        }}
                      />
                    </Box>
                  </Box>
                  <Box sx={{ display: 'flex', justifyContent: 'space-between', mb: 1 }}>
                    <Typography variant="body2">Subtotal:</Typography>
                    <Typography variant="body2">{formatCurrency(invoice.amount)}</Typography>
                  </Box>
                  <Box sx={{ display: 'flex', justifyContent: 'space-between', mb: 1 }}>
                    <Typography variant="body2">Tax:</Typography>
                    <Typography variant="body2">{formatCurrency(invoice.tax_amount)}</Typography>
                  </Box>
                  {invoice.discount_amount > 0 && (
                    <Box sx={{ display: 'flex', justifyContent: 'space-between', mb: 1 }}>
                      <Typography variant="body2">Discount:</Typography>
                      <Typography variant="body2" color="error">
                        -{formatCurrency(invoice.discount_amount)}
                      </Typography>
                    </Box>
                  )}
                  <Divider sx={{ my: 1 }} />
                  <Box sx={{ display: 'flex', justifyContent: 'space-between', mb: 2 }}>
                    <Typography variant="h6">Total:</Typography>
                    <Typography variant="h6" color="primary">
                      {formatCurrency(invoice.total_amount)}
                    </Typography>
                  </Box>
                  {invoice.remaining_amount > 0 && (
                    <Box sx={{ display: 'flex', justifyContent: 'space-between' }}>
                      <Typography variant="body1" fontWeight="medium">Remaining:</Typography>
                      <Typography variant="body1" fontWeight="medium" color="warning.main">
                        {formatCurrency(invoice.remaining_amount)}
                      </Typography>
                    </Box>
                  )}
                </CardContent>
              </Card>
            </Grid>
          </Grid>

          {/* Line Items */}
          <Paper sx={{ p: 3, mb: 3 }}>
            <Typography variant="h6" gutterBottom>
              Line Items
            </Typography>
            <TableContainer>
              <Table>
                <TableHead>
                  <TableRow>
                    <TableCell>Description</TableCell>
                    <TableCell align="right">Quantity</TableCell>
                    <TableCell align="right">Unit Price</TableCell>
                    <TableCell align="right">Tax Rate</TableCell>
                    <TableCell align="right">Total</TableCell>
                  </TableRow>
                </TableHead>
                <TableBody>
                  {invoice.line_items.map((item, index) => (
                    <TableRow key={index}>
                      <TableCell>{item.description}</TableCell>
                      <TableCell align="right">{item.quantity}</TableCell>
                      <TableCell align="right">{formatCurrency(item.unit_price)}</TableCell>
                      <TableCell align="right">{item.tax_rate}%</TableCell>
                      <TableCell align="right">{formatCurrency(item.total)}</TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </TableContainer>
          </Paper>

          {/* Notes */}
          {invoice.notes && (
            <Paper sx={{ p: 3, mb: 3 }}>
              <Typography variant="h6" gutterBottom>
                Notes
              </Typography>
              <Typography variant="body2" sx={{ whiteSpace: 'pre-wrap' }}>
                {invoice.notes}
              </Typography>
            </Paper>
          )}

          {/* Email History */}
          <Paper sx={{ p: 2, mt: 2 }}>
            <Typography variant="h6" gutterBottom sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
              <Email fontSize="small" />
              Email History
            </Typography>
            {emailLogs.length === 0 ? (
              <Typography variant="body2" color="text.secondary">
                No emails sent for this invoice yet
              </Typography>
            ) : (
              <Box sx={{ display: 'flex', flexDirection: 'column', gap: 1.5 }}>
                {emailLogs.map((log) => (
                  <Box key={log.id} sx={{ display: 'flex', alignItems: 'flex-start', gap: 1.5, p: 1.5, borderRadius: 1, bgcolor: 'grey.50' }}>
                    <Box sx={{ mt: 0.5 }}>
                      {log.status === 'sent' && <CheckCircle color="success" fontSize="small" />}
                      {log.status === 'opened' && <Visibility color="info" fontSize="small" />}
                      {log.status === 'failed' && <Cancel color="error" fontSize="small" />}
                      {log.status === 'pending' && <Schedule color="disabled" fontSize="small" />}
                    </Box>
                    <Box sx={{ flex: 1, minWidth: 0 }}>
                      <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap' }}>
                        <Typography variant="body2" fontWeight="medium">
                          {log.email_type_display}
                        </Typography>
                        <Chip
                          label={log.status_display}
                          size="small"
                          color={log.status === 'sent' ? 'success' : log.status === 'opened' ? 'info' : log.status === 'failed' ? 'error' : 'default'}
                          variant="outlined"
                        />
                        {log.opened_at && (
                          <Chip label={`Opened ${new Date(log.opened_at).toLocaleString()}`} size="small" color="info" />
                        )}
                      </Box>
                      <Typography variant="body2" color="text.secondary" noWrap>
                        To: {log.to_email}
                      </Typography>
                      <Typography variant="body2" color="text.secondary" noWrap>
                        From: {log.from_email}
                      </Typography>
                      <Typography variant="caption" color="text.secondary">
                        {log.sent_at ? new Date(log.sent_at).toLocaleString() : log.created_at ? new Date(log.created_at).toLocaleString() : ''}
                      </Typography>
                      {log.status === 'failed' && log.error_message && (
                        <Typography variant="caption" color="error" display="block">
                          Error: {log.error_message}
                        </Typography>
                      )}
                    </Box>
                  </Box>
                ))}
              </Box>
            )}
          </Paper>
        </Box>
      </DialogContent>

      <DialogActions sx={{ p: 3, pt: 0 }}>
        <Button onClick={onClose}>
          Close
        </Button>
        <Button
          onClick={handlePreviewPDF}
          variant="outlined"
          startIcon={<Visibility />}
          disabled={loading}
        >
          Preview
        </Button>
        <Button
          onClick={handleDownloadPDF}
          variant="outlined"
          startIcon={<GetApp />}
          disabled={loading}
        >
          Download PDF
        </Button>
        {invoice && invoice.status === 'Draft' && (
          <Button
            onClick={() => setSendWindow({ type: 'invoice' })}
            variant="contained"
            color="primary"
            startIcon={<Send />}
            disabled={mayBeOutdated}
          >
            Send via Email
          </Button>
        )}
        {invoice && invoice.status === 'Draft' && (
          <Button
            onClick={handleMarkAsSent}
            variant="outlined"
            startIcon={<CheckCircle />}
            disabled={mayBeOutdated}
          >
            Mark as Sent
          </Button>
        )}
        {canRecordPayment && canCancelInvoice(invoice) && (
          <Button onClick={() => setCancelOpen(true)} variant="outlined" color="error" startIcon={<Close />} disabled={mayBeOutdated}>
            Cancel Invoice
          </Button>
        )}
        {canRecordPayment && invoice && (invoice.status === 'Sent' || invoice.status === 'Overdue') && (
          <Button
            onClick={() => setMarkPaidOpen(true)}
            variant="contained"
            color="success"
            startIcon={<CheckCircle />}
            disabled={mayBeOutdated}
          >
            Mark as Paid
          </Button>
        )}
        {canRecordPayment && invoice && invoice.status === 'Paid' && !invoice.receipt_number && (
          <Button
            onClick={() => setMarkPaidOpen(true)}
            variant="contained"
            color="success"
            startIcon={<Receipt />}
            disabled={mayBeOutdated}
          >
            Issue Receipt
          </Button>
        )}
        {invoice && invoice.status === 'Paid' && invoice.receipt_number && (
          <>
            <Button
              onClick={handlePreviewReceipt}
              variant="outlined"
              startIcon={<Receipt />}
              disabled={loading}
              sx={{ borderColor: '#4CAF50', color: '#4CAF50' }}
            >
              Preview Receipt
            </Button>
            <Button
              onClick={handleDownloadReceipt}
              variant="outlined"
              startIcon={<GetApp />}
              disabled={loading}
              sx={{ borderColor: '#4CAF50', color: '#4CAF50' }}
            >
              Download Receipt
            </Button>
            <Button
              onClick={() => setSendWindow({ type: 'receipt' })}
              variant="contained"
              startIcon={<Send />}
              disabled={mayBeOutdated}
              sx={{ bgcolor: '#4CAF50', '&:hover': { bgcolor: '#388E3C' } }}
            >
              {invoice.receipt_sent ? 'Resend Receipt' : 'Send Receipt'}
            </Button>
          </>
        )}
      </DialogActions>

      <MarkPaidDialog
        open={markPaidOpen}
        invoice={invoice}
        onClose={() => setMarkPaidOpen(false)}
        onRecorded={handlePaymentRecorded}
        onConflict={() => { onInvoiceUpdate(); reloadInvoice(invoice.id); }}
      />

      {cancelOpen && (
        <CancelInvoiceDialog
          invoice={invoice}
          onClose={() => setCancelOpen(false)}
          onCancelled={() => { setCancelOpen(false); showChange(invoice.id, `Invoice ${invoice.invoice_number} is cancelled.`); }}
          onRefused={() => { onInvoiceUpdate(); reloadInvoice(invoice.id); }}
        />
      )}

      {sendWindow && (
        <SendDocumentDialog
          type={sendWindow.type}
          document={invoice}
          chooseRecipients={sendWindow.type === 'receipt' && receiptRefusedFor === invoice.id}
          onClose={closeSendWindow}
          onSent={(result, warn) => {
            if (sendWindow.type === 'receipt') setReceiptRefusedFor(null);
            closeSendWindow();
            showChange(invoice.id, result, warn);
          }}
        />
      )}
    </Dialog>
  );
};

export default InvoiceDetail;
