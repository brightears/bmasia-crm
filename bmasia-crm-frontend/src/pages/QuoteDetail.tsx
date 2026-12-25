import React, { useState, useEffect, useRef } from 'react';
import { useParams, useNavigate, Link as RouterLink } from 'react-router-dom';
import {
  Box,
  Typography,
  Button,
  Paper,
  Alert,
  CircularProgress,
  Chip,
  Link,
} from '@mui/material';
import {
  ArrowBack,
  Edit,
  GetApp,
  Send,
  CheckCircle,
  Cancel,
  Assignment,
  Print,
  Receipt,
  Visibility,
} from '@mui/icons-material';
import { Quote } from '../types';
import ApiService from '../services/api';
import { QuoteDetail as QuoteDetailComponent } from '../components';
import SendDocumentDialog from '../components/SendDocumentDialog';
import { PageHeader } from '../components/ui';
import { statusTone } from '../theme';
import { useListReturnPath } from '../hooks/listReturn';

const QuoteDetailPage: React.FC = () => {
  const { id } = useParams<{ id: string }>();
  const navigate = useNavigate();
  // The list view the user came from, when a list passed one along; otherwise the plain list.
  const listPath = useListReturnPath('/quotes');
  /** The quote together with the address it was loaded for. */
  const [loaded, setLoaded] = useState<{ id: string; quote: Quote } | null>(null);
  const quote = loaded && loaded.id === id ? loaded.quote : null;
  const shownId = useRef(id);
  shownId.current = id;
  // Only the newest request counts, also between two visits to the same quote.
  const lastRequest = useRef(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [success, setSuccess] = useState('');
  /** About one document or email; it stays until it is dismissed, also when the list is loaded again. */
  const [warning, setWarning] = useState('');
  /** The open send window, a new object each time, so that a send that finishes late closes only its own window. */
  const [sendWindow, setSendWindow] = useState<object | null>(null);
  const closeSendWindow = () => setSendWindow((open) => (open === sendWindow ? null : open));

  useEffect(() => {
    setSendWindow(null);
    setLoaded(null);
    setSuccess('');
    setWarning('');
    setError('');
    if (id) {
      loadQuote();
    }
  }, [id]);

  const loadQuote = async () => {
    if (!id) return;
    if (shownId.current !== id) return; // an action on the quote before has finished
    const request = ++lastRequest.current;
    const isShown = () => request === lastRequest.current && shownId.current === id;

    try {
      setLoading(true);
      setError('');
      const quoteData = await ApiService.getQuote(id);
      if (isShown()) setLoaded({ id, quote: quoteData });
    } catch (err: any) {
      if (!isShown()) return;
      // What was loaded before may belong to another company by now: it is not offered for sending.
      setLoaded(null);
      setError('Failed to load quote details');
    } finally {
      if (isShown()) setLoading(false);
    }
  };

  const handleAcceptQuote = async () => {
    if (!quote) return;

    try {
      setLoading(true);
      await ApiService.acceptQuote(quote.id);
      if (shownId.current !== quote.id) return;
      setSuccess('Quote accepted successfully');
      loadQuote();
    } catch (err) {
      if (shownId.current === quote.id) setError('Failed to accept quote');
    } finally {
      if (shownId.current === quote.id) setLoading(false);
    }
  };

  const handleRejectQuote = async () => {
    if (!quote) return;

    const reason = window.prompt('Please provide a reason for rejecting this quote:');
    if (reason === null) return; // User cancelled

    try {
      setLoading(true);
      await ApiService.rejectQuote(quote.id, reason);
      if (shownId.current !== quote.id) return;
      setSuccess('Quote rejected successfully');
      loadQuote();
    } catch (err) {
      if (shownId.current === quote.id) setError('Failed to reject quote');
    } finally {
      if (shownId.current === quote.id) setLoading(false);
    }
  };

  const handleDownloadPDF = async () => {
    if (!quote) return;

    try {
      const blob = await ApiService.downloadQuotePDF(quote.id);
      const url = window.URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = url;
      link.download = `Quote_${quote.quote_number}.pdf`;
      document.body.appendChild(link);
      link.click();
      document.body.removeChild(link);
      window.URL.revokeObjectURL(url);
    } catch (err) {
      if (shownId.current === quote.id) setError('Failed to download PDF');
    }
  };

  // As in the quote pop-up: open the contract form pre-filled from this quote, to check and
  // change before anything is saved. (The Quotes list's Convert creates the contract directly.)
  const handleConvertToContract = () => {
    if (!quote) return;
    navigate(`/contracts?new=true&company=${quote.company}&quote=${quote.id}`);
  };

  const handleCreateInvoice = () => {
    if (!quote) return;
    navigate(`/invoices?new=true&company=${quote.company}&quote=${quote.id}`);
  };

  const handlePreviewPDF = async () => {
    if (!quote) return;
    try {
      const blob = await ApiService.previewQuotePDF(quote.id);
      window.open(window.URL.createObjectURL(blob), '_blank');
    } catch (err) {
      if (shownId.current === quote.id) setError('Failed to preview PDF');
    }
  };

  if (loading && !quote) {
    return (
      <Box sx={{ display: 'flex', justifyContent: 'center', py: 8 }}>
        <CircularProgress />
      </Box>
    );
  }

  if (error && !quote) {
    return (
      <>
        <Button component={RouterLink} to={listPath} startIcon={<ArrowBack />} sx={{ mb: 2 }}>Back to quotes</Button>
        <Alert severity="error" sx={{ mb: 2 }} action={<Button color="inherit" size="small" onClick={loadQuote}>Try again</Button>}>{error}</Alert>
        {warning && <Alert severity="warning" sx={{ mb: 2, overflowWrap: 'anywhere' }} onClose={() => setWarning('')}>{warning}</Alert>}
        {success && <Alert severity="success" sx={{ mb: 2 }}>{success}</Alert>}
      </>
    );
  }

  if (!quote) {
    return (
      <Alert severity="error" sx={{ mb: 2 }}>
        Quote not found
      </Alert>
    );
  }

  return (
    <Box>
      <PageHeader
        breadcrumbs={[{ label: 'Quotes', to: listPath }, { label: quote.quote_number }]}
        title={quote.quote_number}
        subtitle={
          quote.company ? (
            <Link component={RouterLink} to={`/companies/${quote.company}`} underline="hover" sx={{ fontWeight: 600 }}>
              {quote.company_name}
            </Link>
          ) : (
            quote.company_name
          )
        }
        meta={<Chip label={quote.status} size="small" color={statusTone(quote.status)} />}
        actions={
          <>
          {quote.status === 'Draft' && (
            <Button
              variant="outlined"
              startIcon={<Send />}
              onClick={() => setSendWindow({})}
              disabled={loading}
            >
              Send Quote
            </Button>
          )}
          {quote.status === 'Sent' && (
            <>
              <Button
                variant="outlined"
                color="success"
                startIcon={<CheckCircle />}
                onClick={handleAcceptQuote}
                disabled={loading}
              >
                Accept
              </Button>
              <Button
                variant="outlined"
                color="error"
                startIcon={<Cancel />}
                onClick={handleRejectQuote}
                disabled={loading}
              >
                Reject
              </Button>
            </>
          )}
          {quote.status === 'Accepted' && (
            <>
              <Button
                variant="contained"
                startIcon={<Assignment />}
                onClick={handleConvertToContract}
                disabled={loading}
              >
                Convert to Contract
              </Button>
              <Button variant="outlined" startIcon={<Receipt />} onClick={handleCreateInvoice} disabled={loading}>
                Create Invoice
              </Button>
            </>
          )}
          <Button
            variant="outlined"
            startIcon={<Edit />}
            onClick={() => navigate(`${listPath}${listPath.includes('?') ? '&' : '?'}edit=${quote.id}`)}
          >
            Edit
          </Button>
          <Button variant="outlined" startIcon={<Visibility />} onClick={handlePreviewPDF}>
            Preview
          </Button>
          <Button
            variant="outlined"
            startIcon={<GetApp />}
            onClick={handleDownloadPDF}
          >
            PDF
          </Button>
          <Button
            variant="outlined"
            startIcon={<Print />}
            onClick={() => window.print()}
          >
            Print
          </Button>
          </>
        }
      />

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

      {/* The quote's content, as a page (it used to open as a pop-up over this page) */}
      <QuoteDetailComponent
        variant="page"
        open={true}
        onClose={() => navigate('/quotes')}
        quote={quote}
        onQuoteUpdate={loadQuote}
      />

      {sendWindow && (
        <SendDocumentDialog
          type="quote"
          document={quote}
          onClose={closeSendWindow}
          onSent={(result, warn) => {
            closeSendWindow();
            if (shownId.current !== id) return;
            setSuccess(warn ? '' : result);
            setWarning(warn ? result : '');
            loadQuote();
          }}
        />
      )}
    </Box>
  );
};

export default QuoteDetailPage;