import { formatMoney } from '../theme/format';
export const ENTITY_CURRENCY: Record<string, { currency: string; locale: string }> = {
  'BMAsia Limited': { currency: 'USD', locale: 'en-US' },
  'BMAsia (Thailand) Co., Ltd.': { currency: 'THB', locale: 'th-TH' },
};

export type EntityFilter = 'BMAsia Limited' | 'BMAsia (Thailand) Co., Ltd.';

export type ServiceFilter = 'all' | 'soundtrack' | 'beatbreeze' | 'undecided' | 'not_set';

export const ENTITY_OPTIONS: { value: EntityFilter; label: string }[] = [
  { value: 'BMAsia Limited', label: 'BMAsia Ltd (USD)' },
  { value: 'BMAsia (Thailand) Co., Ltd.', label: 'BMAsia Thai (THB)' },
];

export const SERVICE_OPTIONS: { value: ServiceFilter; label: string }[] = [
  { value: 'all', label: 'All Services' },
  { value: 'soundtrack', label: 'Soundtrack' },
  { value: 'beatbreeze', label: 'Beat Breeze' },
  { value: 'undecided', label: 'Undecided' },
  { value: 'not_set', label: 'Not set' },
];

export const DEFAULT_ENTITY: EntityFilter = 'BMAsia Limited';

/** The currency a billing entity invoices in (THB for the Thai company, otherwise USD). */
export function currencyForEntity(entity?: string | null): string {
  return (entity && ENTITY_CURRENCY[entity]?.currency) || 'USD';
}

/** An amount in the billing entity's currency, written the CRM's way: "THB 108,000". */
export function formatCurrency(value: number, entity?: string): string {
  const n = Number(value ?? 0);
  // Something that is not a number shows as a dash, never as a false 0.
  return formatMoney(Number.isNaN(n) ? null : Math.round(n), currencyForEntity(entity));
}

export function getServiceLabel(serviceType?: string | null): string {
  if (serviceType === 'soundtrack') return 'Soundtrack';
  if (serviceType === 'beatbreeze') return 'Beat Breeze';
  if (serviceType === 'undecided') return 'Undecided';
  return 'Not set';
}

type Option = { value: string; label: string };

/** What the deal is. Renewals and prospecting leads are kept out of the new-business figures. */
export const DEAL_KIND_OPTIONS: Option[] = [
  { value: 'new', label: 'New sale' },
  { value: 'expansion', label: 'More zones or locations' },
  { value: 'renewal', label: 'Renewal' },
  { value: 'prospecting', label: 'Prospecting lead' },
];

export const MARKET_OPTIONS: Option[] = [
  { value: 'thailand', label: 'Thailand' },
  { value: 'international', label: 'International' },
];

export const LOST_REASON_OPTIONS: Option[] = [
  { value: 'no_reply', label: 'No reply' },
  { value: 'competitor', label: 'Chose another supplier' },
  { value: 'price', label: 'Price' },
  { value: 'project_stopped', label: 'Project stopped or postponed' },
  { value: 'requirement', label: 'We could not meet a requirement' },
  { value: 'declined', label: 'Customer said no' },
  { value: 'duplicate', label: 'Duplicate of another deal' },
  { value: 'other', label: 'Other' },
];

export const CURRENCY_OPTIONS = ['THB', 'USD', 'SGD'];

/** The label of a stored choice; blank or unknown reads "Not set". */
export const optionLabel = (options: Option[], value?: string | null): string =>
  options.find((o) => o.value === value)?.label ?? 'Not set';

/** An opportunity's amount in its own currency ("THB 108,000"), or a dash when no amount is recorded. */
export function dealMoney(amount: number | string | null | undefined, deal: { effective_currency?: string; company_billing_entity?: string }): string {
  const n = Number(amount || 0);
  return formatMoney(n ? Math.round(n) : null, deal.effective_currency || currencyForEntity(deal.company_billing_entity));
}
