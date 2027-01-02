import React, { useState, useEffect } from 'react';
import { useNavigate, useLocation, Link as RouterLink } from 'react-router-dom';
import {
  Alert, Box, Button, Chip, LinearProgress, Link, Skeleton, Stack, Table, TableBody, TableCell, TableContainer, TableHead, TableRow, Typography,
} from '@mui/material';
import { CheckCircle, Edit, EmailOutlined, GetApp, Receipt, Visibility } from '@mui/icons-material';
import { Contract, Invoice, ContractZone, EmailLogEntry } from '../types';
import ApiService from '../services/api';
import { apiErrorMessage, logApiError } from '../utils/logApiError';
import { hideOnPhone } from '../utils/tableColumns';
import ContractDocuments from './ContractDocuments';
import MarkSignedDialog from './MarkSignedDialog';
import { formatDate, formatDateTime, formatMoney, statusTone } from '../theme';
import { DetailField, PageHeader, ProductChip, SectionCard } from './ui';
import CompanyTimeline from './timeline/CompanyTimeline';

interface ContractDetailProps {
  onEdit: (contract: Contract) => void;
  contractId: string | null;
}

const CLOSED = ['Renewed', 'Expired', 'Cancelled'];
const EMAILS_SHOWN = 3;
const fieldGrid = { display: 'grid', gap: 2.5, gridTemplateColumns: { xs: 'repeat(2, minmax(0, 1fr))', md: 'repeat(4, minmax(0, 1fr))' } };

/** The share of the term that has passed, in percent. */
const termPassed = (contract: Contract): number => {
  if (!contract.start_date || !contract.end_date) return 0;
  const start = new Date(contract.start_date).getTime();
  const end = new Date(contract.end_date).getTime();
  if (end <= start) return 100;
  return Math.round(Math.min(1, Math.max(0, (Date.now() - start) / (end - start))) * 100);
};
const inDays = (days: number): string => `${days} ${days === 1 ? 'day' : 'days'}`;
const timeLeft = (days: number): string => {
  if (days < 0) return `Ended ${inDays(-days)} ago`;
  return days === 0 ? 'Ends today' : inDays(days);
};
const endSentence = (days: number): string => {
  if (days < 0) return `This contract ended ${inDays(-days)} ago.`;
  return days === 0 ? 'This contract ends today.' : `This contract ends in ${inDays(days)}.`;
};

