import React from 'react';
import { Box } from '@mui/material';
import { alpha } from '@mui/material/styles';
import { product } from '../../theme';

type ProductKey = 'beatbreeze' | 'soundtrack' | 'mixed' | string | null | undefined;

const LABELS: Record<string, string> = {
  beatbreeze: 'Beat Breeze',
  soundtrack: 'Soundtrack',
};

const Pill: React.FC<{ kind: 'beatbreeze' | 'soundtrack' }> = ({ kind }) => (
  <Box
    component="span"
    sx={{
      display: 'inline-flex',
      alignItems: 'center',
      gap: 0.75,
      height: 22,
      px: 1,
      borderRadius: '6px',
      fontSize: '0.75rem',
      fontWeight: 600,
      whiteSpace: 'nowrap',
      bgcolor: (t) => (t.palette.mode === 'dark' ? alpha(product[kind].solid, 0.16) : product[kind].bg),
      color: (t) => (t.palette.mode === 'dark' ? product[kind].solid : product[kind].fg),
    }}
  >
    <Box component="span" sx={{ width: 6, height: 6, borderRadius: '50%', bgcolor: 'currentColor' }} />
    {LABELS[kind]}
  </Box>
);

/** The customer is looking at both products: a known answer, so it gets a pill (outlined, no product colour). */
const Undecided: React.FC = () => (
  <Box
    component="span"
    sx={{
      display: 'inline-flex', alignItems: 'center', height: 22, px: 1, borderRadius: '6px', border: 1,
      borderColor: 'divider', fontSize: '0.75rem', fontWeight: 600, whiteSpace: 'nowrap', color: 'text.secondary',
    }}
  >
    Undecided
  </Box>
);

/** Shows which BMAsia product a customer uses, in that product's colour. Renders nothing when it is not set. */
const ProductChip: React.FC<{ value: ProductKey }> = ({ value }) => {
  if (value === 'beatbreeze' || value === 'soundtrack') return <Pill kind={value} />;
  if (value === 'undecided') return <Undecided />;
  if (value === 'mixed') {
    return (
      <Box component="span" sx={{ display: 'inline-flex', gap: 0.5, flexWrap: 'wrap' }}>
        <Pill kind="soundtrack" />
        <Pill kind="beatbreeze" />
      </Box>
    );
  }
  return null;
};

export default ProductChip;
