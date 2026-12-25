import React, { useState, useEffect, useRef } from 'react';
import {
  Dialog,
  DialogTitle,
  DialogContent,
  DialogActions,
  TextField,
  Button,
  Box,
  FormControl,
  InputLabel,
  Select,
  MenuItem,
  Typography,
  Paper,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  IconButton,
  Divider,
  Alert,
  CircularProgress,
  GridLegacy as Grid,
  InputAdornment,
  Autocomplete,
} from '@mui/material';
import {
  Add,
  Delete,
  Percent,
  Calculate,
  Business,
  Assignment,
  CloudUpload,
} from '@mui/icons-material';
import { DatePicker } from '@mui/x-date-pickers/DatePicker';
import { LocalizationProvider } from '@mui/x-date-pickers/LocalizationProvider';
import { AdapterDateFns } from '@mui/x-date-pickers/AdapterDateFns';
import { Quote, QuoteLineItem, Company } from '../types';
import {
  calculateQuoteTotals, droppedTax, hasThaiVatOnlyOnQuote, storedTax, THAI_VAT_RATE, wholeQuoteDiscount,
} from '../utils/quoteTotals';
import ApiService from '../services/api';
import { useDiscardGuard } from '../hooks/useDiscardGuard';
import CompanyRecordSelect from './CompanyRecordSelect';
import DocumentIssuerField from './DocumentIssuerField';
import { documentValidationMessage } from '../utils/documentTailoring';
import { isUnanswered, maybeSavedMessage } from '../utils/documentEmail';
import { formatMoney } from '../theme';
import { formatCalendarDate, parseCalendarDate } from '../utils/calendarDate';

// Product options for dropdown
const PRODUCT_OPTIONS = [
  {
    code: 'soundtrack_essential',
    name: 'Soundtrack Your Brand',
    description: `• 100+ million tracks
• Personalized music design and support services
• Custom API solutions
• AI-powered content management`,
    thailandOnly: false,
  },
  {
    code: 'beat_breeze',
    name: 'Beat Breeze',
    description: `• 100,000+ tracks
• Public performance licenses included
• Personalized music design
• Dedicated technical support services`,
    thailandOnly: false,
  },
  {
    code: 'mini_pc',
    name: 'Windows Mini PC',
    description: 'Windows Mini PC',
    thailandOnly: true,
  },
  {
    code: 'soundtrack_player',
    name: 'Soundtrack Player',
    description: `• Includes a 1-year warranty
• Shipping costs covered
• Customs fees to be paid by the receiver`,
    thailandOnly: false,
  },
  {
    code: 'custom',
    name: 'Custom (Manual Entry)',
    description: '',
    thailandOnly: false,
  },
];

// Terms & Conditions options for dropdown
const TERMS_OPTIONS = [
  {
    code: '30_days',
    label: 'Payment due within 30 days',
    text: 'Payment is due within 30 days of acceptance. This quote is valid for the specified period.',
  },
  {
    code: 'upon_receipt',
    label: 'Payment due upon receipt',
    text: 'Payment is due immediately upon receiving invoice and before activating subscription. All payments are to be paid on a net received basis. This quote is valid for the specified period.',
  },
  {
    code: 'custom',
    label: 'Custom (Manual Entry)',
    text: '',
  },
];

/**
 * A line of the form. Until the user sets its tax rate, the form may fill it in: in a new quote by the company's
 * country, in a stored quote with 7% when its Thai VAT is stored only on the quote.
 */
type FormLine = QuoteLineItem & { taxNotSet?: boolean };

const DEFAULT_PRODUCT = PRODUCT_OPTIONS.find(p => p.code === 'soundtrack_essential');

const newQuoteLine = (): FormLine => ({
  product_service: DEFAULT_PRODUCT?.name || 'Soundtrack Essential (Serviced)',
  description: DEFAULT_PRODUCT?.description || '',
  quantity: 1,
  unit_price: 50.00,
  discount_percentage: 0,
  tax_rate: 0,
  taxNotSet: true,
  line_total: 50.00,
});

interface QuoteFormProps {
  open: boolean;
  onClose: () => void;
  onSave: (quote: Quote) => void;
  /** A save that failed after its form was closed: the message names the quote, for the page to show. */
  onLateProblem?: (message: string) => void;
  /** A save got no answer and may have worked: load the list again. Called when the form is closed. */
  onMaybeSaved?: () => void;
  quote?: Quote | null;
  mode: 'create' | 'edit';
  companies: Company[];
}

