import React, { useState } from 'react';
import {
  Box, Button, Table, TableBody, TableCell, TableContainer, TableHead, TableRow, ToggleButton, ToggleButtonGroup, Tooltip, Typography,
} from '@mui/material';
import { Link as RouterLink, useLocation } from 'react-router-dom';
import { Cell, SalesTotals } from '../../services/salesOverview';
import { MONTHS, deals, dealsPath, moneyOf, niceMax, zones } from '../../utils/salesView';
import { formatMoney } from '../../theme';
import { SectionCard } from '../ui';
import { useChartColors } from './chartColors';
import DealsLink from './DealsLink';

const HEIGHT = 200;
const compact = new Intl.NumberFormat('en-US', { notation: 'compact', maximumFractionDigits: 1 });

const amount = (cell: Cell, measure: string): number => {
  if (measure === 'deals') return cell.count;
  if (measure === 'zones') return cell.zones;
  return Number(cell.values.find((v) => v.currency === measure)?.total ?? 0);
};

const written = (value: number, measure: string): string =>
  measure === 'deals' ? deals(value) : measure === 'zones' ? zones(value) : formatMoney(Math.round(value), measure);

interface BarProps {
  cell: Cell;
  value: number;
  max: number;
  title: string;
  color: string;
}

/** One bar. The whole column above it takes the pointer, and it opens the month's deals if there is a list to open. */
const Bar: React.FC<BarProps> = ({ cell, value, max, title, color }) => {
  const { search } = useLocation();
  if (!cell.count) return <Box sx={{ flex: '1 1 0', maxWidth: 20 }} />;
  const link = cell.filters
    ? { component: RouterLink, to: dealsPath(cell.filters), state: { listSearch: search.replace(/^\?/, '') }, 'aria-label': `${title}, show list` }
    : { role: 'img', tabIndex: 0, 'aria-label': title };
  return (
    <Tooltip title={title} arrow>
      <Box
        {...link}
        sx={{
          flex: '1 1 0', maxWidth: 20, height: '100%', display: 'flex', alignItems: 'flex-end', borderRadius: '4px 4px 0 0',
          '&:hover > span, &:focus-visible > span': { opacity: 0.8 },
          '&:focus-visible': { outline: 2, outlineColor: 'text.primary', outlineOffset: 1 },
        }}
      >
        <Box
          component="span"
          sx={{ width: '100%', height: `${(value / max) * 100}%`, minHeight: value ? 3 : 0, bgcolor: color, borderRadius: '4px 4px 0 0' }}
        />
      </Box>
    </Tooltip>
  );
};

const LegendKey: React.FC<{ color: string; label: string }> = ({ color, label }) => (
  <Box sx={{ display: 'inline-flex', alignItems: 'center', gap: 0.75 }}>
    <Box sx={{ width: 10, height: 10, borderRadius: '2px', bgcolor: color }} />
    <Typography variant="body2" color="text.secondary">{label}</Typography>
  </Box>
);

