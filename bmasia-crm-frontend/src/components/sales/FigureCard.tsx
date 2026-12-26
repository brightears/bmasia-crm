import React from 'react';
import { Box, Paper, Typography } from '@mui/material';

interface FigureCardProps {
  label: string;
  /** The headline figure, usually a DealsLink. */
  figure: React.ReactNode;
  /** Amounts, one line per currency. */
  lines?: string[];
  /** Comparisons and gaps. */
  notes?: React.ReactNode[];
}

/** One headline figure: a label, a large number, amounts by currency, and what to read it against. */
const FigureCard: React.FC<FigureCardProps> = ({ label, figure, lines = [], notes = [] }) => (
  <Paper sx={{ p: 2.5, minWidth: 0 }}>
    <Typography variant="body2" color="text.secondary" sx={{ fontWeight: 500 }}>{label}</Typography>
    <Typography component="div" sx={{ fontSize: '2rem', fontWeight: 600, lineHeight: 1.25, my: 0.5 }}>{figure}</Typography>
    {lines.map((line) => (
      <Typography key={line} sx={{ fontWeight: 600, fontVariantNumeric: 'tabular-nums' }}>{line}</Typography>
    ))}
    {notes.filter(Boolean).length > 0 && (
      <Box sx={{ mt: 0.75 }}>
        {notes.filter(Boolean).map((note, i) => (
          <Typography key={i} variant="body2" color="text.secondary">{note}</Typography>
        ))}
      </Box>
    )}
  </Paper>
);

export default FigureCard;
