import React, { useCallback, useEffect, useState } from 'react';
import {
  Alert, Box, Button, Chip, InputAdornment, Link, Paper, Skeleton, Snackbar, Tab, Table, TableBody, TableCell, TableContainer,
  TableHead, TablePagination, TableRow, Tabs, TextField, Typography,
} from '@mui/material';
import { GraphicEqOutlined, Search } from '@mui/icons-material';
import { Link as RouterLink } from 'react-router-dom';
import BeatBreezeLinkDialog from '../components/BeatBreezeLinkDialog';
import { ConfirmDialog, EmptyState, PageHeader, SelfSignupChip } from '../components/ui';
import { useCurrentLoad } from '../hooks/useCurrentLoad';
import { useListSearchBox } from '../hooks/useListSearchBox';
import { ROWS_PER_PAGE_OPTIONS, useListState } from '../hooks/useListState';
import { useMissingPage } from '../hooks/useMissingPage';
import {
  BeatBreezeAccount, BeatBreezeChange, BeatBreezeStatus, BeatBreezeView, CrmSide, getBeatBreezeAccounts, getBeatBreezeChanges,
  getBeatBreezeStatus, getOnlyInCrm, NamedRecord, OnlyInCrm, unlinkBeatBreezeAccount,
} from '../services/beatBreeze';
import { formatDate, formatDateTime, visuallyHidden } from '../theme';
import { apiErrorMessage, logApiError } from '../utils/logApiError';

type TabKey = BeatBreezeView | 'changes' | 'only_in_crm';

const TABS: { key: TabKey; label: string; empty: string; about: string }[] = [
  { key: 'signups', label: 'New sign-ups', empty: 'No new sign-ups', about: 'Customers who opened an account online and are not a client here yet.' },
  { key: 'differences', label: 'Differences', empty: 'Both systems agree', about: 'Linked clients whose end date or number of zones is not the same in both systems.' },
  { key: 'unlinked', label: 'Not linked', empty: 'Every account is linked', about: 'Accounts in Beat Breeze that nobody has linked to a client yet.' },
  { key: 'linked', label: 'Linked', empty: 'No account is linked yet', about: 'Accounts in Beat Breeze and the client each one belongs to.' },
  { key: 'changes', label: 'Recent changes', empty: 'Nothing has changed yet', about: 'Sign-ups, zones and plans, as Beat Breeze reported them.' },
  { key: 'only_in_crm', label: 'Only in the CRM', empty: 'Every Beat Breeze client is linked', about: 'Clients with an active Beat Breeze contract here, but no linked account.' },
];

const PLAN: Record<string, string> = {
  contract: 'Contract', trial: 'Free trial', subscription: 'Card subscription', partner: 'Through a partner',
  legacy_trial: 'Free trial', none: 'No plan',
};
const STATE: Record<string, string> = {
  not_live: 'not live yet', pre_opening: 'opening soon', trial: 'on trial', live: 'live', past_due: 'payment overdue',
  ending: 'past its end date', ended: 'ended',
};
const LEVEL = { high: 'error', medium: 'warning', low: 'info' } as const;
const wide = { display: { xs: 'none', md: 'table-cell' } };
// On a phone the parts of a row stand below each other.
const stacked = { display: { xs: 'block', md: 'table-cell' } };
const joined = { ...stacked, borderBottom: { xs: 0, md: 1 }, borderColor: { md: 'divider' }, pb: { xs: 0, md: 2 } };

const CompanyLinks: React.FC<{ companies: NamedRecord[] }> = ({ companies }) => (
  <>
    {companies.map((company, i) => (
      <React.Fragment key={company.id}>
        {i > 0 && ', '}
        <Link component={RouterLink} to={`/companies/${company.id}`} sx={{ fontWeight: 600 }}>{company.name}</Link>
      </React.Fragment>
    ))}
  </>
);

