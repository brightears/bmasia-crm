import React from 'react';
import { Box, Typography } from '@mui/material';
import { SalesTotals } from '../../services/salesOverview';
import { deals } from '../../utils/salesView';
import { SectionCard } from '../ui';
import DealsLink from './DealsLink';

/** How the figures are counted, and what is missing from the records behind them. */
const CountingNotes: React.FC<{ data: SalesTotals }> = ({ data }) => {
  const { undated, duplicates, kind_not_set: noKind, totals, year } = data;
  const notes: React.ReactNode[] = [
    'Open means not won, not lost and not archived. THB, USD and SGD are never added together.',
    'Renewals and prospecting leads are counted apart and are in none of these totals.',
    'Won and lost deals count in the month they closed. The win rate is won deals out of won and lost deals.',
    undated.won.count > 0 && (
      <><DealsLink cell={undated.won} label="Won without a closing date">{deals(undated.won.count)}</DealsLink> won without a closing date, so in no month or year.</>
    ),
    undated.lost.count > 0 && (
      <><DealsLink cell={undated.lost} label="Lost without a closing date">{deals(undated.lost.count)}</DealsLink> lost without a closing date, so in no month or year.</>
    ),
    noKind.count > 0 && (
      <><DealsLink cell={noKind} label="Open, kind not set">{deals(noKind.count)}</DealsLink> open where nobody has said whether it is a new sale, a renewal or a prospecting lead. They are counted as new business.</>
    ),
    totals.won.zones_missing > 0 && `Zones won leaves out ${deals(totals.won.zones_missing)} won in ${year} with no zone count recorded.`,
    duplicates > 0 && `${deals(duplicates)} marked as a duplicate, left out everywhere.`,
  ];
  return (
    <SectionCard title="How these are counted">
      <Box component="ul" sx={{ m: 0, pl: 2.5, display: 'grid', gap: 0.75 }}>
        {notes.filter(Boolean).map((note, i) => (
          <Typography component="li" key={i} variant="body2" color="text.secondary">{note}</Typography>
        ))}
      </Box>
    </SectionCard>
  );
};

export default CountingNotes;
