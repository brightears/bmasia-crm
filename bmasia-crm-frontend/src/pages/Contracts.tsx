import React, { useState, useEffect, useCallback, useRef } from 'react';
import {
  Box,
  Typography,
  Button,
  TextField,
  Paper,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  TablePagination,
  Chip,
  IconButton,
  InputAdornment,
  Alert,
  CircularProgress,
  FormControl,
  InputLabel,
  Select,
  MenuItem,
  Menu,
  ListItemIcon,
  ListItemText,
  Divider,
  useTheme,
  useMediaQuery,
  Skeleton,
  Tooltip,
} from '@mui/material';
import {
  Add,
  Search,
  Edit,
  Visibility,
  Delete,
  MoreVert,
  Business,
  CalendarToday,
  Assignment,
  Warning,
  Refresh,
  GetApp,
  Email,
  Autorenew,
  Sort,
} from '@mui/icons-material';
import { useSearchParams, useNavigate } from 'react-router-dom';
import { Contract, ApiResponse, Contact } from '../types';
import ApiService, { EmailSendData } from '../services/api';
import ContractForm from '../components/ContractForm';
import { useCurrentLoad } from '../hooks/useCurrentLoad';
import { useMissingPage } from '../hooks/useMissingPage';
import { useListState, optionValues } from '../hooks/useListState';
import { useListSearchBox } from '../hooks/useListSearchBox';
import { PageHeader, EmptyState } from '../components/ui';
import EmailSendDialog from '../components/EmailSendDialog';
import { formatDate as formatDisplayDate, formatMoney, statusTone, visuallyHidden } from '../theme';
import { apiErrorMessage, logApiError } from '../utils/logApiError';
import { formatCalendarDate, parseCalendarDate } from '../utils/calendarDate';
import { dayAfter } from '../utils/contractTerm';
import { hideOnPhone, phoneOnly } from '../utils/tableColumns';

// Statuses where the contract is locked (terminal states only — Active is editable for date/term changes)
const LOCKED_STATUSES = ['Renewed', 'Expired', 'Cancelled'];

const statusOptions = [
  { value: '', label: 'All Statuses' },
  { value: 'Draft', label: 'Draft', color: '#9e9e9e' },
  { value: 'Sent', label: 'Sent', color: '#ff9800' },
  { value: 'Active', label: 'Active', color: '#4caf50' },
  { value: 'Renewed', label: 'Renewed', color: '#2196f3' },
  { value: 'Expired', label: 'Expired', color: '#757575' },
  { value: 'Cancelled', label: 'Cancelled', color: '#f44336' },
];

const typeOptions = [
  { value: '', label: 'All Types' },
  { value: 'Annual', label: 'Annual' },
  { value: 'Monthly', label: 'Monthly' },
  { value: 'One-time', label: 'One-time' },
  { value: 'Custom', label: 'Custom' },
];

const sortOptions = [
  { value: '-start_date', label: 'Start Date (Newest)' },
  { value: 'start_date', label: 'Start Date (Oldest)' },
  { value: 'end_date', label: 'Ending Soonest' },
  { value: '-value', label: 'Highest Value' },
  { value: 'company__name', label: 'Company' },
  { value: 'contract_number', label: 'Contract Number' },
];

const DEFAULT_SORT = '-start_date';
const DEFAULT_ROWS = 25;

