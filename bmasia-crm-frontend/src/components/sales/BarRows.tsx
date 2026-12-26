import React from 'react';
import { Box, Typography } from '@mui/material';
import { Cell } from '../../services/salesOverview';
import { deals, moneyOf } from '../../utils/salesView';
import { useChartColors } from './chartColors';
import DealsLink from './DealsLink';

export interface BarRow {
  key: string;
  label: string;
  cell: Cell;
}

/** Deals per row as bars, with the count and amounts written beside them. */
const BarRows: React.FC<{ rows: BarRow[]; context: string }> = ({ rows, context }) => {
  const color = useChartColors().main;
  const max = Math.max(1, ...rows.map((r) => r.cell.count));
  return (
    <Box component="ul" sx={{ listStyle: 'none', m: 0, p: 0, display: 'grid', gap: 1.75 }}>
      {rows.map((row) => (
        <Box component="li" key={row.key}>
          <Box sx={{ display: 'flex', justifyContent: 'space-between', gap: 2, mb: 0.5 }}>
            <Typography variant="body2">{row.label}</Typography>
            <Typography variant="body2" sx={{ fontWeight: 600, whiteSpace: 'nowrap' }}>
              <DealsLink cell={row.cell} label={`${context}, ${row.label}`}>{deals(row.cell.count)}</DealsLink>
            </Typography>
          </Box>
          <Box
            aria-hidden
            sx={{
              height: 8, minWidth: row.cell.count ? 4 : 0, width: `${(row.cell.count / max) * 100}%`,
              bgcolor: color, borderRadius: '0 4px 4px 0',
            }}
          />
          {row.cell.values.length > 0 && (
            <Typography variant="caption" color="text.secondary" sx={{ fontVariantNumeric: 'tabular-nums' }}>
              {moneyOf(row.cell).join(' and ')}
            </Typography>
          )}
        </Box>
      ))}
    </Box>
  );
};

export default BarRows;
