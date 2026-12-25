import React, { useCallback, useEffect, useState } from 'react';
import {
  Alert, Box, Button, Chip, Dialog, DialogActions, DialogContent, DialogTitle, IconButton, Menu, MenuItem, Skeleton, Snackbar, Table, TableBody,
  TableCell, TableContainer, TableHead, TablePagination, TableRow, TextField, Typography,
} from '@mui/material';
import { MoreVert, PeopleOutlined } from '@mui/icons-material';
import { useNavigate, useParams } from 'react-router-dom';
import { EmailCampaignDetail } from '../types';
import ApiService from '../services/api';
import { NoAnswerError } from '../utils/documentEmail';
import { ConfirmDialog, DetailField, EmptyState, PageHeader, SectionCard } from '../components/ui';
import { ROWS_PER_PAGE_OPTIONS } from '../hooks/useListState';
import { formatDateTime, statusTone } from '../theme';
import { campaignTone } from '../utils/campaigns';
import { apiErrorMessage, logApiError } from '../utils/logApiError';

const hideBelowMd = { display: { xs: 'none', md: 'table-cell' } };
const people = (count: number) => `${count} ${count === 1 ? 'contact' : 'contacts'}`;

/** A date for <input type="datetime-local">, in the user's own time zone. */
const forInput = (value: string | null) => {
  if (!value) return '';
  const date = new Date(value);
  return new Date(date.getTime() - date.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
};

type Asking = '' | 'edit' | 'schedule' | 'test' | 'send' | 'resume' | 'cancel';

const CampaignDetail: React.FC = () => {
  const { id = '' } = useParams<{ id: string }>();
  const navigate = useNavigate();
  const [campaign, setCampaign] = useState<EmailCampaignDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');
  /** About one document or email; it stays until it is dismissed, also when the list is loaded again. */
  const [warning, setWarning] = useState('');
  const [asking, setAsking] = useState<Asking>('');
  const [menuAnchor, setMenuAnchor] = useState<HTMLElement | null>(null);
  const [page, setPage] = useState(0);
  const [size, setSize] = useState(25);
  const [text, setText] = useState({ name: '', subject: '', body: '' });
  const [testEmails, setTestEmails] = useState('');
  const [sendDate, setSendDate] = useState('');
  const [formError, setFormError] = useState('');
  const [working, setWorking] = useState(false);

  const load = useCallback(async () => {
    try {
      setCampaign(await ApiService.getCampaign(id));
      setError('');
    } catch (err: any) {
      logApiError('Campaign detail error:', err);
      setError(err.response?.status === 404 ? 'This campaign does not exist, or it was deleted.' : 'The campaign could not be loaded.');
    } finally {
      setLoading(false);
    }
  }, [id]);
  useEffect(() => { load(); }, [load]);

  const crumbs = [{ label: 'Campaigns', to: '/campaigns' }];
  if (loading) return <Box><PageHeader title="Campaign" breadcrumbs={crumbs} /><Skeleton variant="rounded" height={320} /></Box>;
  if (!campaign) return <Box><PageHeader title="Campaign" breadcrumbs={crumbs} /><Alert severity="error" action={<Button color="inherit" size="small" onClick={load}>Try again</Button>}>{error}</Alert></Box>;

  const { status, recipients } = campaign;
  const body = campaign.target_audience?.custom_body || '';
  const ask = (what: Asking) => {
    setMenuAnchor(null);
    setFormError('');
    setText({ name: campaign.name, subject: campaign.subject, body });
    setSendDate(forInput(campaign.scheduled_send_date));
    setAsking(what);
  };

  /** Runs what a form dialog asks for; the dialog stays open with the reason when it is refused. */
  const submit = async (action: () => Promise<unknown>, done: string) => {
    setWorking(true);
    setFormError('');
    try {
      await action();
      setAsking('');
      setMessage(done);
      await load();
    } catch (err) {
      logApiError('Campaign action failed:', err);
      setFormError(apiErrorMessage(err, 'That did not work. Please try again.'));
    } finally {
      setWorking(false);
    }
  };

  const saveText = () => submit(() => ApiService.updateCampaign(id, {
    name: text.name.trim(), subject: text.subject.trim(), target_audience: { ...(campaign.target_audience || {}), custom_body: text.body },
  }), 'Campaign saved');
  const schedule = () => {
    const date = new Date(sendDate);
    if (Number.isNaN(date.getTime()) || date <= new Date()) {
      setFormError('Choose a date and time in the future.');
      return;
    }
    submit(() => ApiService.scheduleCampaign(id, date.toISOString()), 'Campaign scheduled');
  };
  const sendTest = () => submit(() => ApiService.testCampaign(id, testEmails.split(/[,;\s]+/).filter(Boolean)), 'Test email sent');

  const pause = async () => {
    try {
      await ApiService.pauseCampaign(id);
      setMessage('Campaign paused');
      await load();
    } catch (err) {
      logApiError('Pause failed:', err);
      setError(apiErrorMessage(err, 'The campaign could not be paused.'));
    }
  };
  const duplicate = async () => {
    setMenuAnchor(null);
    try {
      const copy = await ApiService.createCampaign({
        name: `${campaign.name} (copy)`, campaign_type: campaign.campaign_type, subject: campaign.subject, target_audience: { custom_body: body },
        template: campaign.template, send_immediately: false, scheduled_send_date: null, contact_ids: recipients.map((r) => r.contact),
      });
      setMessage('Copy saved as a draft');
      navigate(`/campaigns/${copy.id}`);
    } catch (err) {
      logApiError('Duplicate failed:', err);
      setError(apiErrorMessage(err, 'The copy could not be made.'));
    }
  };

  const canEdit = status === 'draft' || status === 'paused';
  const failed = recipients.filter((r) => r.status === 'failed').length;
  const numbers: [string, React.ReactNode][] = [
    ['Recipients', campaign.recipients_count],
    ['Sent', campaign.total_sent],
    ['Failed', failed],
    ['Opened', `${campaign.total_opened} (${campaign.open_rate.toFixed(0)}%)`],
    ['Clicked', `${campaign.total_clicked} (${campaign.click_rate.toFixed(0)}%)`],
    ['Bounced', campaign.total_bounced],
    ['Unsubscribed', campaign.total_unsubscribed],
  ];

  return (
    <Box>
      <PageHeader
        title={campaign.name} breadcrumbs={[...crumbs, { label: campaign.name }]}
        meta={<><Chip size="small" label={campaign.status_display} color={campaignTone(status)} /><Chip size="small" variant="outlined" label={campaign.campaign_type_display} /></>}
        actions={(
          <>
            <IconButton aria-label="More actions" onClick={(e) => setMenuAnchor(e.currentTarget)}><MoreVert /></IconButton>
            {status === 'draft' && <Button variant="outlined" onClick={() => ask('test')}>Send Test</Button>}
            {(status === 'draft' || status === 'scheduled') && <Button variant="outlined" onClick={() => ask('schedule')}>{status === 'draft' ? 'Schedule' : 'Change Date'}</Button>}
            {status === 'scheduled' && <Button variant="contained" onClick={pause}>Pause</Button>}
            {status === 'paused' && <Button variant="contained" onClick={() => ask('resume')}>Resume</Button>}
            {status === 'draft' && <Button variant="contained" onClick={() => ask('send')} disabled={recipients.length === 0}>Send Now</Button>}
          </>
        )}
      />
      <Menu anchorEl={menuAnchor} open={Boolean(menuAnchor)} onClose={() => setMenuAnchor(null)}>
        {canEdit && <MenuItem onClick={() => ask('edit')}>Edit</MenuItem>}
        <MenuItem onClick={duplicate}>Duplicate</MenuItem>
        {(canEdit || status === 'scheduled') && <MenuItem onClick={() => ask('cancel')} sx={{ color: 'error.main' }}>Cancel Campaign</MenuItem>}
      </Menu>
      {warning && <Alert severity="warning" sx={{ mb: 2, overflowWrap: 'anywhere' }} onClose={() => setWarning('')}>{warning}</Alert>}
      {error && <Alert severity="error" sx={{ mb: 2 }} onClose={() => setError('')}>{error}</Alert>}
      {status === 'sent' && failed > 0 && (
        <Alert severity="error" sx={{ mb: 2 }}>
          {failed === recipients.length ? 'This campaign reached nobody: every email failed.' : `${people(failed)} did not get this email.`} The reason is in the list below.
        </Alert>
      )}

      <Box sx={{ display: 'grid', gap: 3 }}>
        {(status === 'sent' || status === 'sending') && (
          <SectionCard title="Result">
            <Box sx={{ display: 'grid', gridTemplateColumns: { xs: 'repeat(2, 1fr)', sm: 'repeat(4, 1fr)', lg: 'repeat(7, 1fr)' }, gap: 2 }}>
              {numbers.map(([label, value]) => <DetailField key={label} label={label}>{value}</DetailField>)}
            </Box>
          </SectionCard>
        )}
        <SectionCard title="Email">
          <Box sx={{ display: 'grid', gridTemplateColumns: { xs: 'repeat(2, minmax(0, 1fr))', md: 'repeat(4, minmax(0, 1fr))' }, gap: 2, mb: 2 }}>
            <DetailField label="Subject">{campaign.subject}</DetailField>
            <DetailField label="Template">{campaign.template_name}</DetailField>
            <DetailField label="Created">{formatDateTime(campaign.created_at)}</DetailField>
            {campaign.actual_send_date
              ? <DetailField label="Sent">{formatDateTime(campaign.actual_send_date)}</DetailField>
              : <DetailField label="Send date" empty="Not planned">{campaign.scheduled_send_date && formatDateTime(campaign.scheduled_send_date)}</DetailField>}
          </Box>
          <DetailField label="Text" empty="No text of its own">{body && <Box sx={{ whiteSpace: 'pre-wrap' }}>{body}</Box>}</DetailField>
        </SectionCard>

        <SectionCard title={`Recipients (${recipients.length})`} disablePadding>
          <TableContainer sx={{ borderRadius: 0 }}>
            <Table aria-label="Recipients">
              <TableHead>
                <TableRow>
                  <TableCell>Contact</TableCell>
                  <TableCell sx={hideBelowMd}>Company</TableCell>
                  <TableCell>Status</TableCell>
                  <TableCell sx={hideBelowMd}>Sent</TableCell>
                  <TableCell sx={hideBelowMd}>Opened</TableCell>
                  <TableCell sx={hideBelowMd}>Clicked</TableCell>
                </TableRow>
              </TableHead>
              <TableBody>
                {recipients.length === 0 && <TableRow><TableCell colSpan={6}><EmptyState compact icon={<PeopleOutlined />} title="No recipients" description="Start a new campaign to choose contacts." /></TableCell></TableRow>}
                {recipients.slice(page * size, (page + 1) * size).map((r) => (
                  <TableRow key={r.id}>
                    <TableCell>
                      <Typography sx={{ fontWeight: 600, fontSize: '0.875rem' }}>{r.contact_name}</Typography>
                      <Typography variant="body2" color="text.secondary" sx={{ overflowWrap: 'anywhere' }}>{r.contact_email}</Typography>
                    </TableCell>
                    <TableCell sx={hideBelowMd}>{r.contact_company}</TableCell>
                    <TableCell>
                      <Chip size="small" label={r.status_display} color={r.status === 'pending' ? 'default' : statusTone(r.status)} />
                      {r.error_message && <Typography variant="body2" color="error" sx={{ mt: 0.5, overflowWrap: 'anywhere' }}>{r.error_message}</Typography>}
                    </TableCell>
                    <TableCell sx={hideBelowMd}>{formatDateTime(r.sent_at) || '—'}</TableCell>
                    <TableCell sx={hideBelowMd}>{formatDateTime(r.opened_at) || '—'}</TableCell>
                    <TableCell sx={hideBelowMd}>{formatDateTime(r.clicked_at) || '—'}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </TableContainer>
          <TablePagination
            component="div" rowsPerPageOptions={[...ROWS_PER_PAGE_OPTIONS]} count={recipients.length} rowsPerPage={size} page={page}
            onPageChange={(_, next) => setPage(next)} onRowsPerPageChange={(e) => { setSize(Number(e.target.value)); setPage(0); }}
          />
        </SectionCard>
      </Box>

      <Dialog open={['edit', 'schedule', 'test'].includes(asking)} onClose={(_, reason) => { if (reason !== 'backdropClick') setAsking(''); }} maxWidth="sm" fullWidth aria-labelledby="campaign-dialog">
        <DialogTitle id="campaign-dialog">{asking === 'edit' ? 'Edit campaign' : asking === 'schedule' ? 'Schedule campaign' : 'Send a test email'}</DialogTitle>
        <DialogContent>
          <Box sx={{ display: 'grid', gap: 2, mt: 1 }}>
            {asking === 'edit' && (
              <>
                <TextField fullWidth required label="Campaign Name" value={text.name} onChange={(e) => setText({ ...text, name: e.target.value })} />
                <TextField fullWidth required label="Subject" value={text.subject} onChange={(e) => setText({ ...text, subject: e.target.value })} />
                <TextField fullWidth multiline minRows={8} label="Text" value={text.body} onChange={(e) => setText({ ...text, body: e.target.value })} />
              </>
            )}
            {asking === 'schedule' && (
              <TextField
                fullWidth type="datetime-local" label="Send Date" value={sendDate} onChange={(e) => setSendDate(e.target.value)} InputLabelProps={{ shrink: true }}
                helperText={`In your own time zone, to ${people(recipients.length)}`}
              />
            )}
            {asking === 'test' && <TextField fullWidth label="Send To" value={testEmails} onChange={(e) => setTestEmails(e.target.value)} helperText="Several addresses are separated by commas" />}
          </Box>
          {formError && <Alert severity="error" sx={{ mt: 2 }}>{formError}</Alert>}
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setAsking('')}>Cancel</Button>
          {asking === 'edit' && <Button variant="contained" onClick={saveText} disabled={working || !text.name.trim() || !text.subject.trim()}>Save</Button>}
          {asking === 'schedule' && <Button variant="contained" onClick={schedule} disabled={working || !sendDate}>Schedule</Button>}
          {asking === 'test' && <Button variant="contained" onClick={sendTest} disabled={working || !testEmails.trim()}>{working ? 'Sending…' : 'Send Test'}</Button>}
        </DialogActions>
      </Dialog>

      <ConfirmDialog
        sendKey={{ kind: 'campaign', id }}
        open={asking === 'send'} title={`Send this email to ${people(recipients.length)}?`} confirmLabel="Send Now" onClose={() => setAsking('')}
        onConfirm={async () => {
          const result = await ApiService.sendCampaign(id).catch((err) => {
            if (err instanceof NoAnswerError) setWarning(`${err.message} The recipient list below shows who it was sent to.`);
            load();
            throw err;
          });
          setMessage(result.failed_count ? `${result.sent_count} sent, ${result.failed_count} failed` : `Sent to ${people(result.sent_count)}`);
          await load();
        }}
      >
        “{campaign.subject}” goes out at once. It cannot be called back.
      </ConfirmDialog>
      <ConfirmDialog
        open={asking === 'resume'} title="Resume this campaign?" confirmLabel="Resume" onClose={() => setAsking('')}
        onConfirm={async () => { await ApiService.resumeCampaign(id); setMessage('Campaign resumed'); await load(); }}
      >
        It is planned again for {formatDateTime(campaign.scheduled_send_date) || 'its send date'}, to {people(recipients.length)}.
      </ConfirmDialog>
      <ConfirmDialog
        open={asking === 'cancel'} title="Cancel this campaign?" confirmLabel="Cancel Campaign" destructive onClose={() => setAsking('')}
        onConfirm={async () => { await ApiService.updateCampaign(id, { status: 'cancelled' }); setMessage('Campaign cancelled'); await load(); }}
      >
        It will not be sent. It stays in the list as cancelled.
      </ConfirmDialog>
      <Snackbar open={Boolean(message)} autoHideDuration={6000} onClose={() => setMessage('')} message={message} />
    </Box>
  );
};

export default CampaignDetail;