/** The full record of one contract. */
const ContractDetail: React.FC<ContractDetailProps> = ({ onEdit, contractId }) => {
  const navigate = useNavigate();
  const location = useLocation();
  // Back to the Contracts list as it was left (search, filters, page), when opened from there.
  const listSearch: string = (location.state as any)?.listSearch || '';
  const listTo = listSearch ? `/contracts?${listSearch}` : '/contracts';
  const [contract, setContract] = useState<Contract | null>(null);
  const [invoices, setInvoices] = useState<Invoice[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  // Errors from actions (PDF preview/download) are shown above the contract, which stays visible.
  const [actionError, setActionError] = useState('');
  const [previewing, setPreviewing] = useState(false);
  const [working, setWorking] = useState(false);
  const [contractZones, setContractZones] = useState<ContractZone[]>([]);
  /** null when they could not be loaded */
  const [emailLogs, setEmailLogs] = useState<EmailLogEntry[] | null>([]);
  const [allEmails, setAllEmails] = useState(false);

  useEffect(() => {
    if (contractId) loadContractDetails();
  }, [contractId]);

  const loadContractDetails = async () => {
    if (!contractId) return;

    try {
      setLoading(true);
      setError('');

      const [contractData, invoicesData] = await Promise.all([
        ApiService.getContract(contractId),
        ApiService.getInvoices({ contract: contractId, page_size: 1000 }),
      ]);

      setContract(contractData);
      setInvoices(invoicesData.results);

      try {
        const logs = await ApiService.getEmailLogs({ contract: contractId });
        setEmailLogs(logs);
      } catch (err) {
        logApiError('Failed to load the emails of the contract:', err);
        setEmailLogs(null);
      }
    } catch (err: any) {
      setError('Failed to load contract details');
      logApiError('Contract detail error:', err);
    } finally {
      setLoading(false);
    }
  };

  const loadContractZones = async () => {
    if (!contract?.id) return;

    try {
      const zones = await ApiService.getContractZones(contract.id);
      setContractZones(zones);
    } catch (err) {
      logApiError('Failed to load contract zones:', err);
    }
  };

  useEffect(() => {
    if (contract) {
      loadContractZones();
    }
  }, [contract]);

  // Records that the notice went out. It emails nobody, so the button must not say that it sends.
  const handleSendRenewalNotice = async () => {
    if (!contract) return;

    try {
      setWorking(true);
      await ApiService.sendRenewalNotice(contract.id);
      // Reload contract to get updated renewal notice status
      const updatedContract = await ApiService.getContract(contract.id);
      setContract(updatedContract);
    } catch (err) {
      logApiError('Failed to send renewal notice:', err);
      setActionError(apiErrorMessage(err, 'The renewal notice could not be marked as sent.'));
    } finally {
      setWorking(false);
    }
  };

  const handlePreviewPDF = async () => {
    if (!contract) return;
    try {
      setActionError('');
      setPreviewing(true);
      const blob = await ApiService.previewContractPDF(contract.id);
      const url = window.URL.createObjectURL(blob);
      window.open(url, '_blank');
    } catch (err: any) {
      setActionError(`Could not open the PDF preview${err instanceof Error && err.message ? `: ${err.message}` : '.'}`);
      logApiError('Failed to preview PDF:', err);
    } finally {
      setPreviewing(false);
    }
  };

  const handleDownloadPDF = async () => {
    if (!contract) return;
    try {
      setActionError('');
      const blob = await ApiService.downloadContractPDF(contract.id);
      const url = window.URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = url;
      link.download = `Contract_${contract.contract_number}.pdf`;
      document.body.appendChild(link);
      link.click();
      document.body.removeChild(link);
      window.URL.revokeObjectURL(url);
    } catch (err: any) {
      setActionError(`Could not download the PDF${err instanceof Error && err.message ? `: ${err.message}` : '.'}`);
      logApiError('Failed to download PDF:', err);
    }
  };

  const [signing, setSigning] = useState(false);
  const changeStatus = async (status: Contract['status']) => {
    if (!contract) return;
    setActionError('');
    setWorking(true);
    try {
      await ApiService.updateContract(contract.id, { status });
      const updated = await ApiService.getContract(contract.id);
      setContract(updated);
    } catch (err) {
      logApiError(`Failed to set the contract to ${status}:`, err);
      setActionError(apiErrorMessage(err, 'The status could not be changed.'));
    } finally {
      setWorking(false);
    }
  };

  if (loading) {
    return (
      <Box>
        <Skeleton width={220} height={20} sx={{ mb: 1 }} />
        <Skeleton width={320} height={40} sx={{ mb: 3 }} />
        <Skeleton variant="rounded" height={180} sx={{ mb: 3 }} />
        <Skeleton variant="rounded" height={320} />
      </Box>
    );
  }
  if (error || !contract) {
    return (
      <Box>
        <PageHeader breadcrumbs={[{ label: 'Contracts', to: listTo }, { label: 'Not found' }]} title="Contract" />
        <Alert severity="error">{error || 'Contract not found'}</Alert>
      </Box>
    );
  }

  const closed = CLOSED.includes(contract.status);
  const zones = contract.service_locations?.length
    ? contract.service_locations.map((loc, i) => ({ key: loc.id || String(i), name: loc.location_name, product: loc.platform }))
    : contractZones.map((cz) => ({ key: cz.id, name: cz.zone_name, product: cz.zone_platform }));
  const emails = emailLogs || [];
  const passed = termPassed(contract);

  return (
    <Box>
      <PageHeader
        breadcrumbs={[{ label: 'Contracts', to: listTo }, { label: contract.contract_number }]}
        title={contract.contract_number}
        subtitle={
          <Link component={RouterLink} to={`/companies/${contract.company}`} underline="hover" sx={{ fontWeight: 600 }}>
            {contract.company_name}
          </Link>
        }
        meta={
          <>
            <Chip label={contract.status} size="small" color={statusTone(contract.status)} />
            <Chip label={contract.contract_type} size="small" variant="outlined" />
            {contract.auto_renew && <Chip label="Auto-renew" size="small" variant="outlined" color="info" />}
          </>
        }
        actions={
          <>
            {contract.status === 'Draft' && (
              <Button variant="outlined" startIcon={<EmailOutlined />} disabled={working} onClick={() => changeStatus('Sent')}>Mark as Sent</Button>
            )}
            {contract.status === 'Sent' && (
              <Button variant="outlined" startIcon={<CheckCircle />} disabled={working} onClick={() => setSigning(true)}>Mark as Signed</Button>
            )}
            <Button variant="outlined" startIcon={<Visibility />} onClick={handlePreviewPDF} disabled={previewing}>Preview PDF</Button>
            <Button variant="outlined" startIcon={<GetApp />} onClick={handleDownloadPDF}>Download PDF</Button>
            <Button variant="outlined" startIcon={<Receipt />} onClick={() => navigate(`/invoices?new=true&company=${contract.company}&contract=${contract.id}`)}>
              Create Invoice
            </Button>
            {!closed && <Button variant="contained" startIcon={<Edit />} onClick={() => onEdit(contract)}>Edit Contract</Button>}
          </>
        }
      />
      {signing && (
        <MarkSignedDialog
          contract={contract}
          onClose={() => setSigning(false)}
          onSigned={async () => {
            setSigning(false);
            setActionError('');
            try {
              setContract(await ApiService.getContract(contract.id));
            } catch (err) {
              logApiError('Failed to reload the signed contract:', err);
              setActionError('The contract is marked as signed, but it could not be loaded again. Reload the page to see it.');
            }
          }}
        />
      )}
      {actionError && <Alert severity="error" sx={{ mb: 3 }} onClose={() => setActionError('')}>{actionError}</Alert>}
      {closed && (
        <Alert severity="info" sx={{ mb: 3 }}>
          This contract is <strong>{contract.status.toLowerCase()}</strong> and cannot be edited.
          {contract.status === 'Renewed' ? ' The renewal contract is the current version.' : ' This is a historical record.'}
        </Alert>
      )}
      {contract.is_expiring_soon && (
        <Alert
          severity="warning" sx={{ mb: 3, flexWrap: { xs: 'wrap', sm: 'nowrap' }, '& .MuiAlert-message': { flex: '1 1 220px' } }}
          action={!contract.renewal_notice_sent && (
            <Button color="inherit" size="small" onClick={handleSendRenewalNotice} disabled={working}>Mark Notice as Sent</Button>
          )}
        >
          {endSentence(contract.days_until_expiry)}
          {contract.renewal_notice_sent ? ` The renewal notice was sent on ${formatDate(contract.renewal_notice_date)}.` : ' The renewal notice is not marked as sent.'}
        </Alert>
      )}

      <Stack spacing={3}>
        <SectionCard>
          <Box sx={fieldGrid}>
            <Box sx={{ gridColumn: '1 / -1' }}>
              <Typography variant="h4" component="p">{formatMoney(contract.value, contract.currency)}</Typography>
              <Typography variant="body2" color="text.secondary">Contract value before tax</Typography>
            </Box>
            <DetailField label="Start">{formatDate(contract.start_date)}</DetailField>
            <DetailField label="End">{formatDate(contract.end_date)}</DetailField>
            <DetailField label="Time left">{contract.end_date && !closed ? timeLeft(contract.days_until_expiry) : ''}</DetailField>
            <DetailField label="Value per month">{formatMoney(contract.monthly_value, contract.currency)}</DetailField>
            {contract.status === 'Active' && (
              <Box sx={{ gridColumn: '1 / -1' }}>
                <LinearProgress variant="determinate" value={passed} aria-label="Term passed" sx={{ height: 6, borderRadius: 3, bgcolor: 'action.selected' }} />
                <Typography variant="body2" color="text.secondary" sx={{ mt: 0.75 }}>{passed}% of the term has passed</Typography>
              </Box>
            )}
          </Box>
        </SectionCard>

        <Box sx={{ display: 'grid', gap: 3, alignItems: 'start', gridTemplateColumns: { xs: 'minmax(0, 1fr)', lg: 'minmax(0, 2fr) minmax(0, 1fr)' } }}>
          <Stack spacing={3}>
            <SectionCard title="Invoices" disablePadding={invoices.length > 0}>
              {invoices.length === 0 ? (
                <Typography variant="body2" color="text.secondary">No invoices for this contract yet.</Typography>
              ) : (
                <TableContainer sx={{ borderRadius: 0 }}>
                  <Table aria-label="Invoices">
                    <TableHead>
                      <TableRow>
                        <TableCell>Invoice</TableCell>
                        <TableCell sx={hideOnPhone}>Issued</TableCell>
                        <TableCell sx={hideOnPhone}>Due</TableCell>
                        <TableCell align="right">Amount</TableCell>
                        <TableCell>Status</TableCell>
                      </TableRow>
                    </TableHead>
                    <TableBody>
                      {invoices.map((invoice) => (
                        <TableRow key={invoice.id} hover>
                          <TableCell>
                            <Link component={RouterLink} to={`/invoices?open=${invoice.id}`} underline="hover" color="text.primary" sx={{ fontWeight: 600, overflowWrap: 'anywhere' }}>
                              {invoice.invoice_number}
                            </Link>
                          </TableCell>
                          <TableCell sx={hideOnPhone}>{formatDate(invoice.issue_date)}</TableCell>
                          <TableCell sx={{ ...hideOnPhone, color: invoice.is_overdue ? 'error.main' : undefined }}>{formatDate(invoice.due_date)}</TableCell>
                          <TableCell align="right" sx={{ fontVariantNumeric: 'tabular-nums' }}>{formatMoney(invoice.total_amount, invoice.currency)}</TableCell>
                          <TableCell><Chip label={invoice.status} color={statusTone(invoice.status)} size="small" /></TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                </TableContainer>
              )}
            </SectionCard>

            {zones.length > 0 && (
              <SectionCard title="Zones" subtitle={`${zones.length} ${zones.length === 1 ? 'zone' : 'zones'} in this contract`} disablePadding>
                <TableContainer sx={{ borderRadius: 0 }}>
                  <Table size="small" aria-label="Zones">
                    <TableHead><TableRow><TableCell>Zone</TableCell><TableCell>Product</TableCell></TableRow></TableHead>
                    <TableBody>
                      {zones.map((zone) => (
                        <TableRow key={zone.key}>
                          <TableCell sx={{ overflowWrap: 'anywhere' }}>{zone.name}</TableCell>
                          <TableCell><ProductChip value={zone.product} /></TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                </TableContainer>
              </SectionCard>
            )}

            <SectionCard title="Emails">
              {emails.length === 0 ? (
                <Typography variant="body2" color="text.secondary">
                  {emailLogs ? 'No emails sent for this contract yet.' : 'The emails could not be loaded.'}
                </Typography>
              ) : (
                <Stack spacing={2}>
                  {(allEmails ? emails : emails.slice(0, EMAILS_SHOWN)).map((log) => (
                    <Box key={log.id} sx={{ minWidth: 0 }}>
                      <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 1 }}>
                        <Typography variant="body2" sx={{ fontWeight: 600 }}>{log.email_type_display}</Typography>
                        <Chip
                          label={log.status_display} size="small"
                          color={log.status === 'sent' ? 'success' : ['opened', 'clicked'].includes(log.status) ? 'info' : ['failed', 'bounced'].includes(log.status) ? 'error' : 'default'}
                        />
                      </Box>
                      <Typography variant="body2" color="text.secondary" sx={{ overflowWrap: 'anywhere' }}>To {log.to_email}</Typography>
                      {log.from_email && <Typography variant="body2" color="text.secondary" sx={{ overflowWrap: 'anywhere' }}>From {log.from_email}</Typography>}
                      <Typography variant="body2" color="text.secondary">
                        {formatDateTime(log.sent_at || log.created_at)}{log.opened_at && `, opened ${formatDateTime(log.opened_at)}`}
                      </Typography>
                      {log.status === 'failed' && log.error_message && (
                        <Typography variant="body2" color="error" sx={{ overflowWrap: 'anywhere' }}>{log.error_message}</Typography>
                      )}
                    </Box>
                  ))}
                  {emails.length > EMAILS_SHOWN && (
                    <Box><Button size="small" onClick={() => setAllEmails(!allEmails)}>{allEmails ? 'Show Fewer' : `Show All ${emails.length}`}</Button></Box>
                  )}
                </Stack>
              )}
            </SectionCard>

            {contract.notes && (
              <SectionCard title="Notes">
                <Typography variant="body2" sx={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }}>{contract.notes}</Typography>
              </SectionCard>
            )}
          </Stack>

          <Stack spacing={3}>
            <SectionCard title="Terms and dates">
              <Box sx={{ ...fieldGrid, gridTemplateColumns: 'repeat(2, minmax(0, 1fr))' }}>
                <DetailField label="Payment terms">{contract.payment_terms}</DetailField>
                <DetailField label="Billing">{contract.billing_frequency}</DetailField>
                <DetailField label="Outstanding">{formatMoney(contract.outstanding_amount, contract.currency)}</DetailField>
                <DetailField label="Discount" empty="None">{Number(contract.discount_percentage) ? `${Number(contract.discount_percentage)}%` : ''}</DetailField>
                {contract.auto_renew && <DetailField label="Renews for">{`${contract.renewal_period_months} months`}</DetailField>}
                <DetailField label="Created">{formatDate(contract.created_at)}</DetailField>
                {contract.sent_date && <DetailField label="Sent">{formatDate(contract.sent_date)}</DetailField>}
                {contract.signed_date && <DetailField label="Signed">{formatDate(contract.signed_date)}</DetailField>}
                {contract.renewal_notice_sent && <DetailField label="Renewal notice">{formatDate(contract.renewal_notice_date)}</DetailField>}
              </Box>
            </SectionCard>

            <ContractDocuments contractId={contract.id} />
          </Stack>
        </Box>

        {/* Everything that happened to this contract, from the company timeline */}
        <SectionCard title="Activity" subtitle="Emails, invoices, tasks, status and field changes for this contract">
          <CompanyTimeline
            companyId={contract.company}
            record={{ type: 'contract', id: contract.id }}
            label={`Activity for ${contract.contract_number}`}
            // Reloads after an action on this page saves the contract (Mark as sent, signed…).
            refreshKey={`${contract.updated_at}|${contract.status}`}
            urlState
          />
        </SectionCard>
      </Stack>
    </Box>
  );
};

export default ContractDetail;
