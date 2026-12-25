import { statusTone, StatusTone } from '../theme';
import { Contact } from '../types';

/** The types the server accepts for a campaign somebody writes by hand. */
export const CAMPAIGN_TYPES = [
  { value: 'newsletter', label: 'Newsletter' },
  { value: 'promotion', label: 'Promotion' },
  { value: 'seasonal', label: 'Seasonal' },
  { value: 'quarterly', label: 'Quarterly check-in' },
  { value: 'onboarding', label: 'Onboarding' },
  { value: 'engagement', label: 'Engagement' },
  { value: 'custom', label: 'Other' },
] as const;

/** All types a list may contain: the automations make the last two. */
export const ALL_CAMPAIGN_TYPES = [
  ...CAMPAIGN_TYPES,
  { value: 'renewal_sequence', label: 'Renewal reminders' },
  { value: 'payment_sequence', label: 'Payment reminders' },
] as const;

export const CAMPAIGN_STATUSES = [
  { value: 'draft', label: 'Draft' },
  { value: 'scheduled', label: 'Scheduled' },
  { value: 'sending', label: 'Sending' },
  { value: 'sent', label: 'Sent' },
  { value: 'paused', label: 'Paused' },
  { value: 'cancelled', label: 'Cancelled' },
] as const;

/** Why this contact must not get a campaign of this type; '' when they may. */
export const whyNotEmailed = (contact: Contact, campaignType: string): string => {
  if (!contact.email) return 'No email address';
  if (campaignType === 'seasonal' && contact.receives_seasonal_emails === false) return 'Does not want seasonal emails';
  if (campaignType === 'quarterly' && contact.receives_quarterly_emails === false) return 'Does not want quarterly emails';
  return '';
};

/** A sent campaign is finished (green), unlike a sent quote, which waits for an answer. */
export const campaignTone = (status: string): StatusTone =>
  (status === 'sent' ? 'success' : status === 'scheduled' ? 'info' : statusTone(status));
