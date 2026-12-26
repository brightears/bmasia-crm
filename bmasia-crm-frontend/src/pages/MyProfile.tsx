import React, { useCallback, useEffect, useState } from 'react';
import { Alert, Box, Button, Chip, IconButton, InputAdornment, Link, Skeleton, Snackbar, TextField, TextFieldProps, Typography } from '@mui/material';
import { Visibility, VisibilityOff } from '@mui/icons-material';
import { ConfirmDialog, DetailField, PageHeader, SectionCard } from '../components/ui';
import { formatDate, formatDateTime } from '../theme';
import { User, UserRole, USER_ROLE_LABELS } from '../types';
import ApiService from '../services/api';
import { apiErrorMessage, logApiError } from '../utils/logApiError';
import { useAuth } from '../contexts/AuthContext';
import { isOwner } from '../utils/access';

const PasswordField: React.FC<Omit<TextFieldProps, 'type'>> = (props) => {
  const [shown, setShown] = useState(false);
  return (
    <TextField
      fullWidth
      {...props}
      type={shown ? 'text' : 'password'}
      InputProps={{
        endAdornment: (
          <InputAdornment position="end">
            <IconButton edge="end" aria-label={shown ? 'Hide password' : 'Show password'} onClick={() => setShown(!shown)}>
              {shown ? <VisibilityOff /> : <Visibility />}
            </IconButton>
          </InputAdornment>
        ),
      }}
    />
  );
};

const twoColumns = { display: 'grid', gridTemplateColumns: { xs: '1fr', sm: '1fr 1fr' }, gap: 2 };
const FIELDS = [['first_name', 'First Name'], ['last_name', 'Last Name'], ['email', 'Email'], ['phone', 'Phone'], ['department', 'Department']] as const;
type ProfileData = Record<typeof FIELDS[number][0], string>;
const profileOf = (user: User): ProfileData => ({
  first_name: user.first_name || '', last_name: user.last_name || '', email: user.email || '', phone: user.phone || '', department: user.department || '',
});
const NO_PASSWORDS = { old: '', next: '', again: '' };

