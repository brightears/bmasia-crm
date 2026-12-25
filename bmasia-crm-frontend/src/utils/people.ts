import { User } from '../types';

/** A colleague's name for pick lists; the username when no name is stored. */
export const personName = (user: Pick<User, 'username'> & Partial<Pick<User, 'full_name' | 'first_name' | 'last_name'>>) =>
  (user.full_name || `${user.first_name || ''} ${user.last_name || ''}`).trim() || user.username;

/** The people for a pick list, with the stored person added when the list does not have them (for example a deactivated user). */
export const peopleOptions = (users: User[], storedId?: string | null, storedName?: string | null) => {
  const options = users.map((user) => ({ value: user.id, label: personName(user) }));
  return storedId && !options.some((option) => option.value === storedId)
    ? [{ value: storedId, label: storedName || 'Current person' }, ...options]
    : options;
};
