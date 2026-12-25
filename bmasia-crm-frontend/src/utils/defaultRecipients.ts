import { Contact } from '../types';
import { canBeEmailed } from './documentEmail';

export type DocumentKind = 'quote' | 'contract' | 'invoice' | 'receipt';

/** The contact setting that belongs to each kind of document (a receipt follows the invoice setting). */
export const EMAIL_SETTING = {
  quote: { key: 'receives_quote_emails', offLabel: 'Quote emails off' },
  contract: { key: 'receives_contract_emails', offLabel: 'Contract emails off' },
  invoice: { key: 'receives_invoice_emails', offLabel: 'Invoice emails off' },
  receipt: { key: 'receives_invoice_emails', offLabel: 'Invoice emails off' },
} as const;

const isBilling = (contact: Contact): boolean => contact.contact_type === 'Billing'
  || (Array.isArray(contact.notification_types) && contact.notification_types.includes('invoice'));

/**
 * Who gets a document when nobody chose: the rule of crm_app/services/recipients.py, on the same test cases.
 * Pass all contacts of the company. A billing contact whose setting is off, or without an address, still
 * means that the invoice goes to nobody else.
 */
export const defaultRecipients = (contacts: Contact[], kind: DocumentKind): string[] => {
  const willing = contacts.filter((contact) => canBeEmailed(contact) && contact[EMAIL_SETTING[kind].key] === true);
  const hasBilling = kind === 'invoice' && contacts.some((contact) => contact.is_active !== false && isBilling(contact));
  return (hasBilling ? willing.filter(isBilling) : willing).map((contact) => contact.email);
};
