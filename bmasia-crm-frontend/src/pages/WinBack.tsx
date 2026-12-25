import React, { useCallback, useState } from 'react';
import DOMPurify from 'dompurify';
import {
  Alert, Box, Button, Checkbox, Chip, CircularProgress, Dialog, DialogActions, DialogContent, DialogTitle, FormControlLabel, Link, MenuItem, Paper, Skeleton,
  Snackbar, Stack, Tab, Table, TableBody, TableCell, TableContainer, TableHead, TableRow, Tabs, TextField, Typography,
} from '@mui/material';
import { AutoAwesome, MarkEmailRead, Search, Send, SentimentSatisfiedAlt } from '@mui/icons-material';
import ApiService from '../services/api';
import { NoAnswerError } from '../utils/documentEmail';
import { trackSend } from '../utils/unansweredSends';
import { useSendAgain } from '../hooks/useSendAgain';
import { EmptyState, FilterSelect, PageHeader, ProductChip } from '../components/ui';
import { formatDate, formatDateTime, formatMoney, visuallyHidden } from '../theme';
import { useCurrentLoad } from '../hooks/useCurrentLoad';
import { hideOnLaptop, hideOnPhone, phoneOnly } from '../utils/tableColumns';
import { ChurnInsightReport, WinBackCandidate, WinBackStatus, WinBackSummary } from '../types';

type TabKey = 'review' | 'new' | 'sent' | 'closed' | 'insights';

const TAB_STATUSES: Record<Exclude<TabKey, 'insights'>, WinBackStatus[]> = {
  review: ['pending_review'],
  new: ['identified', 'needs_contact'],
  sent: ['approved', 'sent', 'replied'],
  closed: ['won_back', 'lost', 'skipped'],
};

const PRODUCTS = [
  { value: 'beatbreeze', label: 'Beat Breeze' },
  { value: 'soundtrack', label: 'Soundtrack Your Brand' },
  { value: 'all', label: 'All products' },
];

const PERIODS = [{ value: '90', label: '3 months' }, { value: '183', label: '6 months' }, { value: '365', label: '12 months' }];
/** Lines under the customer's name that stand in for a hidden column. */
const belowMd = { display: { xs: 'block', md: 'none' } };
const belowLaptop = { '@media (min-width: 1400px)': { display: 'none' }, overflowWrap: 'anywhere' };
const hideOnTablet = { display: { xs: 'none', md: 'table-cell' } };

const STATUS_COLOR: Record<WinBackStatus, 'default' | 'warning' | 'info' | 'success' | 'error' | 'primary'> = {
  identified: 'default',
  needs_contact: 'error',
  pending_review: 'warning',
  approved: 'info',
  sent: 'info',
  replied: 'primary',
  won_back: 'success',
  lost: 'default',
  skipped: 'default',
};

function errorText(err: unknown, fallback: string): string {
  const data = (err as { response?: { data?: { error?: string; detail?: string } } })?.response?.data;
  return data?.error || data?.detail || fallback;
}

function money(c: WinBackCandidate): string {
  return c.annual_value ? formatMoney(Math.round(Number(c.annual_value)), c.currency) : '';
}

const EMPTY_TEXT: Record<Exclude<TabKey, 'insights'>, [string, string]> = {
  review: ['Nothing to review', 'Drafts that Claude has written appear here for your approval.'],
  new: ['No customers found yet', 'Choose a product and a period, then use Find Customers Who Left.'],
  sent: ['No emails approved yet', 'Emails appear here once you approve them.'],
  closed: ['Nothing closed yet', 'Customers you won back, lost or skipped appear here.'],
};

const safeHtml = (html: string) =>
  DOMPurify.sanitize(html, { ALLOWED_TAGS: ['p', 'br', 'strong', 'b', 'em', 'i', 'ul', 'ol', 'li'], ALLOWED_ATTR: [] });

