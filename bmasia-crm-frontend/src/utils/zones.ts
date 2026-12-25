import { StatusTone, statusTone } from '../theme';
import { Zone } from '../types';

export const ZONE_STATUSES: { value: Zone['status']; label: string }[] = [
  { value: 'online', label: 'Online' },
  { value: 'offline', label: 'Offline' },
  { value: 'no_device', label: 'No device' },
  { value: 'pending', label: 'Pending' },
  { value: 'expired', label: 'Expired' },
  { value: 'cancelled', label: 'Cancelled' },
];

export const zoneStatusLabel = (status: string) => ZONE_STATUSES.find((s) => s.value === status)?.label || status;

/** A cancelled zone is over, not a problem to fix, so it is grey here. */
export const zoneTone = (status: string): StatusTone => (status === 'cancelled' ? 'default' : statusTone(status));
