/**
 * Invoices are numbered in QuickBooks. The number the form fills in is the CRM's own, so that a draft can be
 * saved; the server refuses to email an invoice that still has it (number_refusal in
 * crm_app/services/invoice_status.py, same pattern).
 */
const TEMPORARY = /^(DRAFT\b.*|INV-(TH|HK)-\d{4}-\d+|INV-\d{8}-\d+)$/i;

export const isTemporaryInvoiceNumber = (number?: string | null): boolean => {
  const text = (number || '').trim();
  return !text || TEMPORARY.test(text);
};