const WinBack: React.FC = () => {
  const [tab, setTab] = useState<TabKey>('review');
  const [product, setProduct] = useState('beatbreeze');
  const [windowDays, setWindowDays] = useState(183);
  const [rows, setRows] = useState<WinBackCandidate[]>([]);
  const [summary, setSummary] = useState<WinBackSummary | null>(null);
  const [loading, setLoading] = useState(false);
  const [loadFailed, setLoadFailed] = useState(false);
  const [busy, setBusy] = useState(false);
  /** About one document or email; it stays until it is dismissed, also when the list is loaded again. */
  const [warning, setWarning] = useState('');
  const [toast, setToast] = useState<{ text: string; error?: boolean } | null>(null);

  const [draftFor, setDraftFor] = useState<WinBackCandidate | null>(null);
  const [offer, setOffer] = useState('');
  const [instructions, setInstructions] = useState('');
  const [freshResearch, setFreshResearch] = useState(false);

  const [reviewFor, setReviewFor] = useState<WinBackCandidate | null>(null);
  const sendAgain = useSendAgain('winback', reviewFor?.id, Boolean(reviewFor));
  const [subject, setSubject] = useState('');
  const [body, setBody] = useState('');

  const [feedbackFor, setFeedbackFor] = useState<WinBackCandidate | null>(null);
  const [feedbackText, setFeedbackText] = useState('');
  const [feedbackSource, setFeedbackSource] = useState('call');

  const [reports, setReports] = useState<ChurnInsightReport[]>([]);

  const load = useCallback(async (isCurrent: () => boolean) => {
    setLoading(true);
    setLoadFailed(false);
    try {
      const s = await ApiService.getWinBackSummary();
      if (!isCurrent()) return;
      setSummary(s);
      if (tab === 'insights') {
        const data = await ApiService.getChurnInsights();
        if (!isCurrent()) return;
        setReports(Array.isArray(data) ? data : data.results || []);
      } else {
        const data = await ApiService.getWinBackCandidates({
          status: TAB_STATUSES[tab].join(','),
          product: product === 'all' ? undefined : product,
          page_size: 200,
        });
        if (!isCurrent()) return;
        setRows(data.results || []);
      }
    } catch (err) {
      if (!isCurrent()) return;
      setRows([]);
      setReports([]);
      setLoadFailed(true);
      setToast({ text: errorText(err, 'Could not load win-back data'), error: true });
    } finally {
      if (isCurrent()) setLoading(false);
    }
  }, [tab, product]);
  const reload = useCurrentLoad(load);

  const run = async (fn: () => Promise<unknown>, ok: string) => {
    setBusy(true);
    try {
      await fn();
      if (ok) setToast({ text: ok });
      reload();
      return true;
    } catch (err) {
      setToast({ text: errorText(err, 'Something went wrong'), error: true });
      return false;
    } finally {
      setBusy(false);
    }
  };

  const scan = () =>
    run(async () => {
      const r = await ApiService.scanWinBack({ product, window_days: windowDays });
      setToast({ text: `${r.created} new, ${r.already_listed} already listed` });
      setTab('new');
    }, '');

  const openDraft = (c: WinBackCandidate) => {
    setDraftFor(c);
    setOffer(c.offer || summary?.default_offer || '');
    setInstructions('');
    setFreshResearch(false);
  };

  const doDraft = async () => {
    if (!draftFor) return;
    setBusy(true);
    try {
      const updated = await ApiService.draftWinBack(draftFor.id, {
        offer, instructions, refresh_research: freshResearch,
      });
      setDraftFor(null);
      setReviewFor(null);
      if (updated.queued) {
        setToast({ text: 'Queued. The Mac session drafts it on its next run; it will show up under To review.' });
      } else {
        openReview(updated);
      }
      reload();
    } catch (err) {
      setToast({ text: errorText(err, 'Claude could not draft this email'), error: true });
    } finally {
      setBusy(false);
    }
  };

  const openReview = (c: WinBackCandidate) => {
    setReviewFor(c);
    setSubject(c.draft_subject);
    setBody(c.draft_body_html);
  };

  const sessionMode = summary?.drafter !== 'api';

  const send = async () => {
    if (!reviewFor) return;
    const { id, contact_email: address } = reviewFor;
    let unanswered = false;
    const done = await run(
      () => trackSend('winback', id, () => ApiService.approveWinBack(id, { subject, body_html: body })).catch((err) => {
        unanswered = err instanceof NoAnswerError;
        throw err;
      }),
      `Sent to ${reviewFor.contact_email}`,
    );
    // The email may have gone out: no second Send here, the list shows how it stands now.
    if (unanswered) {
      setToast(null);
      setWarning(`The email to ${address} may have gone out: no answer came from the server. Check the email history before sending it again.`);
      reload();
    }
    if (done || unanswered) setReviewFor(null);
  };

  const approveForGmail = async () => {
    if (!reviewFor) return;
    const done = await run(
      () => ApiService.approveWinBackForGmail(reviewFor.id, { subject, body_html: body }),
      'Approved. The Mac session puts it in your Gmail drafts on its next run.',
    );
    if (done) setReviewFor(null);
  };

  const saveFeedback = async () => {
    if (!feedbackFor) return;
    const done = await run(
      () => ApiService.recordWinBackFeedback(feedbackFor.id, { text: feedbackText, source: feedbackSource }),
      'Feedback saved and classified',
    );
    if (done) {
      setFeedbackFor(null);
      setFeedbackText('');
    }
  };

  const generateInsights = () =>
    run(() => ApiService.generateChurnInsights({ product, window_days: windowDays }), 'Insights ready');

  const latest = reports[0];
  const zonesOf = (c: WinBackCandidate) => `${c.zones} ${c.zones === 1 ? 'zone' : 'zones'}`;
  const reasonOf = (c: WinBackCandidate) => [c.churn_reason !== 'unknown' && c.churn_reason_display, c.churn_reason_detail].filter(Boolean).join('. ');
  const showReason = rows.some(reasonOf);
  const status = (c: WinBackCandidate) => (
    <>
      <Chip size="small" label={c.status_display} color={STATUS_COLOR[c.status]} />
      {c.status === 'approved' && (
        <Typography variant="caption" display="block" color="text.secondary">
          {c.gmail_draft_at ? 'In your Gmail drafts' : 'Waiting for the Mac session'}
        </Typography>
      )}
      {['identified', 'pending_review'].includes(c.status) && c.draft_requested_at && (!c.drafted_at || c.drafted_at < c.draft_requested_at) && (
        <Typography variant="caption" display="block" color="text.secondary">Draft queued for the Mac session</Typography>
      )}
    </>
  );

  return (
    <Box>
      <PageHeader
        title="Win-back"
        subtitle="Customers whose contract ended and who have nothing live since. Claude drafts a personal email for each; nothing is sent until you approve it."
      />
      {warning && <Alert severity="warning" sx={{ mb: 2, overflowWrap: 'anywhere' }} onClose={() => setWarning('')}>{warning}</Alert>}

      <Paper sx={{ mb: 2, overflow: 'hidden' }}>
        <Box sx={{ p: 2, display: 'flex', gap: 1.5, flexWrap: 'wrap', alignItems: 'center' }}>
          <FilterSelect label="Product" value={product} options={PRODUCTS} onChange={setProduct} minWidth={200} />
          <FilterSelect label="Left in the last" value={String(windowDays)} options={PERIODS} onChange={(v) => setWindowDays(Number(v))} minWidth={140} />
          <Button variant="contained" startIcon={<Search />} onClick={scan} disabled={busy} sx={{ flexShrink: 0, whiteSpace: 'nowrap', width: { xs: '100%', sm: 'auto' } }}>
            Find Customers Who Left
          </Button>
        </Box>
        <Box sx={{ px: 2, pb: 2 }}>
          {summary?.default_offer && <Typography variant="body2">Default offer: {summary.default_offer}</Typography>}
          <Typography variant="body2" color="text.secondary">
            {sessionMode
              ? 'Drafting runs in a scheduled Claude session on the Mac. Approved emails go to your Gmail drafts and you send them from Gmail. The session then logs the send and any reply here.'
              : 'Replies are picked up by the reply checker and Claude sorts out why they left.'}
          </Typography>
        </Box>
        <Tabs value={tab} onChange={(_, v) => setTab(v)} variant="scrollable" allowScrollButtonsMobile sx={{ borderTop: 1, borderBottom: 1, borderColor: 'divider', px: 1 }}>
          <Tab value="review" label={`To review${summary?.pending_review ? ` (${summary.pending_review})` : ''}`} />
          <Tab value="new" label="Found" />
          <Tab value="sent" label={`Approved, sent and replies${summary?.approved ? ` (${summary.approved} approved)` : ''}`} />
          <Tab value="closed" label="Closed" />
          <Tab value="insights" label="Why they left" />
        </Tabs>

      {loading ? (
        <Box sx={{ p: 2.5 }}><Skeleton width="80%" /><Skeleton width="65%" /><Skeleton width="72%" /></Box>
      ) : loadFailed ? (
        <EmptyState title={tab === 'insights' ? 'The analysis could not be loaded' : 'The customers could not be loaded'} action={<Button variant="outlined" onClick={reload}>Try Again</Button>} />
      ) : tab === 'insights' ? (
        <Box sx={{ p: 2.5 }}>
          <Stack direction="row" spacing={2} alignItems="center" sx={{ mb: 2 }}>
            {sessionMode ? (
              <Typography variant="body2" color="text.secondary">
                The scheduled Mac session writes a new analysis and 5-step plan on each run.
              </Typography>
            ) : (
              <Button variant="contained" startIcon={<AutoAwesome />} onClick={generateInsights} disabled={busy}>
                Analyse and Write a Plan
              </Button>
            )}
            {busy && <CircularProgress size={20} />}
          </Stack>
          {summary && Object.keys(summary.by_reason).length > 0 && (
            <Stack direction="row" spacing={1} sx={{ mb: 2, flexWrap: 'wrap', gap: 1 }}>
              {Object.entries(summary.by_reason).sort((a, b) => b[1] - a[1]).map(([reason, n]) => (
                <Chip key={reason} label={`${reason.replace('_', ' ')}: ${n}`} size="small" />
              ))}
            </Stack>
          )}
          {latest ? (
            <Box>
              <Typography variant="caption" color="text.secondary">
                {formatDateTime(latest.created_at)} · {latest.candidate_count} customers ·{' '}
                {latest.feedback_count} answers · {latest.product || 'all products'}
              </Typography>
              <Typography sx={{ my: 2 }}>{latest.summary}</Typography>
              <Typography component="div" sx={{ whiteSpace: 'pre-wrap', fontSize: 14, lineHeight: 1.6 }}>
                {latest.plan_markdown}
              </Typography>
            </Box>
          ) : (
            <Typography variant="body2" color="text.secondary">No analysis yet. Find customers who left first, then run the analysis.</Typography>
          )}
        </Box>
      ) : rows.length === 0 ? (
        <EmptyState icon={<SentimentSatisfiedAlt />} title={EMPTY_TEXT[tab][0]} description={EMPTY_TEXT[tab][1]} />
      ) : (
        <TableContainer sx={{ borderRadius: 0 }}>
          <Table aria-label="Customers who left">
            <TableHead>
              <TableRow>
                <TableCell>Customer</TableCell>
                <TableCell sx={hideOnPhone}>Product</TableCell>
                <TableCell sx={hideOnPhone}>Left on</TableCell>
                <TableCell align="right" sx={hideOnTablet}>Last value</TableCell>
                <TableCell sx={{ ...hideOnTablet, ...hideOnLaptop }}>Contact</TableCell>
                <TableCell sx={hideOnPhone}>Status</TableCell>
                {showReason && <TableCell sx={{ ...hideOnTablet, ...hideOnLaptop }}>Why they left</TableCell>}
                <TableCell align="right"><Box component="span" sx={visuallyHidden}>Actions</Box></TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {rows.map((c) => (
                <TableRow key={c.id} hover>
                  <TableCell sx={{ minWidth: { sm: 160 } }}>
                    <Typography sx={{ fontWeight: 600, fontSize: '0.875rem', overflowWrap: 'anywhere' }}>{c.company_name}</Typography>
                    <Typography variant="body2" color="text.secondary">
                      {[c.company_industry, c.company_country, c.contract_number].filter(Boolean).join(' · ')}
                    </Typography>
                    <Typography variant="body2" color="text.secondary" sx={phoneOnly}>{c.product_display}, left {formatDate(c.churned_on)}</Typography>
                    <Typography variant="body2" color="text.secondary" sx={belowMd}>{[money(c), zonesOf(c)].filter(Boolean).join(', ')}</Typography>
                    <Typography variant="body2" color={c.contact_email ? 'text.secondary' : 'error'} sx={belowLaptop}>
                      {c.contact_email ? [c.contact_name, c.contact_email].filter(Boolean).join(', ') : 'No emailable contact'}
                    </Typography>
                    {reasonOf(c) && <Typography variant="body2" color="text.secondary" sx={belowLaptop}>Why they left: {reasonOf(c)}</Typography>}
                    <Box sx={{ ...phoneOnly, mt: 0.5 }}>{status(c)}</Box>
                  </TableCell>
                  <TableCell sx={hideOnPhone}>{['beatbreeze', 'soundtrack', 'mixed'].includes(c.product) ? <ProductChip value={c.product} /> : c.product_display}</TableCell>
                  <TableCell sx={{ ...hideOnPhone, whiteSpace: 'nowrap' }}>{formatDate(c.churned_on)}</TableCell>
                  <TableCell align="right" sx={{ ...hideOnTablet, whiteSpace: 'nowrap' }}>
                    {money(c) || '—'}
                    <Typography variant="body2" color="text.secondary">{zonesOf(c)}</Typography>
                  </TableCell>
                  <TableCell sx={{ ...hideOnTablet, ...hideOnLaptop, maxWidth: 200, overflowWrap: 'anywhere' }}>
                    {c.contact_email ? (
                      <>
                        <Typography variant="body2">{c.contact_name}</Typography>
                        <Typography variant="caption" color="text.secondary">{c.contact_email}</Typography>
                      </>
                    ) : (
                      <Typography variant="caption" color="error">No emailable contact</Typography>
                    )}
                  </TableCell>
                  <TableCell sx={hideOnPhone}>{status(c)}</TableCell>
                  {showReason && <TableCell sx={{ ...hideOnTablet, ...hideOnLaptop, maxWidth: 220 }}>
                    {c.churn_reason !== 'unknown' && (
                      <Typography variant="body2">{c.churn_reason_display}</Typography>
                    )}
                    {c.churn_reason_detail && (
                      <Typography variant="caption" color="text.secondary">{c.churn_reason_detail}</Typography>
                    )}
                  </TableCell>}
                  <TableCell align="right" sx={{ pl: 0, whiteSpace: { sm: 'nowrap' } }}>
                    {c.status === 'identified' && (
                      <Button size="small" startIcon={<AutoAwesome />} onClick={() => openDraft(c)}>Draft</Button>
                    )}
                    {c.status === 'pending_review' && (
                      <Button size="small" variant="contained" onClick={() => openReview(c)}>Review</Button>
                    )}
                    {(c.status === 'sent' || c.status === 'replied') && (
                      <>
                        <Button size="small" onClick={() => { setFeedbackFor(c); setFeedbackText(''); }}>
                          Add feedback
                        </Button>
                        <Button size="small" color="success" disabled={busy}
                          onClick={() => run(() => ApiService.setWinBackOutcome(c.id, { outcome: 'won_back' }), 'Marked won back')}>
                          Won
                        </Button>
                        <Button size="small" color="inherit" disabled={busy}
                          onClick={() => run(() => ApiService.setWinBackOutcome(c.id, { outcome: 'lost' }), 'Marked lost')}>
                          Lost
                        </Button>
                      </>
                    )}
                    {['identified', 'needs_contact', 'pending_review', 'approved'].includes(c.status) && (
                      <Button size="small" color="inherit" disabled={busy}
                        onClick={() => run(() => ApiService.skipWinBack(c.id), 'Skipped')}>
                        Skip
                      </Button>
                    )}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </TableContainer>
      )}
      </Paper>

      {/* Ask Claude for a draft */}
      <Dialog open={!!draftFor} onClose={() => !busy && setDraftFor(null)} fullWidth maxWidth="sm">
        <DialogTitle>Draft a win-back email to {draftFor?.company_name}</DialogTitle>
        <DialogContent>
          <TextField label="Offer" value={offer} onChange={(e) => setOffer(e.target.value)} fullWidth
            margin="normal" helperText="Claude makes exactly this offer." />
          <TextField label="Anything else Claude should know (optional)" value={instructions}
            onChange={(e) => setInstructions(e.target.value)} fullWidth multiline minRows={2} margin="normal"
            placeholder="e.g. They renovated in June; the GM changed." />
          <Typography variant="body2" color="text.secondary" sx={{ mt: 1 }}>
            Claude first researches the customer on the web and in the CRM, writes to their likely pain points
            with the differentiators that fit, then edits the email with the no-ai-slop skill.
            {sessionMode
              ? ' This is queued for the scheduled Claude session on the Mac and shows up under To review after its next run.'
              : ' This takes up to two minutes.'}
            {' '}Nothing is sent.
          </Typography>
          {!sessionMode && draftFor?.researched_at && (
            <FormControlLabel
              control={<Checkbox checked={freshResearch} onChange={(e) => setFreshResearch(e.target.checked)} />}
              label={`Research again (last researched ${formatDate(draftFor.researched_at)})`}
            />
          )}
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setDraftFor(null)} disabled={busy}>Cancel</Button>
          <Button variant="contained" onClick={doDraft} disabled={busy}
            startIcon={busy ? <CircularProgress size={16} /> : <AutoAwesome />}>
            {sessionMode ? 'Queue for Claude' : 'Draft with Claude'}
          </Button>
        </DialogActions>
      </Dialog>

      {/* Review and send */}
      <Dialog open={!!reviewFor} onClose={() => !busy && setReviewFor(null)} fullWidth maxWidth="md">
        <DialogTitle>{sessionMode ? 'Review before it goes to Gmail' : 'Review before sending'}</DialogTitle>
        <DialogContent>
          <Typography variant="body2" sx={{ mb: 1 }}>
            To <strong>{reviewFor?.contact_name}</strong> &lt;{reviewFor?.contact_email}&gt; at {reviewFor?.company_name}
          </Typography>
          {!!reviewFor?.quality_flags?.length && (
            <Alert severity="warning" sx={{ mb: 2 }}>
              Still reads a bit like AI: {reviewFor.quality_flags.join(', ')}. Fix these before sending.
            </Alert>
          )}
          {reviewFor?.pitch_angle && (
            <Alert severity="info" icon={false} sx={{ mb: 1, whiteSpace: 'pre-line' }}>
              <strong>Angle:</strong> {reviewFor.pitch_angle}
            </Alert>
          )}
          {reviewFor?.personalisation_notes && (
            <Alert severity="info" sx={{ mb: 1, whiteSpace: 'pre-line' }}>{reviewFor.personalisation_notes}</Alert>
          )}
          {reviewFor?.research_brief && (
            <Box component="details" sx={{ mb: 2 }}>
              <Typography component="summary" variant="body2" sx={{ cursor: 'pointer', fontWeight: 500 }}>
                Research on {reviewFor.company_name}
                {reviewFor.researched_at ? ` (${formatDate(reviewFor.researched_at)})` : ''}
              </Typography>
              <Typography variant="body2" sx={{ whiteSpace: 'pre-line', mt: 1 }}>{reviewFor.research_brief}</Typography>
              {reviewFor.research_sources?.length > 0 && (
                <Stack spacing={0.5} sx={{ mt: 1 }}>
                  {reviewFor.research_sources.map((src) => (
                    <Link key={src.url} href={src.url} target="_blank" rel="noopener noreferrer" variant="caption">
                      {src.title}
                    </Link>
                  ))}
                </Stack>
              )}
            </Box>
          )}
          {sendAgain.notice}
          {reviewFor?.send_error && <Alert severity="error" sx={{ mb: 2 }}>{reviewFor.send_error}</Alert>}
          <TextField label="Subject" value={subject} onChange={(e) => setSubject(e.target.value)} fullWidth
            margin="dense" />
          <TextField label="Body (HTML)" value={body} onChange={(e) => setBody(e.target.value)} fullWidth multiline
            minRows={8} margin="dense" sx={{ fontFamily: 'monospace' }} />
          <Typography variant="overline" color="text.secondary">Preview</Typography>
          <Paper variant="outlined" sx={{ p: 2 }}>
            <Box dangerouslySetInnerHTML={{ __html: safeHtml(body) }} sx={{ '& p': { mt: 0 } }} />
          </Paper>
        </DialogContent>
        <DialogActions>
          <Button onClick={() => reviewFor && openDraft(reviewFor)} disabled={busy}>Redraft</Button>
          <Box sx={{ flex: 1 }} />
          <Button onClick={() => setReviewFor(null)} disabled={busy}>Close</Button>
          {sessionMode ? (
            <>
              <Button onClick={send} disabled={busy || sendAgain.blocked || !subject.trim() || !body.trim()} startIcon={<Send />}>
                {sendAgain.label('Send now from the CRM')}
              </Button>
              <Button variant="contained" onClick={approveForGmail} disabled={busy || sendAgain.blocked || !subject.trim() || !body.trim()}
                startIcon={busy ? <CircularProgress size={16} /> : <MarkEmailRead />}>
                Approve for Gmail draft
              </Button>
            </>
          ) : (
            <Button variant="contained" onClick={send} disabled={busy || sendAgain.blocked || !subject.trim() || !body.trim()}
              startIcon={busy ? <CircularProgress size={16} /> : <Send />}>
              {sendAgain.label('Approve and send')}
            </Button>
          )}
        </DialogActions>
      </Dialog>

      {/* Feedback from a call or forwarded reply */}
      <Dialog open={!!feedbackFor} onClose={() => !busy && setFeedbackFor(null)} fullWidth maxWidth="sm">
        <DialogTitle>What did {feedbackFor?.company_name} say?</DialogTitle>
        <DialogContent>
          <TextField select label="Source" value={feedbackSource} onChange={(e) => setFeedbackSource(e.target.value)}
            margin="normal" size="small">
            <MenuItem value="call">Call</MenuItem>
            <MenuItem value="email_reply">Email reply</MenuItem>
            <MenuItem value="manual">Other</MenuItem>
          </TextField>
          <TextField label="Their words or your notes" value={feedbackText}
            onChange={(e) => setFeedbackText(e.target.value)} fullWidth multiline minRows={4} margin="normal" />
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setFeedbackFor(null)} disabled={busy}>Cancel</Button>
          <Button variant="contained" onClick={saveFeedback} disabled={busy || !feedbackText.trim()}>
            Save
          </Button>
        </DialogActions>
      </Dialog>

      <Snackbar open={!!toast} autoHideDuration={5000} onClose={() => setToast(null)}>
        <Alert severity={toast?.error ? 'error' : 'success'} onClose={() => setToast(null)}>
          {toast?.text}
        </Alert>
      </Snackbar>
    </Box>
  );
};

export default WinBack;
