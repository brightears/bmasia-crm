import { StatusTone } from '../theme';

/** The server's automation types. Only the first is started by hand; the others start by themselves. */
const TYPE_LABELS: Record<string, string> = {
  manual: 'Started by hand',
  auto_renewal: 'Contract renewal',
  auto_payment: 'Payment reminders',
  auto_quarterly: 'Quarterly check-in',
  auto_seasonal_christmas: 'Christmas',
  auto_seasonal_valentines: "Valentine's Day",
  auto_seasonal_songkran: 'Songkran',
  auto_seasonal_singapore_nd: 'Singapore National Day',
  auto_seasonal_cny: 'Chinese New Year',
  auto_seasonal_loy_krathong: 'Loy Krathong',
  auto_seasonal_ramadan: 'Ramadan',
  auto_seasonal_diwali: 'Diwali',
  auto_seasonal_mid_autumn: 'Mid-Autumn Festival',
  auto_seasonal_eid_fitr: 'Eid al-Fitr',
};

export const isAutomatic = (type?: string): boolean => Boolean(type?.startsWith('auto_'));

export const automationTypeLabel = (type?: string): string => {
  const label = TYPE_LABELS[type || 'manual'] || (type || '').replace(/^auto_(seasonal_)?/, '').replace(/_/g, ' ');
  return isAutomatic(type) ? `Automatic: ${label}` : label;
};

export const AUTOMATION_STATUSES = [
  { value: 'active', label: 'Active' },
  { value: 'paused', label: 'Paused' },
  { value: 'archived', label: 'Archived' },
] as const;

export const ENROLLMENT_STATUSES = [
  { value: 'active', label: 'Active' },
  { value: 'paused', label: 'Paused' },
  { value: 'completed', label: 'Completed' },
  { value: 'unsubscribed', label: 'Unsubscribed' },
] as const;

const TONES: Record<string, StatusTone> = {
  active: 'success', completed: 'success', sent: 'success', paused: 'warning', pending: 'info', scheduled: 'info', failed: 'error',
};
/** For automations, their contacts and their emails. */
export const automationTone = (status: string): StatusTone => TONES[status] || 'default';
