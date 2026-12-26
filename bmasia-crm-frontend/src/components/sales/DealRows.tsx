import React from 'react';
import { Box, Link, Typography } from '@mui/material';
import { Link as RouterLink } from 'react-router-dom';
import { SalesDeal } from '../../services/salesOverview';
import { formatMoney } from '../../theme';
import { zones } from '../../utils/salesView';

export const dealValue = (deal: SalesDeal) => (deal.value === null ? 'No value' : formatMoney(deal.value, deal.currency));

interface DealRowsProps {
  deals: SalesDeal[];
  /** The line under the deal's name. */
  detail: (deal: SalesDeal) => React.ReactNode;
}

/** A short list of deals, each opening its own page. */
const DealRows: React.FC<DealRowsProps> = ({ deals, detail }) => (
  <Box component="ul" sx={{ listStyle: 'none', m: 0, p: 0 }}>
    {deals.map((deal) => (
      <Box
        component="li"
        key={deal.id}
        sx={{ display: 'flex', justifyContent: 'space-between', gap: 2, py: 1.25, borderTop: 1, borderColor: 'divider', '&:first-of-type': { borderTop: 0, pt: 0 } }}
      >
        <Box sx={{ minWidth: 0 }}>
          <Link component={RouterLink} to={`/opportunities/${deal.id}`} underline="hover" sx={{ color: 'text.primary', fontWeight: 600, overflowWrap: 'anywhere' }}>
            {deal.name}
          </Link>
          <Typography variant="body2" color="text.secondary">{deal.company_name}</Typography>
          <Typography variant="body2" color="text.secondary">{detail(deal)}</Typography>
        </Box>
        <Box sx={{ textAlign: 'right', flexShrink: 0 }}>
          <Typography sx={{ fontWeight: 600, whiteSpace: 'nowrap', fontVariantNumeric: 'tabular-nums' }}>{dealValue(deal)}</Typography>
          {deal.zone_count !== null && <Typography variant="body2" color="text.secondary">{zones(deal.zone_count)}</Typography>}
        </Box>
      </Box>
    ))}
  </Box>
);

export default DealRows;
