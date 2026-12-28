import { StatusTone, statusTone } from '../theme';
import ApiService from '../services/api';
import { formatDateTime } from '../theme';
import { Ticket, TicketCase } from '../types';

export const TICKET_STATUSES: { value: Ticket['status']; label: string }[] = [
  { value: 'new', label: 'New' },
  { value: 'assigned', label: 'Assigned' },
  { value: 'in_progress', label: 'In progress' },
  { value: 'pending', label: 'Pending' },
  { value: 'resolved', label: 'Resolved' },
  { value: 'closed', label: 'Closed' },
];

export const TICKET_PRIORITIES: { value: Ticket['priority']; label: string }[] = [
  { value: 'urgent', label: 'Urgent' },
  { value: 'high', label: 'High' },
  { value: 'medium', label: 'Medium' },
  { value: 'low', label: 'Low' },
];

export const TICKET_CATEGORIES: { value: Ticket['category']; label: string; description: string }[] = [
  { value: 'technical', label: 'Technical support', description: 'Hardware, software, technical issues' },
  { value: 'billing', label: 'Billing', description: 'Invoices, payments, pricing' },
  { value: 'zone_config', label: 'Zone setup', description: 'Music zones, playlists, settings' },
  { value: 'account', label: 'Account', description: 'Account changes, upgrades, renewals' },
  { value: 'feature_request', label: 'Feature request', description: 'New features, improvements' },
  { value: 'general', label: 'General question', description: 'Questions, information requests' },
];

export const labelOf = (options: { value: string; label: string }[], value: string) =>
  options.find((option) => option.value === value)?.label || value;

/** A new ticket is one nobody has started on, so it gets the attention colour. */
export const ticketTone = (status: string): StatusTone => (status === 'new' ? 'warning' : statusTone(status));

/** Whether the person behind a case knows about it, in one line. Empty when nobody has to be told. */
export const toldText = (item: TicketCase): string => {
  const { state, at, reminded_at } = item.told;
  const reminded = reminded_at ? ` Reminded ${formatDateTime(reminded_at)}.` : '';
  switch (state) {
    case 'told': return `${item.person_name} was told by email ${formatDateTime(at)}.${reminded}`;
    case 'waiting': return `${item.person_name} has not been told yet. The email is waiting to go out.`;
    case 'off': return `${item.person_name} has not been told. Emails about cases are switched off.`;
    case 'no_link': return `${item.person_name} cannot be told: the address of the CRM website is not set on the server.`;
    case 'no_address': return `${item.person_name} cannot be told: there is no office email address on the account.`;
    case 'failed': return `The email to ${item.person_name} could not be sent.`;
    case 'unconfirmed': return `It is not certain that the email reached ${item.person_name}.`;
    default: return reminded.trim();
  }
};

/** The same for a table row. */
export const toldShort = (item: TicketCase): string => {
  if (item.told.state === 'told') return 'Told by email';
  if (item.told.state === 'not_needed') return item.told.reminded_at ? 'Reminded by email' : '';
  return item.told.state === 'waiting' || item.told.state === 'off' ? 'Not told yet' : 'Could not be told';
};

/**
 * Gives the ticket to someone, or to nobody. The server's assign action also sets the status to
 * Assigned, which would take a ticket that is in progress, pending or resolved a step back.
 */
export const assignTicket = (ticket: Pick<Ticket, 'id' | 'status'>, userId: string | null) =>
  ticket.status === 'new' || ticket.status === 'assigned'
    ? ApiService.assignTicket(ticket.id, userId)
    : ApiService.updateTicket(ticket.id, { assigned_to: userId });
