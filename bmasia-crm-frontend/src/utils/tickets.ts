import { StatusTone, statusTone } from '../theme';
import ApiService from '../services/api';
import { Ticket } from '../types';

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

/**
 * Gives the ticket to someone, or to nobody. The server's assign action also sets the status to
 * Assigned, which would take a ticket that is in progress, pending or resolved a step back.
 */
export const assignTicket = (ticket: Pick<Ticket, 'id' | 'status'>, userId: string | null) =>
  ticket.status === 'new' || ticket.status === 'assigned'
    ? ApiService.assignTicket(ticket.id, userId)
    : ApiService.updateTicket(ticket.id, { assigned_to: userId });