const QuoteForm: React.FC<QuoteFormProps> = ({
  open,
  onClose,
  onSave,
  onLateProblem,
  onMaybeSaved,
  quote,
  mode,
  companies,
}) => {
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [formData, setFormData] = useState({
    quote_number: '',
    company: '',
    contact: '',
    opportunity: '',
    quote_type: 'new' as 'new' | 'renewal' | 'addon',
    contract_duration_months: 12,
    status: 'Draft' as Quote['status'],
    valid_from: new Date(),
    valid_until: new Date(Date.now() + 30 * 24 * 60 * 60 * 1000), // 30 days from now
    terms_conditions: TERMS_OPTIONS.find(t => t.code === '30_days')?.text || 'Payment is due within 30 days of acceptance. This quote is valid for the specified period.',
    payment_schedule: '',
    notes: '',
    currency: 'USD',
    billing_entity: '',
  });

  const [formLines, setLineItems] = useState<FormLine[]>([newQuoteLine()]);

  const [selectedTermsOption, setSelectedTermsOption] = useState<string>('30_days');
  const [isCustomDuration, setIsCustomDuration] = useState(false);
  const [keepsStoredRates, setKeepsStoredRates] = useState(false);
  const currencyEdited = useRef(false);
  // The contact and opportunity last chosen for the stored quote's own company, to show again when the user returns to it
  const ownCompanyLinks = useRef({ contact: '', opportunity: '' });

  const countryOf = (companyId: string) => companies.find(c => c.id === companyId)?.country || '';
  const selectedCompanyCountry = countryOf(formData.company);
  const countryTaxRate = selectedCompanyCountry === 'Thailand' ? THAI_VAT_RATE : 0;

  // The stored quote's own company decides, so picking another company in the form changes no rates.
  const fillsVat = mode === 'edit' && !!quote && !keepsStoredRates
    && countryOf(quote.company) === 'Thailand' && hasThaiVatOnlyOnQuote(quote);
  const withFilledRate = <T extends QuoteLineItem>(line: T): T => {
    if (mode === 'edit') return fillsVat ? { ...line, tax_rate: THAI_VAT_RATE } : line;
    return { ...line, tax_rate: countryTaxRate };
  };
  const lineItems = formLines.map(line => (line.taxNotSet ? withFilledRate(line) : line));

  const DURATION_PRESETS = [
    { label: '6 months', months: 6 },
    { label: '1 year', months: 12 },
    { label: '2 years', months: 24 },
    { label: '3 years', months: 36 },
  ];

  // The form stays in place for one quote after the other. A save that finishes after it was closed must not
  // close, block or write into the form of the next one.
  const formSession = useRef(0);
  const maybeSaved = useRef(false);
  const openRecord = useRef<string | undefined>();
  openRecord.current = open && mode === 'edit' ? quote?.id : undefined;
  useEffect(() => {
    formSession.current += 1;
    if (maybeSaved.current) onMaybeSaved?.();
    maybeSaved.current = false;
    setLoading(false);
  }, [open, mode, quote]);

  useEffect(() => {
    if (open) {
      if (mode === 'edit' && quote) {
        setFormData({
          quote_number: quote.quote_number,
          company: quote.company,
          contact: quote.contact || '',
          opportunity: quote.opportunity || '',
          quote_type: quote.quote_type || 'new',
          contract_duration_months: quote.contract_duration_months || 12,
          status: quote.status,
          valid_from: parseCalendarDate(quote.valid_from)!,
          valid_until: parseCalendarDate(quote.valid_until)!,
          terms_conditions: quote.terms_conditions || '',
          payment_schedule: quote.payment_schedule || '',
          notes: quote.notes || '',
          currency: quote.currency,
          billing_entity: quote.billing_entity || '',
        });
        currencyEdited.current = true;
        ownCompanyLinks.current = { contact: quote.contact || '', opportunity: quote.opportunity || '' };
        setLineItems((quote.line_items || []).map(line => ({ ...line, taxNotSet: true })));
        setKeepsStoredRates(false);

        // Detect if duration matches a preset
        const dur = quote.contract_duration_months || 12;
        const isPreset = [6, 12, 24, 36].includes(dur);
        setIsCustomDuration(!isPreset);

        // Detect terms option from existing text
        const existingTerms = quote.terms_conditions || '';
        const matchedTerms = TERMS_OPTIONS.find(opt => opt.text === existingTerms);
        setSelectedTermsOption(matchedTerms ? matchedTerms.code : 'custom');
      } else {
        // Generate quote number for new quotes
        const now = new Date();
        const year = now.getFullYear();
        const month = String(now.getMonth() + 1).padStart(2, '0');
        const day = String(now.getDate()).padStart(2, '0');
        const random = String(Math.floor(Math.random() * 1000)).padStart(3, '0');
        const quoteNumber = `Q-${year}-${month}${day}-${random}`;

        // Pre-fill company and opportunity from query params (via quote prop)
        const prefillCompany = quote?.company || '';
        const prefillOpportunity = quote?.opportunity || '';

        setFormData(prev => ({
          ...prev,
          quote_number: quoteNumber,
          company: prefillCompany,
          contact: '',
          billing_entity: quote?.billing_entity || '',
          opportunity: prefillOpportunity,
          contract_duration_months: 12,
        }));
        setIsCustomDuration(false);
      }
    }
  }, [open, mode, quote]);

  // A new quote opened from a company or opportunity has its company filled in without anyone choosing it, and the
  // company list may arrive later: its currency follows the country then too, until someone picks a currency.
  useEffect(() => {
    if (!open || mode !== 'create' || !selectedCompanyCountry || currencyEdited.current) return;
    setFormData(prev => ({ ...prev, currency: selectedCompanyCountry === 'Thailand' ? 'THB' : 'USD' }));
  }, [open, mode, selectedCompanyCountry]);

  const handleInputChange = (field: string, value: any) => {
    // The contact and opportunity belong to the company. Back on the stored quote's own company, the form shows
    // again what was chosen for it before.
    if (field === 'company' && value !== formData.company) {
      const ownCompany = mode === 'edit' && quote ? quote.company : undefined;
      if (ownCompany && formData.company === ownCompany) {
        ownCompanyLinks.current = { contact: formData.contact, opportunity: formData.opportunity };
      }
      const links = ownCompany && value === ownCompany ? ownCompanyLinks.current : { contact: '', opportunity: '' };
      setFormData(prev => ({ ...prev, ...links }));
    }

    // Handle company selection with smart defaults
    if (field === 'company') {
      const selectedCompany = companies.find(c => c.id === value);
      if (selectedCompany) {
        // Smart currency default based on country
        const smartCurrency = selectedCompany.country === 'Thailand' ? 'THB' : 'USD';

        setFormData(prev => ({
          ...prev,
          company: value,
          currency: currencyEdited.current ? prev.currency : smartCurrency
        }));
        return;
      }
    }

    if (field === 'currency') currencyEdited.current = true;
    if (field === 'terms_conditions') setSelectedTermsOption('custom');
    setFormData(prev => ({ ...prev, [field]: value }));
  };

  const addLineItem = () => {
    setLineItems(prev => [...prev, {
      product_service: '',
      description: '',
      quantity: 1,
      unit_price: 0,
      discount_percentage: 0,
      tax_rate: countryTaxRate,
      taxNotSet: mode === 'create',
      line_total: 0,
    }]);
  };

  const removeLineItem = (index: number) => {
    if (lineItems.length > 1) {
      setLineItems(prev => prev.filter((_, i) => i !== index));
    }
  };

  const updateLineItem = (index: number, field: keyof QuoteLineItem | 'product_code', value: any) => {
    // Companies that load after a rate was typed must not fill in the other lines.
    if (field === 'tax_rate' && !fillsVat) setKeepsStoredRates(true);

    setLineItems(prev => {
      const newItems = [...prev];

      // Handle product selection from dropdown
      if (field === 'product_code') {
        const product = PRODUCT_OPTIONS.find(p => p.code === value);
        newItems[index] = { ...newItems[index], unit_value: null }; // the list price belonged to the previous product
        if (product && product.code !== 'custom') {
          newItems[index] = {
            ...newItems[index],
            product_service: product.name,
            description: product.description,
          };
        }
        return newItems;
      }

      newItems[index] = { ...newItems[index], [field]: value };
      if (field === 'tax_rate') newItems[index].taxNotSet = false;

      // Recalculate line total when quantity, unit_price, or discount_percentage changes
      if (field === 'quantity' || field === 'unit_price' || field === 'discount_percentage') {
        const item = newItems[index];
        const subtotal = item.quantity * item.unit_price;
        const discountAmount = subtotal * (item.discount_percentage / 100);
        const afterDiscount = subtotal - discountAmount;
        newItems[index].line_total = afterDiscount;
      }

      return newItems;
    });
  };

  // Get available products based on company country (Mini PC = Thailand only)
  const getAvailableProducts = () => {
    return PRODUCT_OPTIONS.filter(product =>
      !product.thailandOnly || selectedCompanyCountry === 'Thailand'
    );
  };

  // Handle terms option change
  const handleTermsChange = (optionCode: string) => {
    setSelectedTermsOption(optionCode);
    const option = TERMS_OPTIONS.find(t => t.code === optionCode);
    if (option && option.code !== 'custom') {
      setFormData(prev => ({ ...prev, terms_conditions: option.text }));
    }
  };

  // A discount on the whole quote (set by an agent) is kept when the quote is edited here,
  // and so is the stored tax until the amounts or tax rates of the lines change from how the quote was opened.
  const calculateTotals = () => {
    if (mode !== 'edit' || !quote) return calculateQuoteTotals(lineItems);
    const opened = { ...quote, line_items: (quote.line_items || []).map(withFilledRate) };
    return calculateQuoteTotals(lineItems, wholeQuoteDiscount(quote), storedTax(opened, lineItems));
  };

  const handleSubmit = async () => {
    const session = formSession.current;
    const isOpenStill = () => session === formSession.current;
    try {
      setLoading(true);
      setError('');

      if (!formData.valid_from || !formData.valid_until) {
        setError('Enter both dates of the quote.');
        return;
      }
      if (formatCalendarDate(formData.valid_until)! < formatCalendarDate(formData.valid_from)!) {
        setError('The quote ends before it starts. Check the two dates.');
        return;
      }

      const totals = calculateTotals();

      // Strip read-only fields from line items before sending
      const cleanLineItems = lineItems.map(item => ({
        product_service: item.product_service,
        description: item.description,
        quantity: item.quantity,
        unit_price: item.unit_price,
        unit_value: item.unit_value,
        discount_percentage: item.discount_percentage,
        tax_rate: item.tax_rate,
      }));

      const quoteData: Partial<Quote> = {
        quote_number: formData.quote_number,
        company: formData.company,
        // null removes the stored record; a field that is left out keeps it
        contact: formData.contact || null,
        // A renewal hides its opportunity, so changing the type neither sets nor removes one
        opportunity: formData.opportunity
          ? (formData.quote_type === 'renewal' ? undefined : formData.opportunity)
          : null,
        quote_type: formData.quote_type,
        contract_duration_months: formData.contract_duration_months,
        status: formData.status,
        valid_from: formatCalendarDate(formData.valid_from),
        valid_until: formatCalendarDate(formData.valid_until),
        subtotal: totals.subtotal,
        tax_amount: totals.taxAmount,
        discount_amount: totals.discountAmount,
        total_value: totals.total,
        currency: formData.currency,
        billing_entity: formData.billing_entity,
        terms_conditions: formData.terms_conditions,
        payment_schedule: formData.payment_schedule,
        notes: formData.notes,
        line_items: cleanLineItems as any,
      };

      let savedQuote: Quote;

      if (mode === 'edit' && quote) {
        savedQuote = await ApiService.updateQuote(quote.id, quoteData);
      } else {
        savedQuote = await ApiService.createQuote(quoteData);
      }

      const closeToo = isOpenStill();
      onSave(savedQuote);
      if (closeToo) handleClose();
      else if (openRecord.current === savedQuote.id) setError('Your earlier change to this quote has been saved by now. This form still shows the values from before it: close it and open it again.');
    } catch (err: any) {
      const unanswered = isUnanswered(err);
      const name = formData.quote_number ? `Quote ${formData.quote_number}` : 'The new quote';
      const message = unanswered ? maybeSavedMessage(name, mode === 'create') : documentValidationMessage(err.response?.data, 'Failed to save quote');
      if (isOpenStill()) {
        setError(message);
        maybeSaved.current = unanswered;
      } else {
        onLateProblem?.(unanswered ? message : `${name} was not saved. ${message}`);
        if (unanswered) onMaybeSaved?.();
      }
    } finally {
      if (isOpenStill()) setLoading(false);
    }
  };

  const handleClose = () => {
    const defaultTerms = TERMS_OPTIONS.find(t => t.code === '30_days')?.text || '';

    setFormData({
      quote_number: '',
      company: '',
      contact: '',
      opportunity: '',
      quote_type: 'new' as 'new' | 'renewal' | 'addon',
      contract_duration_months: 12,
      status: 'Draft',
      valid_from: new Date(),
      valid_until: new Date(Date.now() + 30 * 24 * 60 * 60 * 1000),
      terms_conditions: defaultTerms,
      payment_schedule: '',
      notes: '',
      currency: 'USD',
      billing_entity: '',
    });
    currencyEdited.current = false;
    setIsCustomDuration(false);
    setLineItems([newQuoteLine()]);
    setSelectedTermsOption('30_days');
    setError('');
    onClose();
  };

  const guard = useDiscardGuard(open, handleClose);

  // Input adornments show the currency code ("THB"), as in the house money format.
  const getCurrencySymbol = (currency: string): string => currency || 'USD';

  // House money format, e.g. "THB 108,000".
  const formatCurrency = (value: number): string => formatMoney(value, formData.currency);

  const totals = calculateTotals();
  const lostTax = mode === 'edit' && quote ? droppedTax(quote, totals) : 0;

  // Determine tax label based on company country or billing entity
  const getTaxLabel = (): string => {
    const selectedCompany = companies.find(c => c.id === formData.company);
    if (selectedCompany) {
      // Check if Thailand or if billing entity is Thailand
      if (selectedCompanyCountry === 'Thailand' ||
          selectedCompany.billing_entity?.includes('Thailand')) {
        return 'VAT:';
      }
    }
    return 'Tax:';
  };

  return (
    <LocalizationProvider dateAdapter={AdapterDateFns}>
      <Dialog open={open} onClose={guard.onDialogClose} maxWidth="xl" fullWidth>
        <DialogTitle>
          {mode === 'create' ? 'Create New Quote' : 'Edit Quote'}
        </DialogTitle>
        <DialogContent sx={{ pb: 1 }} {...guard.contentProps}>
          {error && (
            <Alert severity="error" sx={{ mb: 2 }}>
              {error}
            </Alert>
          )}

          <Grid container spacing={3}>
            {/* Basic Information */}
            <Grid item xs={12}>
              <Typography variant="h6" sx={{ mb: 2, display: 'flex', alignItems: 'center' }}>
                <Assignment sx={{ mr: 1 }} />
                Quote Information
              </Typography>
            </Grid>

            <Grid item xs={12} md={3}>
              <TextField
                fullWidth
                label="Quote Number"
                value={formData.quote_number}
                onChange={(e) => handleInputChange('quote_number', e.target.value)}
                disabled
                required
              />
            </Grid>

            <Grid item xs={12} md={3}>
              <Autocomplete
                options={companies}
                getOptionLabel={(option) => option.name}
                value={companies.find((c) => c.id === formData.company) || null}
                onChange={(_e, newValue) => handleInputChange('company', newValue?.id || '')}
                renderOption={(props, option) => (
                  <li {...props} key={option.id}>
                    <Box sx={{ display: 'flex', alignItems: 'center' }}>
                      <Business sx={{ mr: 1, fontSize: 16 }} />
                      {option.name}
                    </Box>
                  </li>
                )}
                renderInput={(params) => <TextField {...params} label="Company" required />}
                isOptionEqualToValue={(option, value) => option.id === value.id}
              />
            </Grid>

            <Grid item xs={12} md={3}>
              <CompanyRecordSelect
                kind="contacts"
                label="Contact"
                companyId={formData.company}
                value={formData.contact}
                valueName={quote?.contact_name}
                getLabel={(contact) => (contact.title ? `${contact.name} - ${contact.title}` : contact.name)}
                onChange={(id) => handleInputChange('contact', id || '')}
              />
            </Grid>

            <Grid item xs={12} md={3}>
              <FormControl fullWidth>
                <InputLabel>Quote Type *</InputLabel>
                <Select
                  value={formData.quote_type}
                  onChange={(e) => {
                    const newType = e.target.value;
                    setFormData(prev => ({ ...prev, quote_type: newType as 'new' | 'renewal' | 'addon' }));
                  }}
                  label="Quote Type *"
                >
                  <MenuItem value="new">New Business</MenuItem>
                  <MenuItem value="renewal">Renewal</MenuItem>
                  <MenuItem value="addon">Add-on</MenuItem>
                </Select>
              </FormControl>
            </Grid>

            {formData.quote_type !== 'renewal' && (
              <Grid item xs={12} md={3}>
                <CompanyRecordSelect
                  kind="opportunities"
                  label="Opportunity"
                  companyId={formData.company}
                  value={formData.opportunity}
                  valueName={quote?.opportunity_name}
                  getLabel={(opportunity) => opportunity.name}
                  onChange={(id) => handleInputChange('opportunity', id || '')}
                  emptyLabel={mode === 'create' ? 'Auto-create new' : undefined}
                  helperText={mode === 'create' ? 'Leave empty to auto-create an opportunity' : undefined}
                />
              </Grid>
            )}

            <Grid item xs={12} md={3}>
              <FormControl fullWidth>
                <InputLabel>Status</InputLabel>
                <Select
                  value={formData.status}
                  onChange={(e) => handleInputChange('status', e.target.value)}
                  label="Status"
                >
                  <MenuItem value="Draft">Draft</MenuItem>
                  <MenuItem value="Sent">Sent</MenuItem>
                  <MenuItem value="Accepted">Accepted</MenuItem>
                  <MenuItem value="Rejected">Rejected</MenuItem>
                  <MenuItem value="Expired">Expired</MenuItem>
                </Select>
              </FormControl>
            </Grid>

            <Grid item xs={12} md={3}>
              <FormControl fullWidth>
                <InputLabel>Contract Duration</InputLabel>
                <Select
                  value={isCustomDuration ? 'custom' : String(formData.contract_duration_months)}
                  onChange={(e) => {
                    const val = e.target.value;
                    if (val === 'custom') {
                      setIsCustomDuration(true);
                    } else {
                      setIsCustomDuration(false);
                      setFormData(prev => ({ ...prev, contract_duration_months: Number(val) }));
                    }
                  }}
                  label="Contract Duration"
                >
                  {DURATION_PRESETS.map(p => (
                    <MenuItem key={p.months} value={String(p.months)}>{p.label}</MenuItem>
                  ))}
                  <MenuItem value="custom">Custom</MenuItem>
                </Select>
              </FormControl>
            </Grid>

            {isCustomDuration && (
              <Grid item xs={12} md={3}>
                <TextField
                  fullWidth
                  label="Duration (months)"
                  type="number"
                  value={formData.contract_duration_months}
                  onChange={(e) => {
                    const val = Math.max(1, parseInt(e.target.value) || 1);
                    setFormData(prev => ({ ...prev, contract_duration_months: val }));
                  }}
                  inputProps={{ min: 1, max: 120 }}
                />
              </Grid>
            )}

            <Grid item xs={12} md={3}>
              <DatePicker
                label="Valid From"
                value={formData.valid_from}
                onChange={(date) => handleInputChange('valid_from', date)}
                slotProps={{
                  textField: {
                    fullWidth: true,
                    required: true,
                  },
                }}
              />
            </Grid>

            <Grid item xs={12} md={3}>
              <DatePicker
                label="Valid Until"
                value={formData.valid_until}
                onChange={(date) => handleInputChange('valid_until', date)}
                slotProps={{
                  textField: {
                    fullWidth: true,
                    required: true,
                  },
                }}
              />
            </Grid>

            <Grid item xs={12} md={3}>
              <FormControl fullWidth>
                <InputLabel>Currency</InputLabel>
                <Select
                  value={formData.currency}
                  onChange={(e) => handleInputChange('currency', e.target.value)}
                  label="Currency"
                >
                  <MenuItem value="USD">USD</MenuItem>
                  <MenuItem value="THB">THB</MenuItem>
                  <MenuItem value="EUR">EUR</MenuItem>
                  <MenuItem value="GBP">GBP</MenuItem>
                  <MenuItem value="SGD">SGD</MenuItem>
                </Select>
              </FormControl>
            </Grid>

            {/* Line Items */}
            <Grid item xs={12}>
              <DocumentIssuerField
                value={formData.billing_entity}
                companyEntity={companies.find(c => c.id === formData.company)?.billing_entity}
                onChange={value => handleInputChange('billing_entity', value)}
              />
            </Grid>

            {/* Line Items */}
            <Grid item xs={12}>
              <Box sx={{ mt: 3 }}>
                <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', mb: 2 }}>
                  <Typography variant="h6" sx={{ display: 'flex', alignItems: 'center' }}>
                    <Calculate sx={{ mr: 1 }} />
                    Line Items
                  </Typography>
                  <Button
                    variant="outlined"
                    startIcon={<Add />}
                    onClick={addLineItem}
                    size="small"
                  >
                    Add Line Item
                  </Button>
                </Box>

                <TableContainer component={Paper} variant="outlined">
                  <Table size="small">
                    <TableHead>
                      <TableRow>
                        <TableCell>Product/Service</TableCell>
                        <TableCell>Description</TableCell>
                        <TableCell width="80px">Qty</TableCell>
                        <TableCell width="120px">Unit Price</TableCell>
                        <TableCell width="100px">Discount %</TableCell>
                        <TableCell width="100px">Tax %</TableCell>
                        <TableCell width="120px">Line Total</TableCell>
                        <TableCell width="50px">Actions</TableCell>
                      </TableRow>
                    </TableHead>
                    <TableBody>
                      {lineItems.map((item, index) => (
                        <TableRow key={index}>
                          <TableCell sx={{ minWidth: 200 }}>
                            <FormControl fullWidth size="small">
                              <Select
                                value={
                                  PRODUCT_OPTIONS.find(p => p.name === item.product_service)?.code || 'custom'
                                }
                                onChange={(e) => {
                                  const code = e.target.value;
                                  updateLineItem(index, 'product_code', code);
                                  // If custom is selected, clear the product_service to let user type
                                  if (code === 'custom') {
                                    updateLineItem(index, 'product_service', '');
                                  }
                                }}
                                displayEmpty
                              >
                                {getAvailableProducts().map((product) => (
                                  <MenuItem key={product.code} value={product.code}>
                                    {product.name}
                                  </MenuItem>
                                ))}
                              </Select>
                            </FormControl>
                            {/* Show text field for custom entry */}
                            {!PRODUCT_OPTIONS.find(p => p.name === item.product_service) && (
                              <TextField
                                fullWidth
                                size="small"
                                value={item.product_service}
                                onChange={(e) => updateLineItem(index, 'product_service', e.target.value)}
                                placeholder="Enter product/service name"
                                sx={{ mt: 1 }}
                              />
                            )}
                          </TableCell>
                          <TableCell>
                            <TextField
                              fullWidth
                              size="small"
                              multiline
                              rows={2}
                              value={item.description}
                              onChange={(e) => updateLineItem(index, 'description', e.target.value)}
                              placeholder="Description (auto-filled from product selection)"
                            />
                          </TableCell>
                          <TableCell>
                            <TextField
                              size="small"
                              type="number"
                              value={item.quantity}
                              onChange={(e) => updateLineItem(index, 'quantity', parseFloat(e.target.value) || 0)}
                              inputProps={{ min: 0, step: 1 }}
                              sx={{
                                '& input::-webkit-outer-spin-button, & input::-webkit-inner-spin-button': {
                                  WebkitAppearance: 'none', margin: 0
                                },
                                '& input[type=number]': { MozAppearance: 'textfield' }
                              }}
                            />
                          </TableCell>
                          <TableCell>
                            <TextField
                              size="small"
                              type="number"
                              value={item.unit_price}
                              onChange={(e) => updateLineItem(index, 'unit_price', parseFloat(e.target.value) || 0)}
                              inputProps={{ min: 0, step: 0.01 }}
                              InputProps={{
                                startAdornment: (
                                  <InputAdornment position="start">
                                    <Typography variant="body2" sx={{ fontSize: 14, fontWeight: 500 }}>
                                      {getCurrencySymbol(formData.currency)}
                                    </Typography>
                                  </InputAdornment>
                                ),
                              }}
                              sx={{
                                '& input::-webkit-outer-spin-button, & input::-webkit-inner-spin-button': {
                                  WebkitAppearance: 'none', margin: 0
                                },
                                '& input[type=number]': { MozAppearance: 'textfield' }
                              }}
                            />
                          </TableCell>
                          <TableCell>
                            <TextField
                              size="small"
                              type="number"
                              value={item.discount_percentage}
                              onChange={(e) => updateLineItem(index, 'discount_percentage', parseFloat(e.target.value) || 0)}
                              inputProps={{ min: 0, max: 100, step: 0.1 }}
                              InputProps={{
                                endAdornment: <InputAdornment position="end"><Percent sx={{ fontSize: 14 }} /></InputAdornment>,
                              }}
                              sx={{
                                minWidth: '90px',
                                '& input': {
                                  textAlign: 'center',
                                  paddingRight: '8px',
                                  color: 'text.primary',
                                  fontWeight: 500,
                                },
                                '& input::-webkit-outer-spin-button, & input::-webkit-inner-spin-button': {
                                  WebkitAppearance: 'none', margin: 0
                                },
                                '& input[type=number]': { MozAppearance: 'textfield' }
                              }}
                            />
                          </TableCell>
                          <TableCell>
                            <TextField
                              size="small"
                              type="number"
                              value={item.tax_rate}
                              onChange={(e) => updateLineItem(index, 'tax_rate', parseInt(e.target.value) || 0)}
                              inputProps={{ min: 0, max: 100, step: 1 }}
                              InputProps={{
                                endAdornment: <InputAdornment position="end"><Percent sx={{ fontSize: 14 }} /></InputAdornment>,
                              }}
                              sx={{
                                minWidth: '90px',
                                '& input': {
                                  textAlign: 'center',
                                  paddingRight: '8px',
                                  color: 'text.primary',
                                  fontWeight: 500,
                                },
                                '& input[type=number]': {
                                  MozAppearance: 'textfield',
                                },
                                '& input[type=number]::-webkit-outer-spin-button': {
                                  WebkitAppearance: 'none',
                                  margin: 0,
                                },
                                '& input[type=number]::-webkit-inner-spin-button': {
                                  WebkitAppearance: 'none',
                                  margin: 0,
                                },
                              }}
                            />
                          </TableCell>
                          <TableCell>
                            <Typography variant="body2" fontWeight="medium">
                              {formatCurrency(item.line_total)}
                            </Typography>
                          </TableCell>
                          <TableCell>
                            <IconButton
                              size="small"
                              onClick={() => removeLineItem(index)}
                              disabled={lineItems.length === 1}
                              color="error"
                            >
                              <Delete fontSize="small" />
                            </IconButton>
                          </TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                </TableContainer>

                {/* Totals */}
                <Box sx={{ display: 'flex', justifyContent: 'flex-end', mt: 2 }}>
                  <Paper sx={{ p: 2, minWidth: 300 }}>
                    <Grid container spacing={1}>
                      <Grid item xs={6}>
                        <Typography variant="body2">Subtotal:</Typography>
                      </Grid>
                      <Grid item xs={6}>
                        <Typography variant="body2" align="right">
                          {formatCurrency(totals.subtotal)}
                        </Typography>
                      </Grid>
                      {totals.lineDiscounts > 0 && (
                        <Grid item xs={12}>
                          <Typography variant="caption" color="text.secondary">
                            Line discounts of {formatCurrency(totals.lineDiscounts)} are already taken off
                          </Typography>
                        </Grid>
                      )}
                      {totals.discountAmount > 0 && (
                        <>
                          <Grid item xs={6}>
                            <Typography variant="body2">Discount on the whole quote:</Typography>
                          </Grid>
                          <Grid item xs={6}>
                            <Typography variant="body2" align="right" color="error.main">
                              -{formatCurrency(totals.discountAmount)}
                            </Typography>
                          </Grid>
                        </>
                      )}
                      <Grid item xs={6}>
                        <Typography variant="body2">{getTaxLabel()}</Typography>
                      </Grid>
                      <Grid item xs={6}>
                        <Typography variant="body2" align="right">
                          {formatCurrency(totals.taxAmount)}
                        </Typography>
                      </Grid>
                      {quote && lostTax > 0 && (
                        <Grid item xs={12}>
                          {/* Wraps to the width of the totals box instead of stretching it */}
                          <Alert severity="warning" sx={{ width: 0, minWidth: '100%' }}>
                            {`This quote's tax of ${formatMoney(lostTax, quote.currency)} is ${totals.taxAmount > 0
                              ? `replaced by the tax of the lines, ${formatCurrency(totals.taxAmount)}, because the lines changed. Check the Tax % on every line.`
                              : 'no longer included, because the lines changed. Set the Tax % on the lines to add tax.'}`}
                          </Alert>
                        </Grid>
                      )}
                      <Divider sx={{ width: '100%', my: 1 }} />
                      <Grid item xs={6}>
                        <Typography variant="h6">Total:</Typography>
                      </Grid>
                      <Grid item xs={6}>
                        <Typography variant="h6" align="right">
                          {formatCurrency(totals.total)}
                        </Typography>
                      </Grid>
                    </Grid>
                  </Paper>
                </Box>
              </Box>
            </Grid>

            {/* Terms and Notes */}
            <Grid item xs={12}>
              <TextField
                fullWidth
                label="Agreed payment schedule (optional)"
                value={formData.payment_schedule}
                onChange={event => handleInputChange('payment_schedule', event.target.value)}
                multiline
                minRows={2}
                inputProps={{ maxLength: 255 }}
                helperText="Printed once in the payment section. Leave blank to use the quotation's billing frequency and duration."
              />
            </Grid>
            <Grid item xs={12} md={6}>
              <FormControl fullWidth sx={{ mb: 2 }}>
                <InputLabel>Terms & Conditions</InputLabel>
                <Select
                  value={selectedTermsOption}
                  onChange={(e) => handleTermsChange(e.target.value)}
                  label="Terms & Conditions"
                >
                  {TERMS_OPTIONS.map((option) => (
                    <MenuItem key={option.code} value={option.code}>
                      {option.label}
                    </MenuItem>
                  ))}
                </Select>
              </FormControl>
              <TextField
                fullWidth
                label="Customer-facing terms (editable)"
                value={formData.terms_conditions}
                onChange={(e) => handleInputChange('terms_conditions', e.target.value)}
                multiline
                rows={3}
                placeholder="Enter custom terms and conditions..."
                helperText="Start from a preset or tailor the wording here. Printed once in the quotation's terms section."
                sx={{
                  '& .MuiInputBase-input.Mui-disabled': {
                    WebkitTextFillColor: 'rgba(0, 0, 0, 0.6)',
                  },
                }}
              />
            </Grid>

            <Grid item xs={12} md={6}>
              <TextField
                fullWidth
                label="Internal notes (not printed)"
                value={formData.notes}
                onChange={(e) => handleInputChange('notes', e.target.value)}
                multiline
                rows={4}
                placeholder="Internal context for the team..."
                helperText="Not included on customer PDFs. Put agreed customer-facing conditions in the terms field."
              />
            </Grid>

            {/* Attachments: not offered until uploaded files have persistent storage */}
            <Grid item xs={12}>
              <Typography variant="h6" sx={{ mb: 1, display: 'flex', alignItems: 'center' }}>
                <CloudUpload sx={{ mr: 1 }} />
                Attachments
              </Typography>
              <Alert severity="info" data-testid="quote-attachments-unavailable">
                File attachments for quotes are not available yet: the CRM cannot store uploaded
                files permanently. Send any extra files to the customer by email.
              </Alert>
            </Grid>
          </Grid>
        </DialogContent>

        <DialogActions sx={{ px: 3, pb: 3 }}>
          <Button onClick={guard.requestClose} disabled={loading}>
            Cancel
          </Button>
          <Button
            variant="contained"
            onClick={handleSubmit}
            disabled={loading || !formData.company || lineItems.length === 0}
            startIcon={loading ? <CircularProgress size={16} /> : null}
          >
            {loading ? 'Saving...' : mode === 'create' ? 'Create Quote' : 'Update Quote'}
          </Button>
        </DialogActions>
      </Dialog>
      {guard.question}
    </LocalizationProvider>
  );
};

export default QuoteForm;
