import React, { useCallback, useEffect, useState } from 'react';
import { Alert, Box, Button, Chip, CircularProgress, Link, Paper, Typography } from '@mui/material';
import { BoltOutlined, LockOutlined, UndoOutlined } from '@mui/icons-material';
import { EmptyState } from '../../components/ui';
import reviewApi, { ChangeProposal, ReviewApiError } from '../../services/reviewApi';
import ChangePreview from './ChangePreview';
import EvidenceBlock from './EvidenceBlock';
import PlainText from './PlainText';
import { recordLink } from './ProposalCard';
import ReasonDialog from './ReasonDialog';
import { STATUS_LABEL, STATUS_TONE, UNDO_REASONS, formatDateTime, kindLabel, undoEffect } from './reviewModel';

const PAGE = 25;

interface AutoAppliedProps {
  /** Why this account may not undo, or null. */
  readOnly: string | null;
  /** Whether agents' changes are applied automatically right now; undo works either way. */
  switchedOn: boolean;
  /** Suggestions as a whole are switched off, so there is no Open tab to point to. */
  proposalsOff?: boolean;
}

/** What agents changed without a person: the change, what it rests on, and a way to take it back. */
const AutoApplied: React.FC<AutoAppliedProps> = ({ readOnly, switchedOn, proposalsOff = false }) => {
  const [rows, setRows] = useState<ChangeProposal[]>([]);
  const [count, setCount] = useState(0);
  const [page, setPage] = useState(1);
  const [load, setLoad] = useState<'loading' | 'ready' | 'error'>('loading');
  const [undoing, setUndoing] = useState<ChangeProposal | null>(null);
  const [busy, setBusy] = useState(false);
  const [notices, setNotices] = useState<Record<string, string>>({});

  const read = useCallback(async (next: number) => {
    setLoad('loading');
    try {
      const data = await reviewApi.listAutoApplied(next, PAGE);
      setRows((have) => {
        if (next === 1) return data.results;
        const ids = new Set(have.map((r) => r.id));
        return [...have, ...data.results.filter((r) => !ids.has(r.id))];
      });
      setCount(data.count);
      setPage(next);
      setLoad('ready');
    } catch {
      setLoad('error');
    }
  }, []);

  useEffect(() => {
    read(1);
  }, [read]);

  const undo = async (p: ChangeProposal, note: string) => {
    if (busy) return;
    setBusy(true);
    const replace = (fresh: ChangeProposal) => setRows((all) => all.map((r) => (r.id === fresh.id ? fresh : r)));
    try {
      replace(await reviewApi.undo(p.id, p.seen_version, note));
      setNotices((n) => ({ ...n, [p.id]: '' }));
    } catch (e) {
      const text =
        e instanceof ReviewApiError && !e.noAnswer
          ? e.detail
          : 'No answer from the server. The change was read again; check whether it was undone.';
      setNotices((n) => ({ ...n, [p.id]: text }));
      try {
        replace(await reviewApi.get(p.id));
      } catch {
        // The notice already says what happened; the card keeps what was last read.
      }
    } finally {
      setBusy(false);
      setUndoing(null);
    }
  };

  return (
    <Box data-testid="auto-applied">
      <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
        Changes agents made without waiting for a person, newest first.{' '}
        {switchedOn
          ? 'These always wait for a person: amounts; the address, phone, email and billing details of a company; replacing the name, email or phone numbers of a contact; filling in an empty one when the contact is the primary or billing contact, a decision maker, or receives contracts, quotes, renewals, invoices or payment emails; the email of a contact in an email sequence; closing, reopening or moving back a deal; and emptying a field. Contracts, quotes and invoices cannot be changed this way at all.'
          : proposalsOff
            ? 'Suggestions are switched off now, so no new ones arrive. Earlier automatic changes can still be undone.'
            : 'Automatic changes are switched off now, so new suggestions wait in the Open tab. Earlier ones can still be undone.'}
      </Typography>
      {readOnly && (
        <Typography
          variant="body2"
          color="text.secondary"
          sx={{ mb: 2, display: 'flex', alignItems: 'center', gap: 0.75 }}
          data-testid="undo-read-only"
        >
          <LockOutlined sx={{ fontSize: 16 }} /> <PlainText value={readOnly} />
        </Typography>
      )}
      {load === 'error' && (
        <Alert
          severity="error"
          sx={{ mb: 2 }}
          action={<Button onClick={() => read(rows.length ? page + 1 : 1)}>Try again</Button>}
        >
          The changes could not be loaded. Check your connection and try again.
        </Alert>
      )}
      {load === 'loading' && !rows.length && (
        <Box sx={{ display: 'flex', justifyContent: 'center', py: 6 }} aria-busy="true">
          <CircularProgress aria-label="Loading changes" />
        </Box>
      )}
      {load === 'ready' && !rows.length && (
        <Paper variant="outlined">
          <EmptyState
            icon={<BoltOutlined />}
            title="Nothing was applied automatically"
            description="When an agent changes something without a person, it is listed here with its evidence."
          />
        </Paper>
      )}
      <Box sx={{ display: 'grid', gap: 1.5 }}>
        {rows.map((p) => {
          const link = recordLink(p);
          return (
            <Paper
              key={p.id}
              variant="outlined"
              role="article"
              aria-label={`${kindLabel(p.kind)} for ${p.company_name}`}
              data-proposal-id={p.id}
              sx={{ p: { xs: 1.5, sm: 2 } }}
            >
              <Box
                sx={{
                  display: 'flex',
                  alignItems: 'flex-start',
                  gap: 1,
                  flexWrap: 'wrap',
                }}
              >
                <Box sx={{ flex: '1 1 260px', minWidth: 0 }}>
                  <Box
                    sx={{
                      display: 'flex',
                      alignItems: 'center',
                      gap: 1,
                      flexWrap: 'wrap',
                    }}
                  >
                    <Chip size="small" variant="outlined" label={kindLabel(p.kind)} />
                    <Typography variant="subtitle1" component="h2" sx={{ fontWeight: 600, minWidth: 0 }}>
                      <PlainText value={p.company_name} />
                    </Typography>
                    <Link href={link.href} target="_blank" rel="noopener noreferrer" underline="hover" variant="body2">
                      {link.label}
                    </Link>
                  </Box>
                  <Typography variant="body2" color="text.secondary" component="div" sx={{ mt: 0.5 }}>
                    Applied by the agent <PlainText value={p.proposer_username || 'unknown'} />,{' '}
                    {formatDateTime(p.auto_applied_at)}
                  </Typography>
                </Box>
                <Chip size="small" color={STATUS_TONE[p.status]} label={STATUS_LABEL[p.status] || p.status} />
              </Box>
              <Box
                sx={{
                  display: 'grid',
                  gap: { xs: 2, md: 3 },
                  gridTemplateColumns: {
                    xs: '1fr',
                    md: 'minmax(0, 1.15fr) minmax(0, 1fr)',
                  },
                  mt: 1.5,
                }}
              >
                <Box sx={{ minWidth: 0 }}>
                  <ChangePreview proposal={p} />
                </Box>
                <Box sx={{ minWidth: 0 }}>
                  <EvidenceBlock proposal={p} />
                </Box>
              </Box>
              {p.status === 'undone' && (
                <Typography variant="body2" component="div" sx={{ mt: 1.5 }} data-testid="undone-line">
                  Undone by <PlainText value={p.undone_by_username || 'unknown'} />, {formatDateTime(p.undone_at)}
                  {p.undo_note ? (
                    <>
                      . Reason: <PlainText value={p.undo_note} />
                    </>
                  ) : null}
                </Typography>
              )}
              {notices[p.id] && (
                <Alert severity="warning" role="alert" sx={{ mt: 1.5 }}>
                  <PlainText value={notices[p.id]} />
                </Alert>
              )}
              {p.status === 'auto_applied' && !readOnly && (
                <Button
                  variant="outlined"
                  startIcon={<UndoOutlined />}
                  sx={{ mt: 2 }}
                  disabled={busy}
                  onClick={() => setUndoing(p)}
                >
                  Undo
                </Button>
              )}
            </Paper>
          );
        })}
      </Box>
      {rows.length > 0 && rows.length < count && (
        <Box sx={{ textAlign: 'center', mt: 2 }}>
          <Button onClick={() => read(page + 1)} disabled={load === 'loading'}>
            {load === 'loading' ? 'Loading…' : 'Load more'}
          </Button>
        </Box>
      )}
      <ReasonDialog
        open={Boolean(undoing)}
        title="Undo this change"
        intro={undoing ? undoEffect(undoing) : undefined}
        label="Reason"
        confirmLabel="Undo"
        quickPicks={UNDO_REASONS}
        busy={busy}
        onClose={() => setUndoing(null)}
        onConfirm={(note) => undoing && undo(undoing, note)}
      />
    </Box>
  );
};

export default AutoApplied;