/** Deals won per month, this year beside last year, in deals, zones or one currency at a time. */
const MonthChart: React.FC<{ data: SalesTotals }> = ({ data }) => {
  const { months, year } = data;
  const colors = useChartColors();
  const [asTable, setAsTable] = useState(false);
  const [chosen, setMeasure] = useState('deals');
  const cells = months.flatMap((m) => [m.current, m.previous]).filter((c): c is Cell => !!c);
  const currencies = Array.from(new Set(cells.flatMap((c) => c.values.map((v) => v.currency)))).sort();
  const measures = ['deals', 'zones', ...currencies];
  const measure = measures.includes(chosen) ? chosen : 'deals';
  const max = niceMax(Math.max(0, ...cells.map((c) => amount(c, measure))));
  const empty = cells.every((c) => !c.count);

  const label = (month: number, y: number, cell: Cell) => {
    const value = written(amount(cell, measure), measure);
    return `Won in ${MONTHS[month - 1]} ${y}: ${value}${measure === 'deals' ? '' : ` from ${deals(cell.count)}`}`;
  };

  const chart = (
    <>
      <Box sx={{ position: 'relative', height: HEIGHT, ml: 5 }}>
        {[1, 0.5, 0].map((share) => (
          <Box key={share} sx={{ position: 'absolute', left: 0, right: 0, bottom: `${share * 100}%`, borderTop: 1, borderColor: 'divider' }}>
            <Typography
              variant="caption" color="text.secondary"
              sx={{ position: 'absolute', right: '100%', mr: 1, transform: 'translateY(-50%)', fontVariantNumeric: 'tabular-nums' }}
            >
              {compact.format(max * share)}
            </Typography>
          </Box>
        ))}
        <Box sx={{ position: 'relative', height: '100%', display: 'flex' }}>
          {months.map((m) => (
            <Box key={m.month} sx={{ flex: '1 1 0', minWidth: 0, display: 'flex', justifyContent: 'center', alignItems: 'flex-end', gap: '2px', px: '2px' }}>
              <Bar cell={m.previous} value={amount(m.previous, measure)} max={max} title={label(m.month, year - 1, m.previous)} color={colors.context} />
              {m.current ? (
                <Bar cell={m.current} value={amount(m.current, measure)} max={max} title={label(m.month, year, m.current)} color={colors.main} />
              ) : (
                <Box sx={{ flex: '1 1 0', maxWidth: 20 }} />
              )}
            </Box>
          ))}
        </Box>
      </Box>
      <Box sx={{ display: 'flex', ml: 5, mt: 0.75 }}>
        {months.map((m) => (
          <Typography key={m.month} variant="caption" color="text.secondary" sx={{ flex: '1 1 0', textAlign: 'center', minWidth: 0 }}>
            <Box component="span" sx={{ display: { xs: 'none', sm: 'inline' } }}>{MONTHS[m.month - 1]}</Box>
            <Box component="span" sx={{ display: { sm: 'none' } }}>{MONTHS[m.month - 1][0]}</Box>
          </Typography>
        ))}
      </Box>
      <Box sx={{ display: 'flex', gap: 2, mt: 1.5, ml: 5 }}>
        <LegendKey color={colors.context} label={String(year - 1)} />
        <LegendKey color={colors.main} label={String(year)} />
      </Box>
    </>
  );

  const figures = (cell: Cell | null, name: string) => (
    <>
      <TableCell align="right">{cell ? <DealsLink cell={cell} label={name} /> : ''}</TableCell>
      <TableCell align="right">{cell ? cell.zones : ''}</TableCell>
      <TableCell align="right" sx={{ whiteSpace: 'nowrap' }}>{cell && moneyOf(cell).map((l) => <div key={l}>{l}</div>)}</TableCell>
    </>
  );

  const table = (
    <TableContainer>
      <Table size="small" aria-label="Deals won by month">
        <TableHead>
          <TableRow>
            <TableCell>Month</TableCell>
            {[year - 1, year].map((y) => (
              <React.Fragment key={y}>
                <TableCell align="right">{y} deals</TableCell>
                <TableCell align="right">Zones</TableCell>
                <TableCell align="right">Value</TableCell>
              </React.Fragment>
            ))}
          </TableRow>
        </TableHead>
        <TableBody>
          {months.map((m) => (
            <TableRow key={m.month}>
              <TableCell component="th" scope="row">{MONTHS[m.month - 1]}</TableCell>
              {figures(m.previous, `Won in ${MONTHS[m.month - 1]} ${year - 1}`)}
              {figures(m.current, `Won in ${MONTHS[m.month - 1]} ${year}`)}
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </TableContainer>
  );

  return (
    <SectionCard
      title="Won by month"
      subtitle={`${year} beside ${year - 1}, by closing date`}
      action={!empty && <Button size="small" onClick={() => setAsTable(!asTable)}>{asTable ? 'Show chart' : 'Show table'}</Button>}
    >
      {empty ? (
        <Typography color="text.secondary">No won deal has a closing date in {year - 1} or {year}.</Typography>
      ) : asTable ? table : (
        <>
          <ToggleButtonGroup size="small" exclusive value={measure} onChange={(_e, v) => v && setMeasure(v)} aria-label="Measure" sx={{ mb: 3 }}>
            {measures.map((m) => (
              <ToggleButton key={m} value={m}>{m === 'deals' ? 'Deals' : m === 'zones' ? 'Zones' : m}</ToggleButton>
            ))}
          </ToggleButtonGroup>
          {chart}
        </>
      )}
    </SectionCard>
  );
};

export default MonthChart;
