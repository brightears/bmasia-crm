import React, { useState, useEffect, useRef } from 'react';
import { logApiError } from '../utils/logApiError';
import { isUnanswered, maybeSavedMessage, NoAnswerError } from '../utils/documentEmail';
import { trackSend } from '../utils/unansweredSends';
import { useSendAgain } from '../hooks/useSendAgain';
import {
  Dialog,
  DialogTitle,
  DialogContent,
  DialogActions,
  Button,
  TextField,
  FormControl,
  FormHelperText,
  InputLabel,
  Select,
  MenuItem,
  Box,
  Typography,
  IconButton,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  Paper,
  Divider,
  Switch,
  FormControlLabel,
  Alert,
  GridLegacy as Grid,
  InputAdornment,
  Autocomplete,
  LinearProgress,
} from '@mui/material';
import {
  Add,
  Delete,
  Calculate,
  Receipt,
  Save,
  Close,
} from '@mui/icons-material';
import { DatePicker } from '@mui/x-date-pickers/DatePicker';
import { LocalizationProvider } from '@mui/x-date-pickers/LocalizationProvider';
import { AdapterDateFns } from '@mui/x-date-pickers/AdapterDateFns';
import { Invoice, InvoiceLineItem, CompanyOption, Contract } from '../types';
import ApiService from '../services/api';
import RecipientFallback, { noRecipientMessage } from './RecipientFallback';
import { useDiscardGuard } from '../hooks/useDiscardGuard';
import DocumentIssuerField from './DocumentIssuerField';
import { DOCUMENT_BILLING_ENTITIES, effectiveBillingEntity, issuerPaymentTerms, documentValidationMessage } from '../utils/documentTailoring';
import { documentZoneLinks } from '../utils/contractZones';
import { formatMoney } from '../theme';
import { isTemporaryInvoiceNumber } from '../utils/invoiceNumber';
import MailSender from './MailSender';
import { formatCalendarDate, parseCalendarDate } from '../utils/calendarDate';

interface InvoiceFormProps {
  open: boolean;
  onClose: () => void;
  onSave: (invoice: Invoice) => void;
  invoice: Invoice | null;
  mode: 'create' | 'edit';
  companies: CompanyOption[];
  /** The companies are still being loaded. */
  companiesLoading?: boolean;
  initialCompanyId?: string;
  initialContractId?: string;
  /** A save or send that failed and is not shown in the form itself: the message names the invoice, for the page to show. */
  onLateProblem?: (message: string) => void;
  /** A save got no answer and may have worked: load the list again. Called when the form is closed. */
  onMaybeSaved?: () => void;
}

// Statuses an invoice can be emailed in (crm_app/services/invoice_status.py).
const SENDABLE_STATUSES = ['Draft', 'Sent', 'Overdue', 'Paid'];

const paymentTermsOptions = [
  { value: 'Net 15', label: 'Net 15 days' },
  { value: 'Net 30', label: 'Net 30 days' },
  { value: 'Net 45', label: 'Net 45 days' },
  { value: 'Net 60', label: 'Net 60 days' },
  { value: 'Due on Receipt', label: 'Due on Receipt' },
  { value: 'Custom', label: 'Custom' },
];

const PRODUCT_OPTIONS = [
  {
    code: 'soundtrack_essential',
    name: 'Soundtrack Your Brand',
    description: '100+ million tracks, Personalized music design and support services',
    thailandOnly: false,
  },
  {
    code: 'beat_breeze',
    name: 'Beat Breeze',
    description: '100,000+ tracks, Public performance licenses included',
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
    description: 'Includes a 1-year warranty, Shipping costs covered',
    thailandOnly: false,
  },
  {
    code: 'custom',
    name: 'Custom (Manual Entry)',
    description: '',
    thailandOnly: false,
  },
];

const defaultLineItem: InvoiceLineItem = {
  product_service: '',
  description: '',
  quantity: 1,
  unit_price: 0,
  tax_rate: 0,
  total: 0,
  service_period_start: null,
  service_period_end: null,
};

interface PaymentSchedule {
  issueDate: Date | null;
  paymentTerms: string;
  dueDate: Date | null;
}

// The due date the payment terms give, or null when they give none ("Custom", free text, no valid issue date).
const dueDateFromTerms = (issueDate: Date | null, paymentTerms: string): Date | null => {
  const days = paymentTerms === 'Due on Receipt' ? 0 : Number(paymentTerms.match(/^Net (\d+)$/)?.[1] ?? NaN);
  if (!issueDate || isNaN(issueDate.getTime()) || isNaN(days)) return null;
  const dueDate = new Date(issueDate);
  dueDate.setDate(dueDate.getDate() + days);
  return dueDate;
};

const newInvoiceSchedule = (): PaymentSchedule => {
  const issueDate = new Date();
  return { issueDate, paymentTerms: 'Net 30', dueDate: dueDateFromTerms(issueDate, 'Net 30') };
};