const InTheCrm: React.FC<{ crm: CrmSide | null }> = ({ crm }) => {
  if (!crm) return <Typography variant="body2" color="text.secondary">Not linked</Typography>;
  const { contract, pending } = crm;
  return (
    <Box>
      <CompanyLinks companies={crm.companies} />
      <Typography variant="body2" color="text.secondary">
        {contract
          ? `${contract.number}, ${contract.status.toLowerCase()}, ends ${contract.ends_on ? formatDate(contract.ends_on) : 'without a date'}`
          : 'No Beat Breeze contract'}
        {crm.other_contracts > 0 && ` and ${crm.other_contracts} more`}
        {crm.zones !== null && ` · ${crm.zones} ${crm.zones === 1 ? 'zone' : 'zones'}`}
      </Typography>
      {pending && (
        <Typography variant="body2" color="text.secondary">
          {`Next: ${pending.number}, ${pending.status.toLowerCase()}${pending.ends_on ? `, until ${formatDate(pending.ends_on)}` : ''}`}
        </Typography>
      )}
      {crm.product_unsure && (
        <Typography variant="body2" color="text.secondary">The contract does not say which product it is for.</Typography>
      )}
      {crm.differences.map((row) => (
        <Alert
          key={row.kind}
          severity={LEVEL[row.level]}
          sx={{ mt: 1, py: 0, px: { xs: 1, md: 2 }, '& .MuiAlert-icon': { display: { xs: 'none', md: 'flex' } } }}
        >
          {row.text}
        </Alert>
      ))}
    </Box>
  );
};

