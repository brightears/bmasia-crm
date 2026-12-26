import React from 'react';
import { Link, SxProps, Theme } from '@mui/material';
import { Link as RouterLink, useLocation } from 'react-router-dom';
import { Cell } from '../../services/salesOverview';
import { dealsPath, deals } from '../../utils/salesView';

interface DealsLinkProps {
  cell: Cell;
  /** What the figure is, for screen readers ("Won, Beat Breeze Thailand"). */
  label: string;
  /** Shown instead of the number of deals. */
  children?: React.ReactNode;
  sx?: SxProps<Theme>;
}

/**
 * A figure that opens the deals it was counted from. The list is asked for with the same filters the
 * server counted with, so it adds up to the number. Zero, and every figure of an owner's totals, is
 * plain text: there is nothing to open.
 */
const DealsLink: React.FC<DealsLinkProps> = ({ cell, label, children, sx }) => {
  const { search } = useLocation();
  const text = children ?? cell.count.toLocaleString('en-US');
  if (!cell.count || !cell.filters) return <>{text}</>;
  return (
    <Link
      component={RouterLink}
      to={dealsPath(cell.filters)}
      state={{ listSearch: search.replace(/^\?/, '') }}
      underline="hover"
      aria-label={`${label}: ${deals(cell.count)}, show list`}
      sx={{ color: 'inherit', textDecorationColor: 'currentColor', fontVariantNumeric: 'tabular-nums', ...((sx as object) || {}) }}
    >
      {text}
    </Link>
  );
};

export default DealsLink;