const MyProfile: React.FC = () => {
  const { user: account } = useAuth();
  const [user, setUser] = useState<User | null>(null);
  const [loadError, setLoadError] = useState('');
  const [message, setMessage] = useState('');
  const [busy, setBusy] = useState<'' | 'profile' | 'password' | 'mail' | 'test'>('');

  const [profile, setProfile] = useState<ProfileData | null>(null);
  const [profileError, setProfileError] = useState('');
  const [passwords, setPasswords] = useState(NO_PASSWORDS);
  const [passwordError, setPasswordError] = useState('');
  const [mail, setMail] = useState({ smtp_email: '', smtp_password: '' });
  const [mailResult, setMailResult] = useState<{ severity: 'success' | 'error'; text: string } | null>(null);
  const [clearing, setClearing] = useState(false);

  const load = useCallback(async () => {
    try {
      const me = await ApiService.getMyProfile();
      setUser(me);
      setProfile(profileOf(me));
      setMail({ smtp_email: me.smtp_email || '', smtp_password: '' });
      setLoadError('');
    } catch (err) {
      logApiError('Load profile error:', err);
      setLoadError('Your profile could not be loaded.');
    }
  }, []);
  useEffect(() => { load(); }, [load]);

  /** Only the mailbox part is read again: names typed but not yet saved stay. */
  const reloadMailbox = async () => setUser(await ApiService.getMyProfile());

  const saveProfile = async () => {
    if (!profile) return;
    setBusy('profile');
    setProfileError('');
    try {
      const saved = await ApiService.updateMyProfile(profile);
      setUser(saved);
      setProfile(profileOf(saved));
      setMessage('Profile saved');
    } catch (err) {
      logApiError('Save profile error:', err);
      setProfileError(apiErrorMessage(err, 'Your profile could not be saved.'));
    } finally {
      setBusy('');
    }
  };

  const changePassword = async () => {
    const problem = !passwords.old ? 'Enter your current password.'
      : passwords.next.length < 8 ? 'The new password needs at least 8 characters.'
        : passwords.next !== passwords.again ? 'The two new passwords are not the same.'
          : passwords.next === passwords.old ? 'The new password is the same as the current one.' : '';
    setPasswordError(problem);
    if (problem) return;
    setBusy('password');
    try {
      await ApiService.changePassword({ old_password: passwords.old, new_password: passwords.next });
      setPasswords(NO_PASSWORDS);
      setMessage('Password changed');
    } catch (err) {
      logApiError('Change password error:', err);
      setPasswordError(apiErrorMessage(err, 'The password could not be changed.'));
    } finally {
      setBusy('');
    }
  };

  const saveMailbox = async () => {
    setBusy('mail');
    setMailResult(null);
    try {
      await ApiService.updateSmtpSettings(mail);
      setMail({ ...mail, smtp_password: '' });
      setMessage('Mailbox saved');
      await reloadMailbox();
    } catch (err) {
      logApiError('Save mailbox error:', err);
      setMailResult({ severity: 'error', text: apiErrorMessage(err, 'The mailbox could not be saved.') });
    } finally {
      setBusy('');
    }
  };

  const testMailbox = async () => {
    setBusy('test');
    setMailResult(null);
    try {
      const result = await ApiService.testSmtpConnection();
      setMailResult(result.success
        ? { severity: 'success', text: result.message || 'The connection works.' }
        : { severity: 'error', text: result.error || result.message || 'The connection failed.' });
    } catch (err) {
      logApiError('Test mailbox error:', err);
      setMailResult({ severity: 'error', text: apiErrorMessage(err, 'The connection could not be tested.') });
    } finally {
      setBusy('');
    }
  };

  // An owner sends nothing from the CRM, so this page leaves the mailbox out for that role.
  const hasMailbox = !isOwner(account);
  const header = <PageHeader title="My profile" subtitle={hasMailbox ? 'Your details, password and the mailbox your emails go out from.' : 'Your details and password.'} />;
  if (loadError) return <Box>{header}<Alert severity="error" action={<Button color="inherit" size="small" onClick={load}>Try again</Button>}>{loadError}</Alert></Box>;
  if (!user || !profile) return <Box>{header}<Skeleton variant="rounded" height={320} /></Box>;

  return (
    <Box>
      {header}
      <Box sx={{ display: 'grid', gap: 3, maxWidth: 860 }}>
        <SectionCard title="Your details">
          <Box sx={twoColumns}>
            {FIELDS.map(([field, label]) => (
              <TextField key={field} fullWidth label={label} type={field === 'email' ? 'email' : 'text'} value={profile[field]} onChange={(e) => setProfile({ ...profile, [field]: e.target.value })} />
            ))}
          </Box>
          <Box sx={{ display: 'grid', gridTemplateColumns: { xs: '1fr 1fr', sm: 'repeat(4, 1fr)' }, gap: 2, mt: 3 }}>
            <DetailField label="Username">{user.username}</DetailField>
            <DetailField label="Role">{USER_ROLE_LABELS[user.role as UserRole] || user.role}</DetailField>
            <DetailField label="Member since">{formatDate(user.date_joined)}</DetailField>
            <DetailField label="Last sign-in">{user.last_login && formatDateTime(user.last_login)}</DetailField>
          </Box>
          {profileError && <Alert severity="error" sx={{ mt: 2 }}>{profileError}</Alert>}
          <Box sx={{ mt: 3, display: 'flex', justifyContent: 'flex-end' }}>
            <Button variant="contained" onClick={saveProfile} disabled={busy === 'profile'}>{busy === 'profile' ? 'Saving…' : 'Save Profile'}</Button>
          </Box>
        </SectionCard>

        <SectionCard title="Password">
          <Box component="form" onSubmit={(e: React.FormEvent) => { e.preventDefault(); changePassword(); }}>
            <Box sx={twoColumns}>
              <PasswordField label="Current Password" autoComplete="current-password" value={passwords.old} onChange={(e) => setPasswords({ ...passwords, old: e.target.value })} />
              <Box sx={{ display: { xs: 'none', sm: 'block' } }} />
              <PasswordField label="New Password" autoComplete="new-password" helperText="At least 8 characters" value={passwords.next} onChange={(e) => setPasswords({ ...passwords, next: e.target.value })} />
              <PasswordField label="Confirm New Password" autoComplete="new-password" value={passwords.again} onChange={(e) => setPasswords({ ...passwords, again: e.target.value })} />
            </Box>
            {passwordError && <Alert severity="error" sx={{ mt: 2 }}>{passwordError}</Alert>}
            <Box sx={{ mt: 3, display: 'flex', justifyContent: 'flex-end' }}>
              <Button type="submit" variant="outlined" disabled={busy === 'password'}>{busy === 'password' ? 'Changing…' : 'Change Password'}</Button>
            </Box>
          </Box>
        </SectionCard>

        {hasMailbox && <SectionCard
          title="Your mailbox"
          subtitle="With this set, emails from the CRM go out from your own address and replies come to you."
          action={<Chip size="small" label={user.smtp_configured ? 'Connected' : 'Not connected'} color={user.smtp_configured ? 'success' : 'default'} />}
        >
          <Box sx={twoColumns}>
            <TextField fullWidth label="Email Address" type="email" value={mail.smtp_email} onChange={(e) => setMail({ ...mail, smtp_email: e.target.value })} />
            <PasswordField label="Gmail App Password" autoComplete="off" helperText="16 characters, no spaces" value={mail.smtp_password} onChange={(e) => setMail({ ...mail, smtp_password: e.target.value })} />
          </Box>
          <Typography variant="body2" color="text.secondary" sx={{ mt: 1.5 }}>
            Use an app password, not your normal Gmail password.{' '}
            <Link href="https://support.google.com/accounts/answer/185833" target="_blank" rel="noopener noreferrer" color="inherit">How to make one</Link>
          </Typography>
          {mailResult && <Alert severity={mailResult.severity} sx={{ mt: 2 }}>{mailResult.text}</Alert>}
          <Box sx={{ mt: 3, display: 'flex', justifyContent: 'flex-end', flexWrap: 'wrap', gap: 1 }}>
            {user.smtp_configured && (
              <>
                <Button color="error" onClick={() => setClearing(true)}>Disconnect</Button>
                <Button variant="outlined" onClick={testMailbox} disabled={busy === 'test'}>{busy === 'test' ? 'Testing…' : 'Test Connection'}</Button>
              </>
            )}
            <Button variant="outlined" onClick={saveMailbox} disabled={busy === 'mail' || !mail.smtp_email || !mail.smtp_password}>{busy === 'mail' ? 'Saving…' : 'Save Mailbox'}</Button>
          </Box>
        </SectionCard>}
      </Box>

      <ConfirmDialog
        open={clearing} title="Disconnect your mailbox?" confirmLabel="Disconnect" destructive onClose={() => setClearing(false)}
        onConfirm={async () => {
          await ApiService.clearSmtpSettings();
          setMail({ smtp_email: '', smtp_password: '' });
          setMailResult(null);
          setMessage('Mailbox disconnected');
          await reloadMailbox();
        }}
      >
        Your emails will go out from the shared address until you connect it again.
      </ConfirmDialog>
      <Snackbar open={Boolean(message)} autoHideDuration={4000} onClose={() => setMessage('')} message={message} />
    </Box>
  );
};

export default MyProfile;