const Contracts: React.FC = () => {
  const navigate = useNavigate();
  const theme = useTheme();
  const isMobile = useMediaQuery(theme.breakpoints.down('md'));
  const [searchParams, setSearchParams] = useSearchParams();

  const [contracts, setContracts] = useState<Contract[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [loadFailed, setLoadFailed] = useState(false);
  const [success, setSuccess] = useState('');
  /** About one document or email; it stays until it is dismissed, also when the list is loaded again. */
  const [warning, setWarning] = useState('');
  const [totalCount, setTotalCount] = useState(0);

  // Search, filters, sort and page live in the address (?q=&status=&type=&sort=&page=&size=),
  // so Back or the breadcrumb from a contract page returns to the same view of the list.
  // Unknown values in the address fall back to the defaults.
  const list = useListState(
    { q: '', status: '', type: '', sort: DEFAULT_SORT, page: 0, size: DEFAULT_ROWS },
    { status: optionValues(statusOptions), type: optionValues(typeOptions), sort: optionValues(sortOptions) }
  );
  const { q: search, status: statusFilter, type: typeFilter, sort: sortBy, page, size: rowsPerPage } = list.values;

  /** Changes several list settings in one address update; null or default values are dropped. */
  const updateList = (changes: Partial<Record<keyof typeof list.values, string | number | null>>) => {
    Object.entries(changes).forEach(([key, value]) => list.set(key as any, value as any));
  };

  // The box's own text, written to the address shortly after typing stops.
  const searchBox = useListSearchBox(search, (text) => updateList({ q: text, page: null }));

  // Form state
  const [formOpen, setFormOpen] = useState(false);
  const [selectedContract, setSelectedContract] = useState<Contract | null>(null);
  const [formMode, setFormMode] = useState<'create' | 'edit'>('create');


  // Action menu
  const [actionMenuAnchor, setActionMenuAnchor] = useState<null | HTMLElement>(null);
  const [actionMenuContract, setActionMenuContract] = useState<Contract | null>(null);

  // Email dialog state
  const [emailDialogOpen, setEmailDialogOpen] = useState(false);
  const [emailContract, setEmailContract] = useState<Contract | null>(null);
  const [emailContacts, setEmailContacts] = useState<Contact[]>([]);

  // Pre-fill state for ContractForm (from query params)
  const [initialCompanyId, setInitialCompanyId] = useState('');
  const [initialQuoteId, setInitialQuoteId] = useState('');

  // Handle query param for opening create dialog (from dashboard or QuoteDetail)
  useEffect(() => {
    if (searchParams.get('new') === 'true') {
      setInitialCompanyId(searchParams.get('company') || '');
      setInitialQuoteId(searchParams.get('quote') || '');
      setSelectedContract(null);
      setFormMode('create');
      setFormOpen(true);
      // Remove only the create-form parameters; keep the list's search and filters.
      setSearchParams(
        (prev) => {
          const next = new URLSearchParams(prev);
          ['new', 'company', 'quote'].forEach((key) => next.delete(key));
          return next;
        },
        { replace: true }
      );
    }
  }, [searchParams, setSearchParams]);

  const showPageBefore = useMissingPage(totalCount, rowsPerPage, (previous) => updateList({ page: previous }));
  const load = useCallback(async (isCurrent: () => boolean) => {
    try {
      setLoading(true);
      setLoadFailed(false);
      setError('');
      const params: any = {
        page: page + 1,
        page_size: rowsPerPage,
        ordering: sortBy,
      };

      if (search) params.search = search;
      if (statusFilter) params.status = statusFilter;
      if (typeFilter) params.contract_type = typeFilter;

      const response: ApiResponse<Contract> = await ApiService.getContracts(params);
      if (!isCurrent()) return;
      setContracts(response.results);
      setTotalCount(response.count);
    } catch (err: any) {
      if (!isCurrent() || showPageBefore(err, page)) return;
      setLoadFailed(true);
      setContracts([]);
      setTotalCount(0);
      setError('Failed to load contracts');
      logApiError('Contracts error:', err);
    } finally {
      if (isCurrent()) setLoading(false);
    }
  }, [page, rowsPerPage, search, statusFilter, typeFilter, sortBy, showPageBefore]);
  const loadContracts = useCurrentLoad(load);

  const handleSearchChange = (event: React.ChangeEvent<HTMLInputElement>) => {
    searchBox.onChange(event.target.value);
  };

  const handleSortChange = (event: any) => {
    updateList({ sort: event.target.value, page: null });
  };

  const handleChangePage = (event: unknown, newPage: number) => {
    updateList({ page: newPage });
  };

  const handleChangeRowsPerPage = (event: React.ChangeEvent<HTMLInputElement>) => {
    updateList({ size: parseInt(event.target.value, 10), page: null });
  };

  const handleCreateContract = () => {
    setSelectedContract(null);
    setFormMode('create');
    setFormOpen(true);
  };

  const handleEditContract = (contract: Contract) => {
    setSelectedContract(contract);
    setFormMode('edit');
    setFormOpen(true);
    setActionMenuAnchor(null);
  };

  // Contracts open as their own page (shareable address) instead of a pop-up.
  const handleViewContract = (contract: Contract) => {
    setActionMenuAnchor(null);
    // The page's breadcrumb uses this to come back to the same filtered view.
    navigate(`/contracts/${contract.id}`, { state: { listSearch: searchParams.toString() } });
  };

  const handleDeleteContract = async (contract: Contract) => {
    if (window.confirm(`Are you sure you want to delete contract "${contract.contract_number}"?`)) {
      try {
        await ApiService.deleteContract(contract.id);
        loadContracts();
      } catch (err) {
        setError(apiErrorMessage(err, 'Failed to delete contract'));
      }
    }
    setActionMenuAnchor(null);
  };

  const handleContractSave = (contract: Contract) => {
    const isNew = formMode === 'create';
    setContracts(prev => {
      const existing = prev.find(c => c.id === contract.id);
      if (existing) {
        return prev.map(c => c.id === contract.id ? contract : c);
      } else {
        return [contract, ...prev];
      }
    });

    // If we're in create mode, increment total count
    if (isNew) {
      setTotalCount(prev => prev + 1);
    }

    // Show success confirmation
    setSuccess(isNew ? 'Contract created successfully' : 'Contract updated successfully');
    setTimeout(() => setSuccess(''), 4000);
  };

  const handleActionMenuOpen = (event: React.MouseEvent<HTMLElement>, contract: Contract) => {
    setActionMenuAnchor(event.currentTarget);
    setActionMenuContract(contract);
  };

  const handleActionMenuClose = () => {
    setActionMenuAnchor(null);
    setActionMenuContract(null);
  };

  const formatCurrency = (value: number, currency = 'USD'): string => {
    return formatMoney(value, currency);
  };

  const formatDate = (dateString: string | null | undefined): string => {
    if (!dateString) return '-';
    return formatDisplayDate(dateString);
  };

  const getStatusColor = (status: string): 'default' | 'primary' | 'secondary' | 'error' | 'info' | 'success' | 'warning' => {
    const statusOption = statusOptions.find(s => s.value === status);
    if (!statusOption?.color) return 'default';

    const colorMap: { [key: string]: any } = {
      '#9e9e9e': 'default',
      '#ff9800': 'warning',
      '#2196f3': 'info',
      '#4caf50': 'success',
      '#757575': 'default',
      '#f44336': 'error',
    };

    return colorMap[statusOption.color] || 'default';
  };

  // The window opens only while the menu it was chosen from is still open: once that menu is closed, or another
  // contract is chosen, the answer is dropped.
  const lastSend = useRef(0);
  const [loadingToSend, setLoadingToSend] = useState(false);
  useEffect(() => { lastSend.current += 1; setLoadingToSend(false); }, [actionMenuAnchor]);
  const handleSendEmail = async (contract: Contract) => {
    if (loadingToSend) return;
    const thisSend = ++lastSend.current;
    setLoadingToSend(true);
    try {
      // Fetch full contract details with company contacts
      const fullContract = await ApiService.getContract(contract.id);
      const company = await ApiService.getCompany(fullContract.company);
      if (thisSend !== lastSend.current) return;

      setEmailContract(fullContract);
      setEmailContacts(company.contacts || []);
      setEmailDialogOpen(true);
      setActionMenuAnchor(null);
    } catch (err) {
      if (thisSend !== lastSend.current) return;
      setLoadingToSend(false);
      setError('Failed to load contract details');
      logApiError('Error loading contract details:', err);
    }
  };

  const handleEmailSend = async (data: EmailSendData) => {
    if (!emailContract) return;

    return ApiService.sendContractEmail(emailContract.id, data);
  };

  const handleEmailSuccess = (result: string, warn?: boolean) => {
    loadContracts();
    if (warn) {
      setWarning(result);
      return;
    }
    setSuccess(result);
    // Auto-dismiss success message after 4 seconds
    setTimeout(() => setSuccess(''), 4000);
  };

  const handleDownloadPDF = async (contract: Contract) => {
    try {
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
      setError(err instanceof Error ? err.message : 'Failed to download PDF');
    }
    setActionMenuAnchor(null);
  };

  const handlePreviewPDF = async (contract: Contract) => {
    try {
      const blob = await ApiService.previewContractPDF(contract.id);
      const url = window.URL.createObjectURL(blob);
      window.open(url, '_blank');
      setTimeout(() => window.URL.revokeObjectURL(url), 60000);
    } catch (err: any) {
      setError(err instanceof Error ? err.message : 'Failed to preview PDF');
    }
    setActionMenuAnchor(null);
  };

  // Proforma invoice: standalone advance-payment request generated from the
  // contract (sent with the renewal pack so the customer can raise a PO and
  // pay before the period starts). Not a tax invoice; creates no Invoice/AR.
  const handleDownloadProforma = async (contract: Contract) => {
    try {
      const blob = await ApiService.downloadProformaPDF(contract.id);
      const url = window.URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = url;
      link.download = `Proforma_PF-${contract.contract_number}.pdf`;
      document.body.appendChild(link);
      link.click();
      document.body.removeChild(link);
      window.URL.revokeObjectURL(url);
    } catch (err) {
      setError('Failed to download proforma invoice');
    }
    setActionMenuAnchor(null);
  };

  const handleDuplicateForRenewal = async (contract: Contract) => {
    if (window.confirm(`Create renewal contract for "${contract.contract_number}"?\n\nThis will:\n• Create a new Draft renewal starting ${contract.end_date ? formatDate(formatCalendarDate(dayAfter(parseCalendarDate(contract.end_date)!))) : 'the day after this one ends'}\n• Keep the current contract ${contract.status} until the renewal is signed and set to Active`)) {
      try {
        const result = await ApiService.duplicateForRenewal(contract.id);
        setSuccess(`Renewal draft ${result.new_contract.contract_number} created. ${contract.contract_number} stays ${result.original_status} until the renewal becomes Active.`);
        loadContracts();
      } catch (err: any) {
        setError(err?.response?.data?.error || 'Failed to create renewal contract');
      }
    }
    setActionMenuAnchor(null);
  };

  return (
    <Box>
      <PageHeader
        title="Contracts"
        subtitle="Every customer contract. Contracts ending soon are marked in amber."
        actions={
          <Button variant="contained" startIcon={<Add />} onClick={handleCreateContract}>
            New Contract
          </Button>
        }
      />

      {warning && <Alert severity="warning" sx={{ mb: 2, overflowWrap: 'anywhere' }} onClose={() => setWarning('')}>{warning}</Alert>}

      {error && (
        <Alert severity="error" sx={{ mb: 2 }} onClose={() => setError('')}>
          {error}
        </Alert>
      )}

      {/* Filters and table in one card */}
      <Paper sx={{ overflow: 'hidden' }}>
        <Box sx={{ p: 2, display: 'flex', gap: 1.5, alignItems: 'center', flexWrap: 'wrap', borderBottom: 1, borderColor: 'divider' }}>
          <TextField
            sx={{ flex: '1 1 260px', maxWidth: { md: 420 } }}
            inputProps={{ 'aria-label': 'Search contracts' }}
            placeholder="Search by contract number or company"
            value={searchBox.value}
            onChange={handleSearchChange}
            InputProps={{
              startAdornment: (
                <InputAdornment position="start">
                  <Search />
                </InputAdornment>
              ),
            }}
          />
          <FormControl size="small" sx={{ minWidth: 160 }}>
            <InputLabel>Status</InputLabel>
            <Select
              value={statusFilter}
              onChange={(e) => updateList({ status: e.target.value, page: null })}
              label="Status"
            >
              {statusOptions.map((status) => (
                <MenuItem key={status.value} value={status.value}>
                  <Box sx={{ display: 'flex', alignItems: 'center' }}>
                    {status.value && status.color && (
                      <Box
                        sx={{
                          width: 10,
                          height: 10,
                          borderRadius: '50%',
                          backgroundColor: status.color,
                          mr: 1,
                        }}
                      />
                    )}
                    {status.label}
                  </Box>
                </MenuItem>
              ))}
            </Select>
          </FormControl>
          <FormControl size="small" sx={{ minWidth: 140 }}>
            <InputLabel>Type</InputLabel>
            <Select
              value={typeFilter}
              onChange={(e) => updateList({ type: e.target.value, page: null })}
              label="Type"
            >
              {typeOptions.map((type) => (
                <MenuItem key={type.value} value={type.value}>
                  {type.label}
                </MenuItem>
              ))}
            </Select>
          </FormControl>
          <FormControl size="small" sx={{ minWidth: 220 }}>
            <Select
              value={sortBy}
              onChange={handleSortChange}
              startAdornment={<Sort sx={{ mr: 0.5, ml: -0.5, color: 'text.secondary', fontSize: 20 }} />}
              sx={{ '& .MuiSelect-select': { display: 'flex', alignItems: 'center' } }}
            >
              {sortOptions.map((option) => (
                <MenuItem key={option.value} value={option.value}>
                  {option.label}
                </MenuItem>
              ))}
            </Select>
          </FormControl>
        </Box>

      {/* Contracts Table */}
      <TableContainer sx={{ borderRadius: 0 }}>
        <Table>
          <TableHead>
            <TableRow>
              <TableCell>Contract</TableCell>
              <TableCell sx={hideOnPhone}>Company</TableCell>
              <TableCell sx={{ display: { xs: 'none', md: 'table-cell' } }}>Term</TableCell>
              <TableCell align="right" sx={hideOnPhone}>Value</TableCell>
              <TableCell>Status</TableCell>
              <TableCell sx={{ display: { xs: 'none', lg: 'table-cell' } }}>Renewal</TableCell>
              <TableCell align="right"><Box component="span" sx={visuallyHidden}>Actions</Box></TableCell>
            </TableRow>
          </TableHead>
          <TableBody>
            {loading ? (
              Array.from({ length: 6 }).map((_, i) => (
                <TableRow key={`skeleton-${i}`}>
                  {Array.from({ length: 7 }).map((__, j) => (
                    <TableCell
                      key={j}
                      sx={j === 2 ? { display: { xs: 'none', md: 'table-cell' } } : j === 5 ? { display: { xs: 'none', lg: 'table-cell' } } : undefined}
                    >
                      <Skeleton width={j === 6 ? 24 : '70%'} />
                    </TableCell>
                  ))}
                </TableRow>
              ))
            ) : loadFailed ? (
              <TableRow>
                <TableCell colSpan={7}>
                  <EmptyState icon={<Assignment />} title="The contracts could not be loaded" action={<Button variant="outlined" onClick={loadContracts}>Try Again</Button>} />
                </TableCell>
              </TableRow>
            ) : contracts.length === 0 ? (
              <TableRow>
                <TableCell colSpan={7}>
                  <EmptyState
                    icon={<Assignment />}
                    title={search || statusFilter || typeFilter ? 'No contracts match these filters' : 'No contracts yet'}
                    description={search || statusFilter || typeFilter ? 'Try a different search or clear the filters.' : 'Create the first contract for a customer.'}
                  />
                </TableCell>
              </TableRow>
            ) : (
              contracts.map((contract) => (
                <TableRow key={contract.id} hover sx={{ cursor: 'pointer' }} onClick={() => handleViewContract(contract)}>
                  <TableCell>
                    <Typography sx={{ fontWeight: 600, fontSize: '0.875rem', whiteSpace: 'nowrap' }}>
                      {contract.contract_number}
                    </Typography>
                    <Typography variant="body2" color="text.secondary">
                      {contract.contract_type}
                    </Typography>
                    <Typography variant="body2" component="div" sx={phoneOnly}>
                      {contract.company_name}
                      <Box component="span" sx={{ display: 'block', color: 'text.secondary' }}>{formatCurrency(contract.value, contract.currency)}</Box>
                    </Typography>
                  </TableCell>
                  <TableCell sx={{ ...hideOnPhone, maxWidth: 260 }}>
                    <Typography variant="body2" sx={{ fontWeight: 500 }} noWrap>
                      {contract.company_name}
                    </Typography>
                  </TableCell>
                  <TableCell sx={{ display: { xs: 'none', md: 'table-cell' }, whiteSpace: 'nowrap' }}>
                    <Typography variant="body2" component="div">
                      {formatDate(contract.start_date)}
                      {' – '}
                      <Box
                        component="span"
                        sx={{
                          color: contract.is_expiring_soon ? 'warning.dark' : 'inherit',
                          fontWeight: contract.is_expiring_soon ? 600 : 400,
                        }}
                      >
                        {formatDate(contract.end_date)}
                      </Box>
                      {contract.is_expiring_soon && (
                        <Tooltip title="Ends soon">
                          <Warning sx={{ fontSize: 16, ml: 0.5, color: 'warning.main', verticalAlign: 'text-bottom' }} />
                        </Tooltip>
                      )}
                    </Typography>
                  </TableCell>
                  <TableCell align="right" sx={{ ...hideOnPhone, whiteSpace: 'nowrap', fontVariantNumeric: 'tabular-nums' }}>
                    {formatCurrency(contract.value, contract.currency)}
                  </TableCell>
                  <TableCell>
                    <Chip label={contract.status} size="small" color={statusTone(contract.status)} />
                  </TableCell>
                  <TableCell sx={{ display: { xs: 'none', lg: 'table-cell' } }}>
                    <Typography variant="body2" color={contract.auto_renew ? 'text.primary' : 'text.secondary'}>
                      {contract.auto_renew ? 'Auto-renew' : 'Manual'}
                    </Typography>
                  </TableCell>
                  <TableCell align="right">
                    <IconButton
                      size="small"
                      aria-label={`Actions for ${contract.contract_number}`}
                      onClick={(e) => { e.stopPropagation(); handleActionMenuOpen(e, contract); }}
                    >
                      <MoreVert fontSize="small" />
                    </IconButton>
                  </TableCell>
                </TableRow>
              ))
            )}
          </TableBody>
        </Table>
        <TablePagination
          rowsPerPageOptions={[10, 25, 50, 100]}
          component="div"
          count={totalCount}
          rowsPerPage={rowsPerPage}
          page={page}
          onPageChange={handleChangePage}
          onRowsPerPageChange={handleChangeRowsPerPage}
        />
      </TableContainer>
      </Paper>

      {/* Contract Form */}
      <ContractForm
        open={formOpen}
        onClose={() => { setFormOpen(false); setInitialCompanyId(''); setInitialQuoteId(''); }}
        onSave={handleContractSave}
        contract={selectedContract}
        mode={formMode}
        initialCompanyId={initialCompanyId}
        initialQuoteId={initialQuoteId}
        onLateProblem={setWarning}
        onMaybeSaved={loadContracts}
      />

      {/* Contract Detail */}

      {/* Email Send Dialog */}
      {emailContract && (
        <EmailSendDialog
          open={emailDialogOpen}
          onClose={() => setEmailDialogOpen(false)}
          documentType="contract"
          documentId={emailContract.id}
          documentNumber={emailContract.contract_number}
          companyName={emailContract.company_name}
          contacts={emailContacts}
          onSendSuccess={handleEmailSuccess}
          onSendEmail={handleEmailSend}
          documentDetails={{
            currency: emailContract.currency,
            totalValue: emailContract.value,
            startDate: emailContract.start_date,
            endDate: emailContract.end_date,
          }}
        />
      )}

      {/* Action Menu */}
      <Menu
        anchorEl={actionMenuAnchor}
        open={Boolean(actionMenuAnchor)}
        onClose={handleActionMenuClose}
      >
        <MenuItem onClick={() => handleViewContract(actionMenuContract!)}>
          <ListItemIcon>
            <Visibility fontSize="small" />
          </ListItemIcon>
          <ListItemText>View Details</ListItemText>
        </MenuItem>
        <MenuItem
          onClick={() => handleEditContract(actionMenuContract!)}
          disabled={LOCKED_STATUSES.includes(actionMenuContract?.status || '')}
        >
          <ListItemIcon>
            <Edit fontSize="small" />
          </ListItemIcon>
          <ListItemText>
            Edit
            {LOCKED_STATUSES.includes(actionMenuContract?.status || '') && (
              <Typography component="span" variant="caption" color="text.secondary"> (locked)</Typography>
            )}
          </ListItemText>
        </MenuItem>
        <MenuItem onClick={() => handleSendEmail(actionMenuContract!)} disabled={loadingToSend}>
          <ListItemIcon>
            <Email fontSize="small" />
          </ListItemIcon>
          <ListItemText>{loadingToSend ? 'Loading…' : 'Send Email'}</ListItemText>
        </MenuItem>
        <MenuItem onClick={() => handleDownloadPDF(actionMenuContract!)}>
          <ListItemIcon>
            <GetApp fontSize="small" />
          </ListItemIcon>
          <ListItemText>Download PDF</ListItemText>
        </MenuItem>
        <MenuItem onClick={() => handlePreviewPDF(actionMenuContract!)}>
          <ListItemIcon>
            <Visibility fontSize="small" />
          </ListItemIcon>
          <ListItemText>Preview draft PDF</ListItemText>
        </MenuItem>
        <MenuItem onClick={() => handleDownloadProforma(actionMenuContract!)}>
          <ListItemIcon>
            <GetApp fontSize="small" />
          </ListItemIcon>
          <ListItemText>Download Proforma Invoice</ListItemText>
        </MenuItem>
        <MenuItem
          onClick={() => handleDuplicateForRenewal(actionMenuContract!)}
          disabled={actionMenuContract?.status !== 'Active'}
        >
          <ListItemIcon>
            <Autorenew fontSize="small" />
          </ListItemIcon>
          <ListItemText>Duplicate for Renewal</ListItemText>
        </MenuItem>
        <Divider />
        <MenuItem
          onClick={() => handleDeleteContract(actionMenuContract!)}
          sx={{ color: 'error.main' }}
        >
          <ListItemIcon>
            <Delete fontSize="small" sx={{ color: 'error.main' }} />
          </ListItemIcon>
          <ListItemText>Delete</ListItemText>
        </MenuItem>
      </Menu>

      {/* Success Snackbar */}
      {success && (
        <Alert severity="success" sx={{ position: 'fixed', bottom: 24, right: 24, zIndex: 9999 }}>
          {success}
        </Alert>
      )}
    </Box>
  );
};

export default Contracts;
