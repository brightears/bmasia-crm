import React from 'react';
import { Box, Table, TableBody, TableCell, TableContainer, TableHead, TableRow, Typography } from '@mui/material';
import { Cell, Line } from '../../services/salesOverview';
import { LINE_LABELS, moneyOf } from '../../utils/salesView';
import DealsLink from './DealsLink';

const wide = { display: { xs: 'none', md: 'table-cell' } };
const notOnPhone = { display: { xs: 'none', sm: 'table-cell' } }; // the Lost card above has the total

const Figure: React.FC<{ cell: Cell; label: string }> = ({ cell, label }) => (
  <>
    <DealsLink cell={cell} label={label} sx={{ fontWeight: 600 }} />
    {moneyOf(cell).map((line) => (
      <Typography key={line} variant="body2" color="text.secondary" sx={{ whiteSpace: 'nowrap', fontVariantNumeric: 'tabular-nums' }}>
        {line}
      </Typography>
    ))}
  </>
);

const Rows: React.FC<{ lines: Line[]; year: number }> = ({ lines, year }) => (
  <>
    {lines.map((line) => {
      const name = LINE_LABELS[line.key] ?? line.key;
      return (
        <TableRow key={line.key} sx={{ '& td, & th': { verticalAlign: 'top' } }}>
          <TableCell component="th" scope="row" sx={{ fontWeight: 500 }}>{name}</TableCell>
          <TableCell align="right"><Figure cell={line.open} label={`Open, ${name}`} /></TableCell>
          {line.won_month && (
            <TableCell align="right" sx={wide}><Figure cell={line.won_month} label={`Won this month, ${name}`} /></TableCell>
          )}
          <TableCell align="right"><Figure cell={line.won} label={`Won in ${year}, ${name}`} /></TableCell>
          <TableCell align="right" sx={wide}>{line.won.zones.toLocaleString('en-US')}</TableCell>
          <TableCell align="right" sx={notOnPhone}><Figure cell={line.lost} label={`Lost in ${year}, ${name}`} /></TableCell>
        </TableRow>
      );
    })}
  </>
);

interface LinesTableProps {
  lines: Line[];
  separate: Line[];
  year: number;
}

/** The four views, then deals that are in none of them; every deal is in one row, so the rows add up to the totals. */
const LinesTable: React.FC<LinesTableProps> = ({ lines, separate, year }) => {
  const byMonth = !!lines[0]?.won_month;
  return (
    <TableContainer>
      <Table size="small" aria-label="Deals by view">
        <TableHead>
          <TableRow>
            <TableCell>View</TableCell>
            <TableCell align="right">Open</TableCell>
            {byMonth && <TableCell align="right" sx={wide}>Won this month</TableCell>}
            <TableCell align="right">Won {year}</TableCell>
            <TableCell align="right" sx={wide}>Zones won</TableCell>
            <TableCell align="right" sx={notOnPhone}>Lost {year}</TableCell>
          </TableRow>
        </TableHead>
        <TableBody>
          <Rows lines={lines} year={year} />
          <TableRow>
            <TableCell colSpan={byMonth ? 6 : 5} sx={{ bgcolor: 'action.hover' }}>
              <Box component="span" sx={{ fontWeight: 600 }}>Counted apart.</Box>{' '}
              <Typography component="span" variant="body2" color="text.secondary">
                Renewals and prospecting leads are in none of the totals above or in the charts below.
              </Typography>
            </TableCell>
          </TableRow>
          <Rows lines={separate} year={year} />
        </TableBody>
      </Table>
    </TableContainer>
  );
};

export default LinesTable;
