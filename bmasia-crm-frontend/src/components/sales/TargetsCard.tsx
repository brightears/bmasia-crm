import React from 'react';
import { Box, LinearProgress, Typography } from '@mui/material';
import { SalesTotals } from '../../services/salesOverview';
import { deals, entityLabel } from '../../utils/salesView';
import { formatMoney } from '../../theme';
import { SectionCard } from '../ui';
import { useChartColors } from './chartColors';
import DealsLink from './DealsLink';

const Progress: React.FC<{ share: number; label: string }> = ({ share, label }) => (
  <LinearProgress
    variant="determinate"
    value={Math.min(100, share * 100)}
    aria-label={label}
    sx={{ height: 8, borderRadius: 1, my: 0.75, bgcolor: 'action.selected', '& .MuiLinearProgress-bar': { bgcolor: useChartColors().main } }}
  />
);

/** Won so far against the year's new-business targets, per billing entity and currency. */
const TargetsCard: React.FC<{ targets: SalesTotals['targets']; year: number }> = ({ targets, year }) => {
  if (targets.status === 'hidden') return null;
  return (
    <SectionCard title={`Targets ${year}`} subtitle="New business won against the target">
      {targets.status === 'none' && <Typography color="text.secondary">No sales target is set for {year}.</Typography>}
      {targets.status === 'not_split' && (
        <Typography color="text.secondary">
          Targets are kept for each billing entity, not for each product. Choose “All new business” to see them.
        </Typography>
      )}
      <Box sx={{ display: 'grid', gap: 2.5 }}>
        {targets.rows.map((row) => {
          const target = Number(row.target_value);
          const won = Number(row.won.values.find((v) => v.currency === row.currency)?.total ?? 0);
          const name = entityLabel(row.entity);
          return (
            <Box key={`${row.entity}-${row.currency}`}>
              <Typography sx={{ fontWeight: 600 }}>{name}</Typography>
              {target > 0 && (
                <>
                  <Progress share={won / target} label={`${name}: ${Math.round((won / target) * 100)}% of the ${row.currency} target`} />
                  <Typography variant="body2" sx={{ fontVariantNumeric: 'tabular-nums' }}>
                    <DealsLink cell={row.won} label={`Won, ${name}`} sx={{ fontWeight: 600 }}>{formatMoney(Math.round(won), row.currency)}</DealsLink>
                    {' '}of {formatMoney(Math.round(target), row.currency)} ({Math.round((won / target) * 100)}%)
                  </Typography>
                </>
              )}
              {row.target_deals > 0 && (
                <Typography variant="body2">
                  <DealsLink cell={row.won} label={`Won, ${name}`} /> of {deals(row.target_deals)}
                </Typography>
              )}
              {row.months_set < 12 && (
                <Typography variant="body2" color="text.secondary">A target is set for {row.months_set} of 12 months.</Typography>
              )}
            </Box>
          );
        })}
      </Box>
    </SectionCard>
  );
};

export default TargetsCard;
