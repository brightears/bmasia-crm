import { Theme, useTheme } from '@mui/material';
import { status } from '../../theme';

/**
 * Chart fills, checked against the card background in each mode (3:1 or better). One amber for the
 * figures themselves and a grey for last year, which is there to compare with.
 */
const COLORS = {
  light: { main: '#B5721A', context: '#7E8A96' },
  dark: { main: '#C98322', context: '#6B7885' },
};

export const useChartColors = () => COLORS[useTheme().palette.mode];

/** Red for "late", light enough to read on the dark card. */
export const lateText = (theme: Theme) => (theme.palette.mode === 'dark' ? '#F59A8F' : status.error.text);
