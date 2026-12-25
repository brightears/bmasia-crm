import { TemplateVariable } from '../types';

/** The types the server knows. Each can have one template. */
export const TEMPLATE_TYPES = [
  { value: 'welcome', label: 'Welcome email' },
  { value: 'contract_signed', label: 'Contract signed' },
  { value: 'renewal_30_days', label: 'Renewal reminder, 30 days' },
  { value: 'renewal_14_days', label: 'Renewal reminder, 14 days' },
  { value: 'renewal_7_days', label: 'Renewal reminder, 7 days' },
  { value: 'renewal_urgent', label: 'Renewal, urgent' },
  { value: 'invoice_new', label: 'New invoice' },
  { value: 'payment_reminder_7_days', label: 'Payment reminder, 7 days' },
  { value: 'payment_reminder_14_days', label: 'Payment reminder, 14 days' },
  { value: 'payment_overdue', label: 'Payment overdue' },
  { value: 'quarterly_checkin', label: 'Quarterly check-in' },
  { value: 'seasonal_christmas', label: 'Christmas' },
  { value: 'seasonal_newyear', label: 'Chinese New Year' },
  { value: 'seasonal_valentines', label: "Valentine's Day" },
  { value: 'seasonal_songkran', label: 'Songkran' },
  { value: 'seasonal_loy_krathong', label: 'Loy Krathong' },
  { value: 'seasonal_ramadan', label: 'Ramadan' },
  { value: 'seasonal_singapore_national_day', label: 'Singapore National Day' },
  { value: 'seasonal_diwali', label: 'Diwali' },
  { value: 'seasonal_mid_autumn', label: 'Mid-Autumn Festival' },
  { value: 'seasonal_eid_fitr', label: 'Eid al-Fitr' },
  { value: 'zone_offline_alert', label: 'Zone offline, first alert' },
  { value: 'zone_offline_48h', label: 'Zone offline, 48 hours' },
  { value: 'zone_offline_7d', label: 'Zone offline, 7 days' },
] as const;

export const templateTypeLabel = (type: string, fallback?: string): string => TEMPLATE_TYPES.find((t) => t.value === type)?.label || fallback || type;

export const TEMPLATE_LANGUAGES = [{ value: 'en', label: 'English' }, { value: 'th', label: 'Thai' }] as const;

/** Shown until the server's own list for the type arrives. */
export const COMMON_VARIABLES: TemplateVariable[] = [
  { name: 'company_name', description: 'Company name' },
  { name: 'contact_name', description: 'Contact person name' },
  { name: 'current_year', description: 'Current year' },
  { name: 'unsubscribe_url', description: 'Unsubscribe link' },
];

/** Templates with their own layout. The text editor keeps only simple formatting, so it would throw the layout away. */
export const hasOwnLayout = (html: string): boolean =>
  /<(html|head|body|style|div|table|center|section|header|footer|hr|button)\b/i.test(html) || /<(p|h[1-6]|ul|ol|li|a|img)\b[^>]*\sstyle=/i.test(html);
