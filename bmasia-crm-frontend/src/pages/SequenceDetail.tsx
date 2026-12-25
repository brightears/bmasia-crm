import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  Alert, Box, Button, Chip, Collapse, IconButton, Menu, MenuItem, Skeleton, Snackbar, Stack, Table, TableBody, TableCell, TableContainer,
  TableHead, TablePagination, TableRow, Tooltip, Typography,
} from '@mui/material';
import {
  Add, Close, DeleteOutlined, EditOutlined, ExpandLess, ExpandMore, MailOutlined, MoreVert, Pause, PeopleOutlined, PersonRemoveOutlined, PlayArrow,
} from '@mui/icons-material';
import { useNavigate, useParams } from 'react-router-dom';
import { EmailSequence, SequenceEnrollment, SequenceStep, SequenceStepExecution } from '../types';
import ApiService from '../services/api';
import EnrollContactDialog from '../components/EnrollContactDialog';
import SequenceForm from '../components/SequenceForm';
import SequenceStepForm from '../components/SequenceStepForm';
import { ConfirmDialog, DetailField, EmptyState, FilterSelect, PageHeader, SectionCard } from '../components/ui';
import { useMissingPage } from '../hooks/useMissingPage';
import { ROWS_PER_PAGE_OPTIONS } from '../hooks/useListState';
import { formatDate, formatDateTime, humanize, visuallyHidden } from '../theme';
import { automationTone, automationTypeLabel, ENROLLMENT_STATUSES } from '../utils/emailAutomations';
import { apiErrorMessage, logApiError } from '../utils/logApiError';

const hideBelowMd = { display: { xs: 'none', md: 'table-cell' } };
const hideBelowSm = { display: { xs: 'none', sm: 'table-cell' } };
const ENROLLMENT_FILTERS = [{ value: '', label: 'All' }, ...ENROLLMENT_STATUSES];
const byPosition = (a: SequenceStep, b: SequenceStep) => a.step_number - b.step_number;

type Ask =
  | { kind: 'archive' | 'activate' | 'delete' }
  | { kind: 'deleteStep'; step: SequenceStep }
  | { kind: 'resume' | 'remove'; enrollment: SequenceEnrollment };

/** The emails one contact got or will get. */
const EmailHistory: React.FC<{ enrollmentId: string }> = ({ enrollmentId }) => {
  const [rows, setRows] = useState<SequenceStepExecution[] | null>(null);
  const [error, setError] = useState('');
  useEffect(() => {
    let current = true;
    ApiService.getSequenceStepExecutions({ enrollment: enrollmentId, ordering: 'scheduled_for', page_size: 1000 })
      .then((response) => { if (current) setRows(response.results || []); })
      .catch((err) => {
        logApiError('Failed to fetch executions:', err);
        if (current) setError('The emails could not be loaded.');
      });
    return () => { current = false; };
  }, [enrollmentId]);
  if (error) return <Alert severity="error">{error}</Alert>;
  if (!rows) return <Skeleton width="60%" />;
  if (rows.length === 0) return <Typography variant="body2" color="text.secondary">No emails planned yet.</Typography>;
  return (
    <Stack spacing={1}>
      {rows.map((row) => (
        <Box key={row.id} sx={{ display: 'flex', flexWrap: 'wrap', columnGap: 1.5, rowGap: 0.5, alignItems: 'center' }}>
          <Typography variant="body2" sx={{ fontWeight: 500, overflowWrap: 'anywhere' }}>{row.step_name}</Typography>
          <Chip size="small" label={humanize(row.status)} color={automationTone(row.status)} />
          <Typography variant="body2" color="text.secondary">
            {row.sent_at ? `Sent ${formatDateTime(row.sent_at)}` : `Planned for ${formatDateTime(row.scheduled_for)}`}
            {row.attempt_count > 1 && `, ${row.attempt_count} attempts`}
          </Typography>
          {row.error_message && <Typography variant="body2" color="error" sx={{ width: '100%', overflowWrap: 'anywhere' }}>{row.error_message}</Typography>}
        </Box>
      ))}
    </Stack>
  );
};