const InvoiceForm: React.FC<InvoiceFormProps> = ({
  open,
  onClose,
  onSave,
  invoice,
  mode,
  companies,
  companiesLoading = false,
  initialCompanyId,
  initialContractId,
  onLateProblem,
  onMaybeSaved,
}) => {
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [sendFallback, setSendFallback] = useState<{ invoice: Invoice; message: string } | null>(null);
  const dialogContentRef = useRef<HTMLDivElement>(null);

  // Form fields
  const [invoiceNumber, setInvoiceNumber] = useState('');
  const [companyId, setCompanyId] = useState('');
  const [contractId, setContractId] = useState('');
  const ownCompanyValues = useRef<{ contractId: string; taxRates: number[] }>({ contractId: '', taxRates: [] });
  const [schedule, setSchedule] = useState<PaymentSchedule>(newInvoiceSchedule);
  const { issueDate, paymentTerms, dueDate } = schedule;
  const [paymentTermsText, setPaymentTermsText] = useState('');
  const [notes, setNotes] = useState('');
  const [lineItems, setLineItems] = useState<InvoiceLineItem[]>([defaultLineItem]);
  const [discountAmount, setDiscountAmount] = useState(0);
  const [sendEmail, setSendEmail] = useState(false);
  const sendAgain = useSendAgain('invoice', invoice?.id, open && mode === 'edit' && sendEmail);
  const [currency, setCurrency] = useState<string>('USD');
  const [billingEntity, setBillingEntity] = useState('');
  const currencyEdited = useRef(false);
  const paymentTextEdited = useRef(false);
  const [servicePeriodStart, setServicePeriodStart] = useState<Date | null>(null);
  const [servicePeriodEnd, setServicePeriodEnd] = useState<Date | null>(null);
  const [propertyName, setPropertyName] = useState('');

  // The selected company's contracts. They only fill the dropdown: contractId never depends on them.
  const [contracts, setContracts] = useState<Contract[]>([]);
  const [contractsStatus, setContractsStatus] = useState<'loading' | 'loaded' | 'failed'>('loading');
  // A new invoice started from a company or contract shows its fields only once they are filled in from it,
  // so data that arrives late can never replace something the user typed.
  const [waitingToFillIn, setWaitingToFillIn] = useState(false);
  const fillInDataLoading = companiesLoading || (!!contractId && contractsStatus === 'loading');
  // Counts up to drop the answers to older invoice number requests.
  const invoiceNumberRequest = useRef(0);

  // Company country for smart VAT/currency
  const selectedCompanyCountry = companies.find(c => c.id === companyId)?.country || '';

  // Track which unit price field is focused (show raw number when editing)
  const [focusedPriceIndex, setFocusedPriceIndex] = useState<number | null>(null);
  const effectiveIssuer = effectiveBillingEntity(billingEntity, companies.find(c => c.id === companyId)?.billing_entity);

  // Input adornments show the currency code ("THB"), as in the house money format.
  const getCurrencySymbol = (currencyCode: string): string => currencyCode || 'USD';

  // Determine tax label based on company country (same as QuoteForm)
  const getTaxLabel = (): string => {
    const selectedCompany = companies.find(c => c.id === companyId);
    if (selectedCompany) {
      if (selectedCompanyCountry === 'Thailand' ||
          selectedCompany.billing_entity?.includes('Thailand')) {
        return 'VAT:';
      }
    }
    return 'Tax:';
  };

  // Get smart tax rate based on company country
  const getSmartTaxRate = (): number => {
    return selectedCompanyCountry === 'Thailand' ? 7 : 0;
  };

  // Scroll to top when error appears so user can see it
  useEffect(() => {
    if (error && dialogContentRef.current) {
      dialogContentRef.current.scrollTo({ top: 0, behavior: 'smooth' });
    }
  }, [error]);

  // The form stays in place for one invoice after the other. A save that finishes after it was closed must not
  // close, block or write into the form of the next one.
  const formSession = useRef(0);
  const maybeSaved = useRef(false);
  const openRecord = useRef<string | undefined>();
  openRecord.current = open && mode === 'edit' ? invoice?.id : undefined;
  useEffect(() => {
    formSession.current += 1;
    if (maybeSaved.current) onMaybeSaved?.();
    maybeSaved.current = false;
    setLoading(false);
    setSendFallback(null);
  }, [open, mode, invoice]);

  useEffect(() => {
    if (open) {
      invoiceNumberRequest.current += 1;
      setWaitingToFillIn(false);
      setContracts([]);
      setContractsStatus('loading');
      if (mode === 'create') {
        resetForm();
        // Pre-fill from query params (e.g., from Contract/Quote detail)
        if (initialCompanyId) {
          setCompanyId(initialCompanyId);
          setContractId(initialContractId || '');
          setWaitingToFillIn(true);
        } else {
          generateInvoiceNumber();
        }
      } else if (invoice) {
        populateForm(invoice);
      }
    }
  }, [open, mode, invoice]);

  useEffect(() => {
    if (!open || !companyId) return;
    let current = true;
    const loadContracts = async () => {
      setContracts([]);
      setContractsStatus('loading');
      try {
        const response = await ApiService.getContracts({ company: companyId, page_size: 1000 });
        if (!current) return;
        setContracts(response.results);
        setContractsStatus('loaded');
      } catch (err) {
        if (!current) return;
        logApiError('Failed to load contracts:', err);
        setContractsStatus('failed');
      }
    };
    loadContracts();
    return () => { current = false; };
  }, [open, companyId]);

  // Fill in a new invoice once the data it is started from is loaded, or could not be loaded.
  useEffect(() => {
    if (!open || !waitingToFillIn || fillInDataLoading) return;
    handleCompanyChange(companyId);
    if (contractId) handleContractChange(contractId);
    setWaitingToFillIn(false);
  }, [open, waitingToFillIn, fillInDataLoading]);

  // A changed issue date or changed payment terms recalculate the due date. This is deliberately not an
  // effect: loading an invoice sets the same fields and must keep its stored due date.
  const changeSchedule = (change: Partial<Pick<PaymentSchedule, 'issueDate' | 'paymentTerms'>>) => {
    setSchedule(prev => {
      const next = { ...prev, ...change };
      if (next.issueDate?.getTime() === prev.issueDate?.getTime() && next.paymentTerms === prev.paymentTerms) return prev;
      return { ...next, dueDate: dueDateFromTerms(next.issueDate, next.paymentTerms) ?? prev.dueDate };
    });
  };

  const resetForm = () => {
    setInvoiceNumber('');
    setCompanyId('');
    setContractId('');
    setSchedule(newInvoiceSchedule());
    setPaymentTermsText('');
    setNotes('');
    setLineItems([defaultLineItem]);
    setDiscountAmount(0);
    setSendEmail(false);
    setCurrency('USD');
    setBillingEntity('');
    currencyEdited.current = false;
    paymentTextEdited.current = false;
    setServicePeriodStart(null);
    setServicePeriodEnd(null);
    setPropertyName('');
    setError('');
  };

  const populateForm = (invoice: Invoice) => {
    setInvoiceNumber(invoice.invoice_number);
    setCompanyId(invoice.company || '');
    setContractId(invoice.contract || '');
    setSchedule({
      issueDate: parseCalendarDate(invoice.issue_date),
      paymentTerms: invoice.payment_terms || 'Net 30',
      dueDate: parseCalendarDate(invoice.due_date),
    });
    setPaymentTermsText(invoice.payment_terms_text || '');
    setNotes(invoice.notes || '');
    setLineItems(invoice.line_items?.length > 0
      ? invoice.line_items.map(item => ({
          ...item,
          product_service: item.product_service || '',
          service_period_start: item.service_period_start || null,
          service_period_end: item.service_period_end || null,
          total: item.total || item.line_total || (item.quantity * item.unit_price * (1 + item.tax_rate / 100)),
        }))
      : [defaultLineItem]);
    setDiscountAmount(invoice.discount_amount || 0);
    setCurrency(invoice.currency || 'USD');
    setBillingEntity(invoice.billing_entity || '');
    currencyEdited.current = true;
    paymentTextEdited.current = true;
    setServicePeriodStart(parseCalendarDate(invoice.service_period_start));
    setServicePeriodEnd(parseCalendarDate(invoice.service_period_end));
    setPropertyName(invoice.property_name || '');
    setSendEmail(false);
    setError('');
  };

  const generateInvoiceNumber = async (entity?: string) => {
    invoiceNumberRequest.current += 1;
    const request = invoiceNumberRequest.current;
    try {
      // Call backend for sequential entity-based numbering (INV-TH-2026-0001 / INV-HK-2026-0001)
      const number = await ApiService.getNextInvoiceNumber(entity || '');
      if (request !== invoiceNumberRequest.current) return;
      setInvoiceNumber(number);
    } catch (err) {
      if (request !== invoiceNumberRequest.current) return;
      // Fallback to client-generated number if API fails
      logApiError('Failed to get next invoice number:', err);
      const prefix = entity?.includes('Thailand') ? 'INV-TH' : 'INV-HK';
      const year = new Date().getFullYear();
      const random = Math.floor(Math.random() * 1000).toString().padStart(3, '0');
      setInvoiceNumber(`${prefix}-${year}-${random}`);
    }
  };

  // Handle company selection with smart currency default
  const handleCompanyChange = (newCompanyId: string) => {
    // The contract and VAT rates belong to the company. Back on the stored invoice's own company, the form shows
    // again what was there before, so choosing the wrong company and correcting it changes nothing.
    const ownCompany = mode === 'edit' ? invoice?.company : undefined;
    const backToOwnCompany = !!ownCompany && newCompanyId === ownCompany && companyId !== ownCompany;
    if (newCompanyId !== companyId) {
      if (ownCompany && companyId === ownCompany) {
        ownCompanyValues.current = { contractId, taxRates: lineItems.map(item => item.tax_rate) };
      }
      setContractId(backToOwnCompany ? ownCompanyValues.current.contractId : '');
    }
    setCompanyId(newCompanyId);

    const selectedCompany = companies.find(c => c.id === newCompanyId);
    if (selectedCompany) {
      const country = selectedCompany.country || '';

      // Smart currency default based on country (same as QuoteForm)
      const smartCurrency = country === 'Thailand' ? 'THB' : 'USD';
      if (!currencyEdited.current) setCurrency(smartCurrency);

      // Blank payment wording resolves from the effective issuer at render time.
      // Changing a customer must not overwrite explicitly tailored wording.

      // Update existing line items' tax rates to match new country
      const smartTaxRate = country === 'Thailand' ? 7 : 0;
      setLineItems(prev => prev.map((item, index) => {
        const taxRate = (backToOwnCompany ? ownCompanyValues.current.taxRates[index] : undefined) ?? smartTaxRate;
        return { ...item, tax_rate: taxRate, total: item.quantity * item.unit_price * (1 + taxRate / 100) };
      }));

      // Re-generate entity-based invoice number (only in create mode)
      if (mode === 'create') {
        generateInvoiceNumber(effectiveBillingEntity(billingEntity, selectedCompany.billing_entity));
      }
    }
  };

  // Handle contract selection with auto-fill
  const handleContractChange = (newContractId: string) => {
    setContractId(newContractId);

    if (!newContractId) return;

    const selectedContract = contracts.find(c => c.id === newContractId);
    if (selectedContract) {
      // Auto-fill currency from contract
      if (!currencyEdited.current) setCurrency(selectedContract.currency);
      const inheritedIssuer = billingEntity || selectedContract.billing_entity || '';
      setBillingEntity(inheritedIssuer);
      if (mode === 'create') {
        generateInvoiceNumber(effectiveBillingEntity(inheritedIssuer, companies.find(c => c.id === selectedContract.company)?.billing_entity));
      }
      const matchedTerms = paymentTermsOptions.find(opt => opt.value === selectedContract.payment_terms);
      if (!paymentTextEdited.current) {
        setPaymentTermsText(existing => existing || selectedContract.payment_custom || (!matchedTerms ? selectedContract.payment_terms : '') || '');
      }

      // Auto-fill payment terms from contract
      if (selectedContract.payment_terms) {
        changeSchedule({ paymentTerms: matchedTerms ? matchedTerms.value : 'Custom' });
      }

      // Auto-fill line items from contract, with the contract's own tax rate unless a line has one
      const contractTaxRate = selectedContract.tax_rate == null ? getSmartTaxRate() : parseFloat(String(selectedContract.tax_rate));

      // Prefer contract line items when available (new system)
      if (selectedContract.line_items && selectedContract.line_items.length > 0) {
        setLineItems(selectedContract.line_items.map((item: any) => {
          const qty = parseFloat(String(item.quantity)) || 1;
          const price = parseFloat(String(item.unit_price)) || 0;
          const discount = parseFloat(String(item.discount_percentage)) || 0;
          const tax = item.tax_rate == null ? contractTaxRate : parseFloat(String(item.tax_rate));
          const subtotal = qty * price * (1 - discount / 100);
          return {
            product_service: item.product_service || '',
            description: item.description || '',
            quantity: qty,
            unit_price: price,
            tax_rate: tax,
            total: subtotal * (1 + tax / 100),
            service_period_start: null,
            service_period_end: null,
          };
        }));
      } else {
        // Fallback: compute from zones (legacy contracts without line items)
        const billingDesc = selectedContract.billing_frequency || 'Service';
        const contractValue = parseFloat(String(selectedContract.value)) || 0;
        const activeZones: any[] = documentZoneLinks(selectedContract);
        const soundtrackZones = activeZones.filter((z: any) => z.zone_platform === 'soundtrack');
        const beatBreezeZones = activeZones.filter((z: any) => z.zone_platform === 'beatbreeze');
        const zoneCount = activeZones.length || 1;
        const perZonePrice = Math.round((contractValue / zoneCount) * 100) / 100;

        if (soundtrackZones.length > 0 && beatBreezeZones.length > 0) {
          setLineItems([
            {
              product_service: 'Soundtrack Your Brand',
              description: soundtrackZones.map((z: any) => z.zone_name).join(', '),
              quantity: soundtrackZones.length,
              unit_price: perZonePrice,
              tax_rate: contractTaxRate,
              total: soundtrackZones.length * perZonePrice * (1 + contractTaxRate / 100),
              service_period_start: null,
              service_period_end: null,
            },
            {
              product_service: 'Beat Breeze',
              description: beatBreezeZones.map((z: any) => z.zone_name).join(', '),
              quantity: beatBreezeZones.length,
              unit_price: perZonePrice,
              tax_rate: contractTaxRate,
              total: beatBreezeZones.length * perZonePrice * (1 + contractTaxRate / 100),
              service_period_start: null,
              service_period_end: null,
            },
          ]);
        } else {
          let productService = '';
          let description = `${selectedContract.contract_number} - ${billingDesc} Subscription`;
          if (activeZones.length > 0) {
            const serviceName = soundtrackZones.length > 0 ? 'Soundtrack Your Brand' : 'Beat Breeze';
            productService = serviceName;
            description = activeZones.map((z: any) => z.zone_name).join(', ');
          }
          setLineItems([{
            product_service: productService,
            description,
            quantity: zoneCount,
            unit_price: perZonePrice,
            tax_rate: contractTaxRate,
            total: contractValue * (1 + contractTaxRate / 100),
            service_period_start: null,
            service_period_end: null,
          }]);
        }
      }

      // Auto-fill service period from contract dates
      if (selectedContract.start_date) {
        setServicePeriodStart(parseCalendarDate(selectedContract.start_date));
      }
      if (selectedContract.end_date) {
        setServicePeriodEnd(parseCalendarDate(selectedContract.end_date));
      }

      // Auto-fill property name from contract zones
      const activeZones: any[] = documentZoneLinks(selectedContract);
      const propertyNames = Array.from(new Set(activeZones.map((z: any) => z.property_name).filter(Boolean))) as string[];
      if (propertyNames.length > 0) {
        setPropertyName(propertyNames.join(', '));
      }
    }
  };

  const handleLineItemChange = (index: number, field: keyof InvoiceLineItem | 'product_code', value: any) => {
    const updatedItems = [...lineItems];
    updatedItems[index] = {
      ...updatedItems[index],
      [field]: value,
    };

    // Calculate total for the line item
    if (field === 'quantity' || field === 'unit_price' || field === 'tax_rate') {
      const item = updatedItems[index];
      const subtotal = item.quantity * item.unit_price;
      const taxAmount = subtotal * (item.tax_rate / 100);
      item.total = subtotal + taxAmount;
    }

    // Handle product selection from dropdown
    if (field === 'product_code') {
      const product = PRODUCT_OPTIONS.find(p => p.code === value);
      if (product && product.code !== 'custom') {
        updatedItems[index] = {
          ...updatedItems[index],
          product_service: product.name,
          description: product.description,
        };
      } else if (product?.code === 'custom') {
        updatedItems[index] = {
          ...updatedItems[index],
          product_service: '',
        };
      }
    }

    setLineItems(updatedItems);
  };

  const addLineItem = () => {
    // Smart tax rate default based on company country (same as QuoteForm)
    const smartTaxRate = getSmartTaxRate();
    setLineItems([...lineItems, { ...defaultLineItem, tax_rate: smartTaxRate, product_service: '', service_period_start: null, service_period_end: null }]);
  };

  const removeLineItem = (index: number) => {
    if (lineItems.length > 1) {
      const updatedItems = lineItems.filter((_, i) => i !== index);
      setLineItems(updatedItems);
    }
  };

  const calculateTotals = () => {
    const subtotal = lineItems.reduce((sum, item) => sum + (Number(item.quantity) * Number(item.unit_price)), 0);
    const taxAmount = lineItems.reduce((sum, item) => sum + (Number(item.quantity) * Number(item.unit_price) * Number(item.tax_rate) / 100), 0);
    const total = subtotal + taxAmount - discountAmount;

    return {
      subtotal,
      taxAmount,
      total: Math.max(0, total), // Ensure total is not negative
    };
  };

  const handleSubmit = async () => {
    const session = formSession.current;
    const isOpenStill = () => session === formSession.current;
    try {
      setLoading(true);
      setError('');

      // Validation
      if (!invoiceNumber.trim()) {
        setError('Invoice number is required');
        return;
      }
      if (!companyId) {
        setError('Company is required');
        return;
      }
      if (!issueDate) {
        setError('Issue date is required');
        return;
      }
      if (!dueDate) {
        setError('Due date is required');
        return;
      }
      if (formatCalendarDate(dueDate)! < formatCalendarDate(issueDate)!) {
        setError('The due date is before the issue date.');
        return;
      }
      if (lineItems.length === 0 || lineItems.every(item => !item.description.trim() && !item.product_service?.trim())) {
        setError('At least one line item is required');
        return;
      }

      const totals = calculateTotals();

      const invoiceData = {
        invoice_number: invoiceNumber,
        company: companyId,
        contract: contractId || null,
        issue_date: formatCalendarDate(issueDate),
        due_date: formatCalendarDate(dueDate),
        service_period_start: servicePeriodStart ? formatCalendarDate(servicePeriodStart) : null,
        service_period_end: servicePeriodEnd ? formatCalendarDate(servicePeriodEnd) : null,
        property_name: propertyName,
        payment_terms: paymentTerms,
        payment_terms_text: paymentTermsText,
        notes,
        line_items: lineItems
          .filter(item => item.description.trim() || item.product_service?.trim())
          .map(item => ({
            ...item,
            product_service: item.product_service || '',
            service_period_start: item.service_period_start || null,
            service_period_end: item.service_period_end || null,
          })),
        amount: Math.round(totals.subtotal * 100) / 100,
        tax_amount: Math.round(totals.taxAmount * 100) / 100,
        discount_amount: Math.round(discountAmount * 100) / 100,
        total_amount: Math.round(totals.total * 100) / 100,
        currency: currency,
        billing_entity: billingEntity,
        // A new invoice starts as Draft. Editing never sends a status: it changes only through
        // its own actions (Mark as Sent, Send via Email, Mark as Paid), never by saving the form.
        ...(mode === 'create' ? { status: 'Draft' as const } : {}),
      };

      let savedInvoice: Invoice;
      if (mode === 'create') {
        savedInvoice = await ApiService.createInvoice(invoiceData);
      } else {
        savedInvoice = await ApiService.updateInvoice(invoice!.id, invoiceData);
      }

      // Send email if requested
      if (sendEmail && !isTemporaryInvoiceNumber(savedInvoice.invoice_number) && savedInvoice.id) {
        try {
          await trackSend('invoice', savedInvoice.id, () => ApiService.sendInvoice(savedInvoice.id));
        } catch (emailError) {
          // The invoice is saved either way. When no contact is set to receive
          // invoices, say so and let the user choose the recipients.
          const noRecipient = noRecipientMessage(emailError);
          if (noRecipient) {
            onSave(savedInvoice);
            const message = `Invoice ${savedInvoice.invoice_number} is saved but was not sent. ${noRecipient}`;
            if (isOpenStill()) setSendFallback({ invoice: savedInvoice, message });
            else onLateProblem?.(message);
            return;
          }
          logApiError('Failed to send invoice email:', emailError);
          // The invoice is saved and the form closes, so the page says what happened to the email.
          onLateProblem?.(`Invoice ${savedInvoice.invoice_number} is saved${emailError instanceof NoAnswerError
            ? '. No answer came from the server, so the email may or may not have gone out. Wait a minute and look at the email history of the invoice before sending it again.'
            : ' but could not be sent. Open it to try again.'}`);
        }
      }

      const closeToo = isOpenStill();
      onSave(savedInvoice);
      if (closeToo) onClose();
      else if (openRecord.current === savedInvoice.id) setError('Your earlier change to this invoice has been saved by now. This form still shows the values from before it: close it and open it again.');
    } catch (err: any) {
      logApiError('Invoice save error:', err);
      // Parse DRF field-level errors (e.g. {"company": ["This field is required."]})
      const unanswered = isUnanswered(err);
      const name = invoiceNumber ? `Invoice ${invoiceNumber}` : 'The new invoice';
      const message = unanswered ? maybeSavedMessage(name, mode === 'create') : documentValidationMessage(err.response?.data, 'Failed to save invoice');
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

  // House money format, e.g. "THB 108,000".
  const formatCurrency = (value: number, currencyCode: string = currency): string => formatMoney(value, currencyCode);

  const totals = calculateTotals();
  const guard = useDiscardGuard(open, onClose);

  return (
    <>
    <Dialog
      open={open}
      onClose={guard.onDialogClose}
      maxWidth="lg"
      fullWidth
      scroll="paper"
    >
      <DialogTitle sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
        <Box sx={{ display: 'flex', alignItems: 'center' }}>
          <Receipt sx={{ mr: 1 }} />
          <Typography variant="h6">
            {mode === 'create' ? 'Create New Invoice' : 'Edit Invoice'}
          </Typography>
        </Box>
        <IconButton aria-label="Close" onClick={guard.requestClose} size="small">
          <Close />
        </IconButton>
      </DialogTitle>

      <DialogContent ref={dialogContentRef} {...guard.contentProps}>
        {waitingToFillIn && (
          <Box sx={{ py: 4 }} role="status">
            <Typography gutterBottom>
              {contractId ? 'Loading the contract details…' : 'Loading the company details…'}
            </Typography>
            <LinearProgress />
          </Box>
        )}
        {!waitingToFillIn && <LocalizationProvider dateAdapter={AdapterDateFns}>
          <Box sx={{ mt: 2 }}>
            {error && (
              <Alert severity="error" sx={{ mb: 2 }}>
                {error}
              </Alert>
            )}

            {/* Header Information */}
            <Paper sx={{ p: 3, mb: 3 }}>
              <Typography variant="h6" gutterBottom>
                Invoice Information
              </Typography>
              <Grid container spacing={3}>
                <Grid item xs={12} md={6}>
                  <TextField
                    fullWidth
                    label="Invoice Number"
                    value={invoiceNumber}
                    onChange={(e) => {
                      invoiceNumberRequest.current += 1;
                      setInvoiceNumber(e.target.value);
                    }}
                    required
                    helperText={isTemporaryInvoiceNumber(invoiceNumber)
                      ? 'Temporary number. Replace it with the QuickBooks number (for example HK260181) before sending.'
                      : ''}
                  />
                </Grid>
                <Grid item xs={12} md={6}>
                  <Autocomplete
                    options={companies}
                    value={companies.find(c => c.id === companyId) || null}
                    onChange={(_e, newValue) => handleCompanyChange(newValue?.id || '')}
                    getOptionLabel={(option) => `${option.name}${option.country ? ` (${option.country})` : ''}`}
                    isOptionEqualToValue={(option, value) => option.id === value.id}
                    renderInput={(params) => (
                      <TextField
                        {...params}
                        label="Company"
                        required
                      />
                    )}
                  />
                </Grid>
                <Grid item xs={12} md={6}>
                  <FormControl fullWidth error={!!companyId && contractsStatus === 'failed'}>
                    <InputLabel>Contract (Optional)</InputLabel>
                    <Select
                      value={contractId}
                      onChange={(e) => handleContractChange(e.target.value)}
                      label="Contract (Optional)"
                      disabled={!companyId}
                    >
                      <MenuItem value="">
                        <em>No Contract (Standalone Invoice)</em>
                      </MenuItem>
                      {contractId && !contracts.some(c => c.id === contractId) && (
                        <MenuItem value={contractId}>
                          {(contractId === invoice?.contract && invoice.contract_number) || 'Selected contract'}
                        </MenuItem>
                      )}
                      {companyId && contractsStatus === 'loading' && <MenuItem disabled>Loading contracts…</MenuItem>}
                      {contracts.map((contract) => (
                        <MenuItem key={contract.id} value={contract.id}>
                          {contract.contract_number} - {formatCurrency(contract.value, contract.currency)}
                        </MenuItem>
                      ))}
                    </Select>
                    {companyId && contractsStatus === 'failed' && (
                      <FormHelperText>The company's contracts could not be loaded.</FormHelperText>
                    )}
                  </FormControl>
                </Grid>
                <Grid item xs={12} md={6}>
                  <TextField
                    select
                    fullWidth
                    label="Currency"
                    value={currency}
                    onChange={event => {
                      currencyEdited.current = true;
                      setCurrency(event.target.value);
                    }}
                    helperText="Independent of issuer and customer country. Confirm the agreed tax treatment separately."
                  >
                    {['USD', 'THB', 'SGD'].map(code => <MenuItem key={code} value={code}>{code}</MenuItem>)}
                  </TextField>
                </Grid>
                <Grid item xs={12}>
                  <DocumentIssuerField
                    value={billingEntity}
                    companyEntity={companies.find(c => c.id === companyId)?.billing_entity}
                    onChange={value => {
                      setBillingEntity(value);
                      if (mode === 'create') {
                        generateInvoiceNumber(effectiveBillingEntity(value, companies.find(c => c.id === companyId)?.billing_entity));
                      }
                    }}
                  />
                </Grid>
                <Grid item xs={12} md={6}>
                  <TextField
                    fullWidth
                    label="Property Name"
                    value={propertyName}
                    onChange={(e) => setPropertyName(e.target.value)}
                    placeholder="e.g., Paradise Island Resort"
                    helperText="Optional — shown in Bill To section on PDF"
                  />
                </Grid>
                <Grid item xs={12} md={6}>
                  <FormControl fullWidth>
                    <InputLabel>Payment Terms</InputLabel>
                    <Select
                      value={paymentTerms}
                      onChange={(e) => changeSchedule({ paymentTerms: e.target.value })}
                      label="Payment Terms"
                    >
                      {paymentTermsOptions.map((option) => (
                        <MenuItem key={option.value} value={option.value}>
                          {option.label}
                        </MenuItem>
                      ))}
                    </Select>
                  </FormControl>
                </Grid>
                <Grid item xs={12} md={6}>
                  <DatePicker
                    label="Issue Date"
                    value={issueDate}
                    onChange={value => changeSchedule({ issueDate: value })}
                    slotProps={{
                      textField: {
                        fullWidth: true,
                        required: true,
                      },
                    }}
                  />
                </Grid>
                <Grid item xs={12} md={6}>
                  <DatePicker
                    label="Due Date"
                    value={dueDate}
                    onChange={value => setSchedule(prev => ({ ...prev, dueDate: value }))}
                    slotProps={{
                      textField: {
                        fullWidth: true,
                        required: true,
                      },
                    }}
                  />
                </Grid>
                <Grid item xs={12} md={6}>
                  <DatePicker
                    label="Service Period Start"
                    value={servicePeriodStart}
                    onChange={setServicePeriodStart}
                    slotProps={{
                      textField: {
                        fullWidth: true,
                        helperText: 'Optional — auto-filled from contract',
                      },
                      field: { clearable: true },
                    }}
                  />
                </Grid>
                <Grid item xs={12} md={6}>
                  <DatePicker
                    label="Service Period End"
                    value={servicePeriodEnd}
                    onChange={setServicePeriodEnd}
                    slotProps={{
                      textField: {
                        fullWidth: true,
                        helperText: 'Optional — auto-filled from contract',
                      },
                      field: { clearable: true },
                    }}
                  />
                </Grid>
              </Grid>
            </Paper>

            {/* Line Items */}
            <Paper sx={{ p: 3, mb: 3 }}>
              <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', mb: 2 }}>
                <Typography variant="h6">
                  Line Items
                </Typography>
                <Button
                  variant="outlined"
                  startIcon={<Add />}
                  onClick={addLineItem}
                  size="small"
                >
                  Add Item
                </Button>
              </Box>

              <TableContainer>
                <Table size="small">
                  <TableHead>
                    <TableRow>
                      <TableCell width="180">Product/Service</TableCell>
                      <TableCell>Description</TableCell>
                      <TableCell width="80">Qty</TableCell>
                      <TableCell width="140">Unit Price</TableCell>
                      <TableCell width="80">{getTaxLabel().replace(':', '')} (%)</TableCell>
                      <TableCell width="130">Total</TableCell>
                      <TableCell width="50">Actions</TableCell>
                    </TableRow>
                  </TableHead>
                  <TableBody>
                    {lineItems.map((item, index) => (
                      <React.Fragment key={index}>
                        <TableRow>
                          <TableCell>
                            <FormControl fullWidth size="small">
                              <Select
                                value={
                                  PRODUCT_OPTIONS.find(p => p.name === item.product_service)?.code || 'custom'
                                }
                                onChange={(e) => {
                                  const code = e.target.value;
                                  handleLineItemChange(index, 'product_code', code);
                                  if (code === 'custom') {
                                    handleLineItemChange(index, 'product_service', '');
                                  }
                                }}
                                displayEmpty
                              >
                                {PRODUCT_OPTIONS.filter(p => !p.thailandOnly || selectedCompanyCountry === 'Thailand').map(product => (
                                  <MenuItem key={product.code} value={product.code}>
                                    {product.name}
                                  </MenuItem>
                                ))}
                              </Select>
                            </FormControl>
                            {!PRODUCT_OPTIONS.find(p => p.name === item.product_service) && item.product_service !== '' && (
                              <TextField
                                fullWidth
                                size="small"
                                value={item.product_service || ''}
                                onChange={(e) => handleLineItemChange(index, 'product_service', e.target.value)}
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
                              minRows={1}
                              maxRows={3}
                              value={item.description}
                              onChange={(e) => handleLineItemChange(index, 'description', e.target.value)}
                              placeholder="Enter description..."
                            />
                          </TableCell>
                          <TableCell>
                            <TextField
                              size="small"
                              type="number"
                              value={Math.round(item.quantity)}
                              onChange={(e) => handleLineItemChange(index, 'quantity', parseInt(e.target.value) || 0)}
                              inputProps={{ min: 0, step: 1 }}
                              sx={{ '& input::-webkit-outer-spin-button, & input::-webkit-inner-spin-button': { WebkitAppearance: 'none', margin: 0 }, '& input[type=number]': { MozAppearance: 'textfield' } }}
                            />
                          </TableCell>
                          <TableCell>
                            <TextField
                              size="small"
                              type="text"
                              value={focusedPriceIndex === index
                                ? item.unit_price
                                : new Intl.NumberFormat('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 }).format(item.unit_price)
                              }
                              onChange={(e) => {
                                const cleaned = e.target.value.replace(/[^0-9.]/g, '');
                                handleLineItemChange(index, 'unit_price', parseFloat(cleaned) || 0);
                              }}
                              onFocus={() => setFocusedPriceIndex(index)}
                              onBlur={() => setFocusedPriceIndex(null)}
                              InputProps={{
                                startAdornment: <InputAdornment position="start">{getCurrencySymbol(currency)}</InputAdornment>,
                              }}
                            />
                          </TableCell>
                          <TableCell>
                            <TextField
                              size="small"
                              type="number"
                              value={Math.round(item.tax_rate)}
                              onChange={(e) => handleLineItemChange(index, 'tax_rate', parseInt(e.target.value) || 0)}
                              inputProps={{ min: 0, max: 100, step: 1 }}
                              sx={{ '& input::-webkit-outer-spin-button, & input::-webkit-inner-spin-button': { WebkitAppearance: 'none', margin: 0 }, '& input[type=number]': { MozAppearance: 'textfield' } }}
                            />
                          </TableCell>
                          <TableCell>
                            <Typography variant="body2" fontWeight="medium">
                              {formatCurrency(item.total, currency)}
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
                        {/* Per-line service period row */}
                        <TableRow>
                          <TableCell colSpan={7} sx={{ py: 0.5, borderBottom: index < lineItems.length - 1 ? '2px solid #e0e0e0' : undefined }}>
                            <Box sx={{ display: 'flex', gap: 2, alignItems: 'center', pl: 1 }}>
                              <Typography variant="caption" color="text.secondary" sx={{ whiteSpace: 'nowrap' }}>
                                Service Period:
                              </Typography>
                              <DatePicker
                                value={parseCalendarDate(item.service_period_start)}
                                onChange={(date) => handleLineItemChange(index, 'service_period_start', date ? formatCalendarDate(date) : null)}
                                slotProps={{
                                  textField: {
                                    size: 'small',
                                    sx: { width: 160 },
                                    placeholder: 'Start',
                                  },
                                  field: { clearable: true },
                                }}
                              />
                              <Typography variant="caption" color="text.secondary">to</Typography>
                              <DatePicker
                                value={parseCalendarDate(item.service_period_end)}
                                onChange={(date) => handleLineItemChange(index, 'service_period_end', date ? formatCalendarDate(date) : null)}
                                slotProps={{
                                  textField: {
                                    size: 'small',
                                    sx: { width: 160 },
                                    placeholder: 'End',
                                  },
                                  field: { clearable: true },
                                }}
                              />
                            </Box>
                          </TableCell>
                        </TableRow>
                      </React.Fragment>
                    ))}
                  </TableBody>
                </Table>
              </TableContainer>
            </Paper>

            {/* Totals */}
            <Paper sx={{ p: 3, mb: 3 }}>
              <Typography variant="h6" gutterBottom>
                Invoice Totals
              </Typography>
              <Grid container spacing={3}>
                <Grid item xs={12} md={6}>
                  <TextField
                    fullWidth
                    label="Discount Amount"
                    type="number"
                    value={discountAmount}
                    onChange={(e) => setDiscountAmount(parseFloat(e.target.value) || 0)}
                    inputProps={{ min: 0, step: 0.01 }}
                    InputProps={{
                      startAdornment: <InputAdornment position="start">{getCurrencySymbol(currency)}</InputAdornment>,
                    }}
                  />
                </Grid>
                <Grid item xs={12} md={6}>
                  <Box sx={{ mt: 1 }}>
                    <Box sx={{ display: 'flex', justifyContent: 'space-between', mb: 1 }}>
                      <Typography variant="body2">Subtotal:</Typography>
                      <Typography variant="body2">{formatCurrency(totals.subtotal, currency)}</Typography>
                    </Box>
                    <Box sx={{ display: 'flex', justifyContent: 'space-between', mb: 1 }}>
                      <Typography variant="body2">{getTaxLabel()}</Typography>
                      <Typography variant="body2">{formatCurrency(totals.taxAmount, currency)}</Typography>
                    </Box>
                    <Box sx={{ display: 'flex', justifyContent: 'space-between', mb: 1 }}>
                      <Typography variant="body2">Discount:</Typography>
                      <Typography variant="body2" color="error">
                        -{formatCurrency(discountAmount, currency)}
                      </Typography>
                    </Box>
                    <Divider sx={{ my: 1 }} />
                    <Box sx={{ display: 'flex', justifyContent: 'space-between' }}>
                      <Typography variant="h6">Total:</Typography>
                      <Typography variant="h6" color="primary">
                        {formatCurrency(totals.total, currency)}
                      </Typography>
                    </Box>
                  </Box>
                </Grid>
              </Grid>
            </Paper>

            {/* Payment Terms Text + Notes */}
            <Paper sx={{ p: 3 }}>
              <Typography variant="h6" gutterBottom>
                Payment Terms & Notes
              </Typography>
              <Grid container spacing={3}>
                <Grid item xs={12}>
                  <TextField
                    fullWidth
                    label="Payment Terms (shown on PDF)"
                    value={paymentTermsText}
                    onChange={(e) => {
                      paymentTextEdited.current = true;
                      setPaymentTermsText(e.target.value);
                    }}
                    multiline
                    rows={3}
                    placeholder={issuerPaymentTerms(effectiveIssuer) || 'Select an issuing entity or enter agreed payment wording.'}
                    helperText="Optional override. Blank uses the selected issuer's bank transfer instructions; changing company or issuer preserves your custom wording."
                  />
                  {paymentTermsText && DOCUMENT_BILLING_ENTITIES.some(entity => entity !== effectiveIssuer && issuerPaymentTerms(entity) === paymentTermsText) && (
                    <Alert severity="warning" sx={{ mt: 1 }}>
                      This wording matches another issuer's default bank instructions. Review it or use the selected issuer's default below.
                    </Alert>
                  )}
                  <Button
                    size="small"
                    disabled={!paymentTermsText}
                    onClick={() => {
                      paymentTextEdited.current = true;
                      setPaymentTermsText('');
                    }}
                  >Use selected issuer's default wording</Button>
                </Grid>
                <Grid item xs={12}>
                  <TextField
                    fullWidth
                    label="Internal notes (not printed)"
                    value={notes}
                    onChange={(e) => setNotes(e.target.value)}
                    multiline
                    rows={3}
                    placeholder="Additional notes..."
                  />
                </Grid>
                {/* Cancelled and refunded invoices are not sent; a sent one can be resent (its status stays). */}
                {(mode === 'create' || SENDABLE_STATUSES.includes(invoice?.status || '')) && (
                  <Grid item xs={12}>
                    <FormControlLabel
                      control={
                        <Switch
                          checked={sendEmail && !isTemporaryInvoiceNumber(invoiceNumber)}
                          disabled={isTemporaryInvoiceNumber(invoiceNumber)}
                          onChange={(e) => setSendEmail(e.target.checked)}
                        />
                      }
                      label={mode === 'edit' && invoice?.status !== 'Draft'
                        ? 'Resend invoice by email after saving'
                        : 'Send invoice via email after saving'}
                    />
                    {isTemporaryInvoiceNumber(invoiceNumber) && (
                      <Typography variant="body2" color="text.secondary">
                        To send it, first enter the number the invoice has in QuickBooks.
                      </Typography>
                    )}
                    {sendAgain.notice}
                    {sendEmail && !isTemporaryInvoiceNumber(invoiceNumber) && <MailSender sx={{ mt: 1 }} />}
                  </Grid>
                )}
              </Grid>
            </Paper>
          </Box>
        </LocalizationProvider>}
      </DialogContent>

      <DialogActions sx={{ p: 3, pt: 0 }}>
        <Button onClick={guard.requestClose} disabled={loading}>
          Cancel
        </Button>
        <Button
          onClick={handleSubmit}
          variant="contained"
          disabled={loading || waitingToFillIn || sendAgain.blocked}
          startIcon={loading ? <Calculate /> : <Save />}
        >
          {loading ? 'Saving...' : mode === 'create' ? 'Create Invoice' : 'Update Invoice'}
        </Button>
      </DialogActions>
      {sendFallback && (
        <RecipientFallback
          open
          message={sendFallback.message}
          documentType="invoice"
          documentId={sendFallback.invoice.id}
          documentNumber={sendFallback.invoice.invoice_number}
          companyId={sendFallback.invoice.company}
          companyName={sendFallback.invoice.company_name}
          onClose={() => { setSendFallback(null); onClose(); }}
          onSendEmail={(data) => ApiService.sendInvoiceEmail(sendFallback.invoice.id, data)}
          onSent={(result, warn) => { if (warn) onLateProblem?.(result); setSendFallback(null); onClose(); }}
        />
      )}
    </Dialog>
    {guard.question}
    </>
  );
};

export default InvoiceForm;