/** What Beat Breeze reports about its accounts, next to what the CRM has for the same clients. */
const BeatBreeze: React.FC = () => {
  const [status, setStatus] = useState<BeatBreezeStatus | null>(null);
  const [accounts, setAccounts] = useState<BeatBreezeAccount[]>([]);
  const [changes, setChanges] = useState<BeatBreezeChange[]>([]);
  const [onlyInCrm, setOnlyInCrm] = useState<OnlyInCrm[]>([]);
  const [count, setCount] = useState(0);
  const [shown, setShown] = useState<TabKey | null>(null); // the tab the rows belong to
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');
  const [linking, setLinking] = useState<BeatBreezeAccount | null>(null);
  const [unlinking, setUnlinking] = useState<BeatBreezeAccount | null>(null);

  const list = useListState({ tab: 'signups', q: '', page: 0, size: 25 }, { tab: TABS.map((t) => t.key) });
  const { tab, q, page, size } = list.values;
  const current = TABS.find((t) => t.key === tab) || TABS[0];
  const key = current.key;
  const searchBox = useListSearchBox(String(q), (text) => { list.set('q', text); list.set('page', 0); });
  const showPageBefore = useMissingPage(count, Number(size), (next: number) => list.set('page', next));

  const loadStatus = useCallback(() => {
    getBeatBreezeStatus().then(setStatus).catch((err) => logApiError('Failed to load the Beat Breeze status:', err));
  }, []);
  useEffect(loadStatus, [loadStatus]);

  const load = useCallback(async (isCurrent: () => boolean) => {
    const params = { page: Number(page) + 1, page_size: Number(size) };
    setError('');
    setShown(null);
    try {
      let total = 0;
      if (key === 'changes') {
        const answer = await getBeatBreezeChanges(params);
        if (!isCurrent()) return;
        setChanges(answer.results);
        total = answer.count;
      } else if (key === 'only_in_crm') {
        const answer = await getOnlyInCrm(params);
        if (!isCurrent()) return;
        setOnlyInCrm(answer.results);
        total = answer.count;
      } else {
        const answer = await getBeatBreezeAccounts(key, { ...params, search: String(q) || undefined });
        if (!isCurrent()) return;
        setAccounts(answer.results);
        total = answer.count;
      }
      setCount(total);
      setShown(key);
    } catch (err) {
      if (!isCurrent() || showPageBefore(err, Number(page))) return;
      logApiError('Failed to load the Beat Breeze accounts:', err);
      setError(apiErrorMessage(err, 'The list could not be loaded.'));
    }
  }, [key, q, page, size, showPageBefore]);
  const reload = useCurrentLoad(load);

  const done = (text: string) => {
    setLinking(null);
    setMessage(text);
    reload();
    loadStatus();
  };

  const counts = status?.counts;
  const label = (t: (typeof TABS)[number]) =>
    counts && t.key !== 'changes' ? `${t.label} (${counts[t.key]})` : t.label;
  const withSearch = key !== 'changes' && key !== 'only_in_crm';

  const rows = () => {
    if (error) return <EmptyState title="The list could not be loaded" description={error} action={<Button variant="outlined" onClick={reload}>Try again</Button>} />;
    if (shown !== key) return <Box sx={{ p: 2.5 }} aria-busy="true">{[0, 1, 2, 3].map((i) => <Skeleton key={i} height={56} />)}</Box>;
    if (count === 0) return <EmptyState icon={<GraphicEqOutlined />} title={q && withSearch ? 'No account matches your search' : current.empty} />;
    if (key === 'changes') {
      return (
        <Table aria-label={current.label}>
          <TableHead><TableRow><TableCell>When</TableCell><TableCell>Account</TableCell><TableCell>What changed</TableCell></TableRow></TableHead>
          <TableBody>
            {changes.map((row) => (
              <TableRow key={row.id}>
                <TableCell sx={{ whiteSpace: 'nowrap' }}>{formatDateTime(row.occurred_at)}</TableCell>
                <TableCell>{row.companies.length > 0 ? <CompanyLinks companies={row.companies} /> : row.account.name}</TableCell>
                <TableCell>{row.summary}</TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      );
    }
    if (key === 'only_in_crm') {
      return (
        <Table aria-label={current.label}>
          <TableHead><TableRow><TableCell>Client</TableCell><TableCell>Contract</TableCell><TableCell>Ends</TableCell></TableRow></TableHead>
          <TableBody>
            {onlyInCrm.map((row) => (
              <TableRow key={row.id}>
                <TableCell><CompanyLinks companies={[row]} /></TableCell>
                <TableCell>{row.contract_number}</TableCell>
                <TableCell>{row.ends_on ? formatDate(row.ends_on) : 'No date'}</TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      );
    }
    return (
      <Table aria-label={current.label}>
        <TableHead sx={{ display: { xs: 'none', md: 'table-header-group' } }}>
          <TableRow>
            <TableCell>In Beat Breeze</TableCell>
            <TableCell sx={wide}>Plan</TableCell>
            <TableCell sx={wide}>Zones</TableCell>
            <TableCell>In the CRM</TableCell>
            {status?.can_decide && <TableCell align="right"><Box component="span" sx={visuallyHidden}>Actions</Box></TableCell>}
          </TableRow>
        </TableHead>
        <TableBody>
          {accounts.map((row) => (
            <TableRow key={row.id} sx={{ verticalAlign: 'top' }}>
              <TableCell sx={{ ...joined, maxWidth: { md: 300 }, overflowWrap: 'anywhere' }}>
                <Typography sx={{ fontWeight: 600, fontSize: '0.875rem' }}>{row.name}</Typography>
                <Typography variant="body2" color="text.secondary">
                  {[row.owner_name, row.owner_email, row.country].filter(Boolean).join(' · ')}
                </Typography>
                <Box sx={{ display: 'flex', flexWrap: 'wrap', gap: 1, alignItems: 'center', mt: 0.5 }}>
                  {row.is_self_signup ? <SelfSignupChip /> : <Chip label={row.origin_label} size="small" variant="outlined" />}
                  <Typography variant="body2" color="text.secondary">{formatDate(row.signed_up_at)}</Typography>
                </Box>
              </TableCell>
              <TableCell sx={wide}>
                <Typography variant="body2">{`${PLAN[row.plan] || row.plan}, ${STATE[row.state] || row.state}`}</Typography>
                {row.ends_on && (
                  <Typography variant="body2" color="text.secondary">
                    {`${row.plan === 'subscription' ? 'Paid until' : 'Ends'} ${formatDate(row.ends_on)}`}
                  </Typography>
                )}
                {row.music_stops_on && row.music_stops_on !== row.ends_on && (
                  <Typography variant="body2" color="text.secondary">{`Music stops ${formatDate(row.music_stops_on)}`}</Typography>
                )}
              </TableCell>
              <TableCell sx={wide}>
                <Typography variant="body2">{`${row.zones_set_up} set up`}</Typography>
                {row.zones_allowed !== null && (
                  <Typography variant="body2" color="text.secondary">{`${row.zones_allowed} in the plan`}</Typography>
                )}
              </TableCell>
              <TableCell sx={status?.can_decide ? joined : stacked}><InTheCrm crm={row.crm} /></TableCell>
              {status?.can_decide && (
                <TableCell align="right" sx={{ ...stacked, whiteSpace: 'nowrap' }}>
                  {row.crm
                    ? <Button size="small" onClick={() => setUnlinking(row)} aria-label={`Unlink ${row.name}`}>Unlink</Button>
                    : <Button size="small" variant="outlined" onClick={() => setLinking(row)} aria-label={`Link ${row.name}`}>Link</Button>}
                </TableCell>
              )}
            </TableRow>
          ))}
        </TableBody>
      </Table>
    );
  };

  return (
    <Box>
      <PageHeader
        title="Beat Breeze"
        subtitle="New sign-ups, zones and plans from Beat Breeze, compared with the contracts here. Nothing on this page changes a contract."
        meta={status?.completed_at && !status.stale
          ? <Typography variant="body2" color="text.secondary">{`Last report: ${formatDateTime(status.completed_at)}`}</Typography>
          : undefined}
      />
      {status?.enabled && status.stale && (
        <Alert severity="warning" sx={{ mb: 2 }}>
          {status.completed_at
            ? `Beat Breeze has sent no complete report since ${formatDateTime(status.completed_at)}. What you see may be out of date.`
            : 'Beat Breeze has not sent a complete report yet.'}
        </Alert>
      )}
      <Paper sx={{ overflow: 'hidden' }}>
        <Tabs
          value={key}
          onChange={(_, next) => { list.set('tab', next); list.set('page', 0); }}
          variant="scrollable"
          allowScrollButtonsMobile
          aria-label="Lists"
          sx={{ borderBottom: 1, borderColor: 'divider', px: 1 }}
        >
          {TABS.map((t) => <Tab key={t.key} value={t.key} label={label(t)} />)}
        </Tabs>
        <Box sx={{ display: 'flex', flexWrap: 'wrap', gap: 2, alignItems: 'center', justifyContent: 'space-between', p: 2, borderBottom: 1, borderColor: 'divider' }}>
          <Typography variant="body2" color="text.secondary">{current.about}</Typography>
          {withSearch && (
            <TextField
              size="small"
              placeholder="Search by name"
              value={searchBox.value}
              onChange={(e) => searchBox.onChange(e.target.value)}
              inputProps={{ 'aria-label': 'Search accounts' }}
              InputProps={{ startAdornment: <InputAdornment position="start"><Search fontSize="small" /></InputAdornment> }}
              sx={{ width: { xs: '100%', sm: 280 } }}
            />
          )}
        </Box>
        <TableContainer sx={{ borderRadius: 0 }}>{rows()}</TableContainer>
        {shown === key && count > 0 && (
          <TablePagination
            component="div"
            rowsPerPageOptions={[...ROWS_PER_PAGE_OPTIONS]}
            count={count}
            page={Number(page)}
            rowsPerPage={Number(size)}
            onPageChange={(_, next) => list.set('page', next)}
            onRowsPerPageChange={(e) => { list.set('size', parseInt(e.target.value, 10)); list.set('page', 0); }}
          />
        )}
      </Paper>
      <BeatBreezeLinkDialog account={linking} onClose={() => setLinking(null)} onDone={done} />
      <ConfirmDialog
        open={!!unlinking}
        title={`Unlink “${unlinking?.name || ''}”?`}
        confirmLabel="Unlink"
        onClose={() => setUnlinking(null)}
        onConfirm={async () => {
          if (!unlinking?.crm) return;
          for (const company of unlinking.crm.companies) await unlinkBeatBreezeAccount(unlinking.id, company.id);
          setUnlinking(null);
          done('Unlinked');
        }}
      >
        The client and its contracts stay as they are. The account goes back to “Not linked”, and both systems are no longer compared.
      </ConfirmDialog>
      <Snackbar open={!!message} autoHideDuration={4000} onClose={() => setMessage('')} message={message} />
    </Box>
  );
};

export default BeatBreeze;