const SequenceDetail: React.FC = () => {
  const { id = '' } = useParams<{ id: string }>();
  const navigate = useNavigate();
  const [sequence, setSequence] = useState<EmailSequence | null>(null);
  const [steps, setSteps] = useState<SequenceStep[]>([]);
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');
  const [failure, setFailure] = useState('');
  const [menuAnchor, setMenuAnchor] = useState<HTMLElement | null>(null);
  const [formOpen, setFormOpen] = useState(false);
  const [stepForm, setStepForm] = useState<{ open: boolean; step?: SequenceStep }>({ open: false });
  const [enrollOpen, setEnrollOpen] = useState(false);
  const [asking, setAsking] = useState<Ask | null>(null);
  const [askOpen, setAskOpen] = useState(false);
  const ask = (next: Ask) => { setMenuAnchor(null); setAsking(next); setAskOpen(true); };

  const [enrollments, setEnrollments] = useState<SequenceEnrollment[] | null>(null);
  const [enrollmentCount, setEnrollmentCount] = useState(0);
  const [enrollmentStatus, setEnrollmentStatus] = useState('');
  const [page, setPage] = useState(0);
  const [size, setSize] = useState(25);
  const [expanded, setExpanded] = useState('');

  const load = useCallback(async () => {
    try {
      const [data, emails] = await Promise.all([
        ApiService.getEmailSequence(id), ApiService.getSequenceSteps({ sequence: id, ordering: 'step_number', page_size: 1000 }),
      ]);
      setSequence(data);
      setSteps([...(emails.results || [])].sort(byPosition));
      setError('');
    } catch (err: any) {
      logApiError('Load automation error:', err);
      setError(err.response?.status === 404 ? 'This automation does not exist, or it was deleted.' : 'The automation could not be loaded.');
    }
  }, [id]);
  useEffect(() => { load(); }, [load]);

  const latest = useRef(0);
  const showPageBefore = useMissingPage(enrollmentCount, size, setPage);
  const loadEnrollments = useCallback(async () => {
    const request = ++latest.current;
    try {
      const response = await ApiService.getSequenceEnrollments({
        sequence: id, ordering: '-enrolled_at', page: page + 1, page_size: size, ...(enrollmentStatus && { status: enrollmentStatus }),
      });
      if (request !== latest.current) return;
      setEnrollments(response.results || []);
      setEnrollmentCount(response.count || 0);
    } catch (err: any) {
      if (request !== latest.current) return;
      if (showPageBefore(err, page)) return;
      logApiError('Failed to fetch enrollments:', err);
      setEnrollments([]);
      setFailure('The contacts could not be loaded.');
    }
  }, [id, page, size, enrollmentStatus, showPageBefore]);
  useEffect(() => { loadEnrollments(); }, [loadEnrollments]);

  const refresh = () => Promise.all([load(), loadEnrollments()]);

  const setStatus = (status: EmailSequence['status'], done: string) => async () => {
    await ApiService.updateEmailSequence(id, { status });
    setMessage(done);
    load();
  };

  const act = async (action: () => Promise<unknown>, done: string, failed: string) => {
    setMenuAnchor(null);
    try {
      await action();
      setMessage(done);
      refresh();
    } catch (err) {
      logApiError(failed, err);
      setFailure(apiErrorMessage(err, failed));
    }
  };

  const duplicate = async () => {
    setMenuAnchor(null);
    try {
      const copy = await ApiService.duplicateEmailSequence(id);
      setMessage('Copy made. It is paused and has no contacts.');
      navigate(`/email-automations/${copy.id}`);
    } catch (err) {
      logApiError('Duplicate automation error:', err);
      setFailure(apiErrorMessage(err, 'The copy could not be finished. Check the list before trying again.'));
    }
  };

  const crumbs = [{ label: 'Email automations', to: '/email-automations' }];
  if (error) {
    return (
      <Box>
        <PageHeader title="Email automation" breadcrumbs={crumbs} />
        <Alert severity="error" action={<Button color="inherit" size="small" onClick={load}>Try again</Button>}>{error}</Alert>
      </Box>
    );
  }
  if (!sequence) return <Box aria-busy="true"><Skeleton width="40%" height={48} /><Skeleton variant="rounded" height={160} sx={{ mt: 3 }} /></Box>;

  const contactName = (e: SequenceEnrollment) => e.contact_name || e.contact_email;
  const dialog = (() => {
    switch (asking?.kind) {
      case 'activate': return {
        title: 'Make this automation active?', label: 'Make Active', run: setStatus('active', 'Automation is active'),
        text: sequence.active_enrollments > 0
          ? `Its emails can then go to the ${sequence.active_enrollments} active contact${sequence.active_enrollments === 1 ? '' : 's'}.`
          : 'Its emails can then go to the contacts you add.',
      };
      case 'archive': return {
        title: 'Archive this automation?', label: 'Archive', run: setStatus('archived', 'Automation archived'),
        text: `It is no longer used, and its history stays.${sequence.active_enrollments > 0 ? ` ${sequence.active_enrollments} contact${sequence.active_enrollments === 1 ? ' is' : 's are'} still active in it.` : ''}`,
      };
      case 'delete': return {
        title: `Delete ${sequence.name}?`, label: 'Delete', destructive: true, text: 'The automation and its emails are deleted. This cannot be undone.',
        run: async () => { await ApiService.deleteEmailSequence(id); navigate('/email-automations'); },
      };
      case 'deleteStep': return {
        title: `Delete ${asking.step.name}?`, label: 'Delete', destructive: true, text: 'This email is taken out of the automation. This cannot be undone.',
        run: async () => { await ApiService.deleteSequenceStep(asking.step.id); setMessage('Email deleted'); refresh(); },
      };
      case 'resume': return {
        title: `Resume emails to ${contactName(asking.enrollment)}?`, label: 'Resume', text: 'Emails that are due can go out soon after.',
        run: async () => {
          // The note says what a person has to do before the next email goes out.
          const { resume_note: note } = await ApiService.resumeSequenceEnrollment(asking.enrollment.id);
          setMessage(note ? `Contact resumed. ${note}` : 'Contact resumed');
          refresh();
        },
      };
      case 'remove': return {
        title: `Remove ${contactName(asking.enrollment)}?`, label: 'Remove', destructive: true,
        text: 'The contact gets no more emails from this automation, and its history here is deleted.',
        run: async () => { await ApiService.deleteSequenceEnrollment(asking.enrollment.id); setMessage('Contact removed'); refresh(); },
      };
      default: return null;
    }
  })();

  return (
    <Box>
      <PageHeader
        title={sequence.name} subtitle={sequence.description || undefined} breadcrumbs={crumbs}
        meta={<Chip size="small" label={humanize(sequence.status)} color={automationTone(sequence.status)} />}
        actions={<>
          <Button variant="outlined" startIcon={<EditOutlined />} onClick={() => setFormOpen(true)}>Edit</Button>
          <Button variant="contained" startIcon={<Add />} onClick={() => setEnrollOpen(true)}>Add Contact</Button>
          <IconButton aria-label="More actions" onClick={(e) => setMenuAnchor(e.currentTarget)}><MoreVert /></IconButton>
        </>}
      />
      <Menu anchorEl={menuAnchor} open={Boolean(menuAnchor)} onClose={() => setMenuAnchor(null)}>
        {sequence.status !== 'active' && <MenuItem onClick={() => ask({ kind: 'activate' })}>Make active</MenuItem>}
        {sequence.status === 'active' && (
          <MenuItem onClick={() => act(() => ApiService.updateEmailSequence(id, { status: 'paused' }), 'Automation paused', 'The automation could not be paused.')}>Pause</MenuItem>
        )}
        <MenuItem onClick={duplicate}>Duplicate</MenuItem>
        {sequence.status !== 'archived' && <MenuItem onClick={() => ask({ kind: 'archive' })}>Archive</MenuItem>}
        <MenuItem onClick={() => ask({ kind: 'delete' })} sx={{ color: 'error.main' }}>Delete</MenuItem>
      </Menu>

      <Stack spacing={3}>
        <SectionCard title="Details">
          <Box sx={{ display: 'grid', gap: 2, gridTemplateColumns: { xs: '1fr 1fr', md: 'repeat(4, 1fr)' } }}>
            <DetailField label="Type">{automationTypeLabel(sequence.sequence_type)}</DetailField>
            <DetailField label="Active contacts">{sequence.active_enrollments}</DetailField>
            <DetailField label="Created by">{sequence.created_by_name}</DetailField>
            <DetailField label="Created">{formatDate(sequence.created_at)}</DetailField>
          </Box>
        </SectionCard>

        <SectionCard title={`Emails (${steps.length})`} disablePadding action={<Button size="small" startIcon={<Add />} onClick={() => setStepForm({ open: true })}>Add Email</Button>}>
          {steps.length === 0 ? (
            <EmptyState icon={<MailOutlined />} title="No emails yet" description="Add the first one with Add Email. You choose a template and the days to wait." compact />
          ) : (
            <TableContainer>
              <Table aria-label="Emails">
                <TableHead>
                  <TableRow>
                    <TableCell>Email</TableCell>
                    <TableCell align="right">Days to wait</TableCell>
                    <TableCell sx={hideBelowSm}>Status</TableCell>
                    <TableCell align="right"><Box component="span" sx={visuallyHidden}>Actions</Box></TableCell>
                  </TableRow>
                </TableHead>
                <TableBody>
                  {steps.map((step) => (
                    <TableRow key={step.id}>
                      <TableCell>
                        <Typography sx={{ fontWeight: 600, fontSize: '0.875rem', overflowWrap: 'anywhere' }}>{step.step_number}. {step.name}</Typography>
                        <Typography variant="body2" color="text.secondary" sx={{ overflowWrap: 'anywhere' }}>{step.email_template_name}</Typography>
                      </TableCell>
                      <TableCell align="right">{step.delay_days}</TableCell>
                      <TableCell sx={hideBelowSm}><Chip size="small" label={step.is_active ? 'Active' : 'Inactive'} color={step.is_active ? 'success' : 'default'} /></TableCell>
                      <TableCell align="right" sx={{ whiteSpace: 'nowrap' }}>
                        <Tooltip title="Edit"><IconButton size="small" aria-label={`Edit ${step.name}`} onClick={() => setStepForm({ open: true, step })}><EditOutlined fontSize="small" /></IconButton></Tooltip>
                        <Tooltip title="Delete"><IconButton size="small" aria-label={`Delete ${step.name}`} onClick={() => ask({ kind: 'deleteStep', step })}><DeleteOutlined fontSize="small" /></IconButton></Tooltip>
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </TableContainer>
          )}
        </SectionCard>

        <SectionCard
          title={`Contacts (${enrollmentCount})`} disablePadding
          action={<FilterSelect label="Status" value={enrollmentStatus} options={ENROLLMENT_FILTERS} onChange={(value) => { setEnrollmentStatus(value); setPage(0); }} />}
        >
          {!enrollments ? <Box sx={{ p: 2 }}><Skeleton width="70%" /><Skeleton width="60%" /></Box> : enrollments.length === 0 ? (
            <EmptyState
              icon={<PeopleOutlined />} compact title={enrollmentStatus ? 'No contacts with this status' : 'No contacts yet'}
              description={enrollmentStatus ? 'Choose another status.' : 'Add one with Add Contact.'}
            />
          ) : (
            <>
              <TableContainer>
                <Table aria-label="Contacts">
                  <TableHead>
                    <TableRow>
                      <TableCell>Contact</TableCell>
                      <TableCell sx={hideBelowSm}>Emails sent</TableCell>
                      <TableCell>Status</TableCell>
                      <TableCell sx={hideBelowMd}>Added</TableCell>
                      <TableCell align="right"><Box component="span" sx={visuallyHidden}>Actions</Box></TableCell>
                    </TableRow>
                  </TableHead>
                  <TableBody>
                    {enrollments.map((enrollment) => {
                      const name = contactName(enrollment);
                      const isOpen = expanded === enrollment.id;
                      const running = enrollment.status === 'active' || enrollment.status === 'paused';
                      return (
                        <React.Fragment key={enrollment.id}>
                          <TableRow sx={{ '& > td': { borderBottom: isOpen ? 'none' : undefined } }}>
                            <TableCell>
                              <Typography sx={{ fontWeight: 600, fontSize: '0.875rem', overflowWrap: 'anywhere' }}>{name}</Typography>
                              <Typography variant="body2" color="text.secondary" sx={{ overflowWrap: 'anywhere' }}>{enrollment.company_name}</Typography>
                            </TableCell>
                            <TableCell sx={hideBelowSm}>{enrollment.progress.split(' ')[0].replace('/', ' of ')}</TableCell>
                            <TableCell><Chip size="small" label={humanize(enrollment.status)} color={automationTone(enrollment.status)} /></TableCell>
                            <TableCell sx={{ ...hideBelowMd, whiteSpace: 'nowrap' }}>{formatDate(enrollment.enrolled_at)}</TableCell>
                            <TableCell align="right" sx={{ whiteSpace: { sm: 'nowrap' } }}>
                              <Tooltip title={isOpen ? 'Hide emails' : 'Show emails'}>
                                <IconButton size="small" aria-expanded={isOpen} aria-label={`${isOpen ? 'Hide' : 'Show'} emails to ${name}`} onClick={() => setExpanded(isOpen ? '' : enrollment.id)}>
                                  {isOpen ? <ExpandLess fontSize="small" /> : <ExpandMore fontSize="small" />}
                                </IconButton>
                              </Tooltip>
                              {running && (enrollment.status === 'paused' ? (
                                <Tooltip title="Resume"><IconButton size="small" aria-label={`Resume ${name}`} onClick={() => ask({ kind: 'resume', enrollment })}><PlayArrow fontSize="small" /></IconButton></Tooltip>
                              ) : (
                                <Tooltip title="Pause">
                                  <IconButton size="small" aria-label={`Pause ${name}`} onClick={() => act(() => ApiService.pauseSequenceEnrollment(enrollment.id), 'Contact paused', 'The contact could not be paused.')}>
                                    <Pause fontSize="small" />
                                  </IconButton>
                                </Tooltip>
                              ))}
                              {enrollment.status !== 'unsubscribed' && (
                                <Tooltip title="Remove"><IconButton size="small" aria-label={`Remove ${name}`} onClick={() => ask({ kind: 'remove', enrollment })}><PersonRemoveOutlined fontSize="small" /></IconButton></Tooltip>
                              )}
                            </TableCell>
                          </TableRow>
                          {isOpen && (
                            <TableRow><TableCell colSpan={5} sx={{ pt: 0 }}><Collapse in appear><EmailHistory enrollmentId={enrollment.id} /></Collapse></TableCell></TableRow>
                          )}
                        </React.Fragment>
                      );
                    })}
                  </TableBody>
                </Table>
              </TableContainer>
              <TablePagination
                component="div" rowsPerPageOptions={[...ROWS_PER_PAGE_OPTIONS]} count={enrollmentCount} rowsPerPage={size}
                page={Math.min(page, Math.max(0, Math.ceil(enrollmentCount / size) - 1))} onPageChange={(_, next) => setPage(next)}
                onRowsPerPageChange={(e) => { setSize(Number(e.target.value)); setPage(0); }}
              />
            </>
          )}
        </SectionCard>
      </Stack>

      <SequenceForm open={formOpen} onClose={() => setFormOpen(false)} sequence={sequence} onSuccess={() => { setFormOpen(false); setMessage('Automation saved'); load(); }} />
      <SequenceStepForm
        open={stepForm.open} step={stepForm.step} sequenceId={id} sequenceType={sequence.sequence_type} existingSteps={steps}
        onClose={() => setStepForm({ open: false })} onSuccess={() => { setStepForm({ open: false }); setMessage('Email saved'); refresh(); }}
      />
      <EnrollContactDialog open={enrollOpen} onClose={() => setEnrollOpen(false)} sequenceId={id} onSuccess={() => { setEnrollOpen(false); setMessage('Contact added'); refresh(); }} />
      <ConfirmDialog
        open={askOpen} title={dialog?.title} confirmLabel={dialog?.label || ''} destructive={Boolean(dialog && 'destructive' in dialog)}
        onConfirm={() => dialog?.run()} onClose={() => setAskOpen(false)}
      >
        {dialog?.text}
      </ConfirmDialog>
      <Snackbar open={Boolean(message)} autoHideDuration={message.length > 40 ? null : 4000} message={message}
        // A resume note stays until it is closed: a click elsewhere on the page must not take it away.
        onClose={(_, reason) => { if (reason !== 'clickaway' || message.length <= 40) setMessage(''); }}
        action={message.length > 40 && <IconButton size="small" color="inherit" aria-label="Close message" onClick={() => setMessage('')}><Close fontSize="small" /></IconButton>} />
      <Snackbar open={Boolean(failure)} onClose={(_, reason) => { if (reason !== 'clickaway') setFailure(''); }}>
        <Alert severity="error" variant="filled" onClose={() => setFailure('')}>{failure}</Alert>
      </Snackbar>
    </Box>
  );
};

export default SequenceDetail;
