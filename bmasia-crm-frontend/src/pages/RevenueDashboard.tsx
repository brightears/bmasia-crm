import React, { useCallback, useState } from 'react';
import { logApiError } from '../utils/logApiError';
import {
  Alert, Box, Button, CircularProgress, IconButton, ListItemIcon, ListItemText, Menu, MenuItem, Paper, Skeleton, Snackbar, Table, TableBody, TableCell,
  TableContainer, TableHead, TableRow, Tooltip, Typography,
} from '@mui/material';
import { Theme } from '@mui/material/styles';
import { MoreVert, PlayArrow, Refresh, Settings } from '@mui/icons-material';
import { MonthlyRevenueData } from '../types';
import ApiService from '../services/api';
import { FilterSelect, PageHeader } from '../components/ui';
import { useCurrentLoad } from '../hooks/useCurrentLoad';
import { dark, formatMoney } from '../theme';
import { hideOnPhone, phoneOnly } from '../utils/tableColumns';

const CURRENCIES = ['USD', 'THB'].map((c) => ({ value: c, label: c }));
const ENTITIES = [{ value: 'bmasia_th', label: 'Thailand' }, { value: 'bmasia_hk', label: 'Hong Kong' }];
const KINDS = [
  { key: 'new', label: 'New business' },
  { key: 'renewal', label: 'Renewals' },
  { key: 'addon', label: 'Add-ons' },
  { key: 'churn', label: 'Churned' },
] as const;
const contracts = (n: number) => `${n} ${n === 1 ? 'contract' : 'contracts'}`;

const RevenueDashboard: React.FC = () => {
  const currentYear = new Date().getFullYear();
  const [selectedYear, setSelectedYear] = useState<number>(currentYear);
  const [currency, setCurrency] = useState<string>('THB');
  const [billingEntity, setBillingEntity] = useState<string>('bmasia_th');
  const [loading, setLoading] = useState<boolean>(true);
  const [error, setError] = useState<string>('');
  const [monthlyData, setMonthlyData] = useState<MonthlyRevenueData[]>([]);
  const [snackbar, setSnackbar] = useState<{ open: boolean; message: string; severity: 'success' | 'error' }>({
    open: false,
    message: '',
    severity: 'success',
  });
  const [actionLoading, setActionLoading] = useState<string | null>(null);
  const [menuAnchor, setMenuAnchor] = useState<null | HTMLElement>(null);

  // Generate year options (current year and 3 years back)
  const yearOptions = Array.from({ length: 4 }, (_, i) => currentYear - i);

  // Each company invoices mostly in one currency, so the figures start with that one.
  const changeEntity = (entity: string) => {
    setBillingEntity(entity);
    setCurrency(entity === 'bmasia_th' ? 'THB' : 'USD');
  };

  const load = useCallback(async (isCurrent: () => boolean) => {
    try {
      setLoading(true);
      setError('');

      const response = await ApiService.getRevenueMonthly(selectedYear, currency, billingEntity);
      if (!isCurrent()) return;

      // Transform API response to component format
      const months = response.months || [];
      const monthNames = [
        'January', 'February', 'March', 'April', 'May', 'June',
        'July', 'August', 'September', 'October', 'November', 'December'
      ];

      // Fill in all 12 months with data or zeros
      const transformedData: MonthlyRevenueData[] = monthNames.map((name, index) => {
        const monthNum = index + 1;
        const monthData = months.find((m: any) => m.month === monthNum);

        return {
          month: monthNum,
          month_name: name,
          new: monthData?.new || { count: 0, value: 0 },
          renewal: monthData?.renewal || { count: 0, value: 0 },
          addon: monthData?.addon || { count: 0, value: 0 },
          churn: monthData?.churn || { count: 0, value: 0 },
        };
      });

      setMonthlyData(transformedData);
    } catch (err: any) {
      if (!isCurrent()) return;
      logApiError('Revenue dashboard error:', err);
      setMonthlyData([]);
      setError('The revenue figures could not be loaded. If this is the first time, choose Initialize Finance Module in the menu at the top right.');
    } finally {
      if (isCurrent()) setLoading(false);
    }
  }, [selectedYear, currency, billingEntity]);
  const loadRevenueData = useCurrentLoad(load);

  const handleInitialize = async () => {
    setActionLoading('initialize');
    try {
      const result = await ApiService.initializeRevenueModule();
      setSnackbar({
        open: true,
        message: result.message || 'Finance module initialized successfully',
        severity: 'success',
      });
      loadRevenueData();
    } catch (err: any) {
      setSnackbar({
        open: true,
        message: err.response?.data?.error || 'Failed to initialize finance module',
        severity: 'error',
      });
    } finally {
      setActionLoading(null);
      setMenuAnchor(null);
    }
  };

  const handleClassifyContracts = async () => {
    setActionLoading('classify');
    try {
      const result = await ApiService.classifyContracts(true);
      setSnackbar({
        open: true,
        message: result.message || 'Contracts classified successfully',
        severity: 'success',
      });
      loadRevenueData();
    } catch (err: any) {
      setSnackbar({
        open: true,
        message: err.response?.data?.error || 'Failed to classify contracts',
        severity: 'error',
      });
    } finally {
      setActionLoading(null);
      setMenuAnchor(null);
    }
  };

  const handleGenerateSnapshots = async () => {
    setActionLoading('generate');
    try {
      const result = await ApiService.generateRevenueSnapshots(selectedYear, undefined, true);
      setSnackbar({
        open: true,
        message: result.message || 'Snapshots generated successfully',
        severity: 'success',
      });
      loadRevenueData();
    } catch (err: any) {
      setSnackbar({
        open: true,
        message: err.response?.data?.error || 'Failed to generate snapshots',
        severity: 'error',
      });
    } finally {
      setActionLoading(null);
      setMenuAnchor(null);
    }
  };

  // The current year up to this month, an earlier year in full.
  const counted = selectedYear === currentYear ? monthlyData.slice(0, new Date().getMonth() + 1) : monthlyData;

  // Whole units, with a minus where money was lost. The currency stays on the line of its amount.
  const money = (value: number): string => `${value < 0 ? '-' : ''}${formatMoney(Math.round(Math.abs(value)), currency)}`.replace(' ', '\u00a0');
  const lostMoney = (theme: Theme) => (theme.palette.mode === 'dark' ? dark.errorText : theme.palette.error.main);
  const monthTotal = (month: MonthlyRevenueData): number => month.new.value + month.renewal.value + month.addon.value + month.churn.value;
  const hasData = monthlyData.some((m) => KINDS.some(({ key }) => m[key].count > 0));

  return (
    <Box>
      <PageHeader
        title="Revenue" subtitle="Contract value per month: new business, renewals, add-ons and contracts that ended."
        actions={
          <>
            <Tooltip title="Refresh"><span>
              <IconButton onClick={loadRevenueData} disabled={loading} aria-label="Refresh" sx={{ border: 1, borderColor: 'divider' }}><Refresh fontSize="small" /></IconButton>
            </span></Tooltip>
            <IconButton onClick={(e) => setMenuAnchor(e.currentTarget)} aria-label="More actions" sx={{ border: 1, borderColor: 'divider' }}><MoreVert fontSize="small" /></IconButton>
          </>
        }
      />
      <Menu anchorEl={menuAnchor} open={Boolean(menuAnchor)} onClose={() => setMenuAnchor(null)}>
        <MenuItem onClick={handleInitialize} disabled={actionLoading !== null}>
          <ListItemIcon>{actionLoading === 'initialize' ? <CircularProgress size={20} /> : <Settings fontSize="small" />}</ListItemIcon>
          <ListItemText>Initialize Finance Module</ListItemText>
        </MenuItem>
        <MenuItem onClick={handleClassifyContracts} disabled={actionLoading !== null}>
          <ListItemIcon>{actionLoading === 'classify' ? <CircularProgress size={20} /> : <PlayArrow fontSize="small" />}</ListItemIcon>
          <ListItemText>Classify All Contracts</ListItemText>
        </MenuItem>
        <MenuItem onClick={handleGenerateSnapshots} disabled={actionLoading !== null}>
          <ListItemIcon>{actionLoading === 'generate' ? <CircularProgress size={20} /> : <Refresh fontSize="small" />}</ListItemIcon>
          <ListItemText>Generate {selectedYear} Snapshots</ListItemText>
        </MenuItem>
      </Menu>

      {error && <Alert severity="error" sx={{ mb: 3, flexWrap: { xs: 'wrap', sm: 'nowrap' }, '& .MuiAlert-message': { flex: '1 1 220px' } }} action={<Button color="inherit" size="small" onClick={loadRevenueData}>Try Again</Button>}>{error}</Alert>}
      {!loading && !hasData && !error && (
        <Alert severity="info" sx={{ mb: 3 }}>
          No figures in {currency} for {ENTITIES.find((e) => e.value === billingEntity)?.label} in {selectedYear}. Try the other currency. If both are empty, choose Generate {selectedYear} Snapshots in the menu at the top right.
        </Alert>
      )}

      <Box sx={{ display: 'grid', gap: { xs: 1.5, sm: 2 }, mb: 3, gridTemplateColumns: { xs: 'repeat(2, minmax(0, 1fr))', lg: 'repeat(4, minmax(0, 1fr))' } }}>
        {KINDS.map(({ key, label }) => (
          <Paper key={key} sx={{ p: { xs: 1.5, sm: 2 }, minWidth: 0 }}>
            <Typography variant="body2" color="text.secondary">{label}</Typography>
            <Typography sx={{ fontSize: { xs: '1rem', sm: '1.5rem', lg: '1.25rem', xl: '1.5rem' }, fontWeight: 700, fontVariantNumeric: 'tabular-nums', whiteSpace: 'nowrap' }}>
              {loading ? <Skeleton width="70%" /> : error ? '—' : money(counted.reduce((sum, m) => sum + m[key].value, 0))}
            </Typography>
            <Typography variant="body2" color="text.secondary">
              {loading ? <Skeleton width="40%" /> : error ? 'Not loaded' : `${contracts(counted.reduce((sum, m) => sum + m[key].count, 0))}${selectedYear === currentYear ? ' so far' : ''}`}
            </Typography>
          </Paper>
        ))}
      </Box>

      <Paper sx={{ overflow: 'hidden' }}>
        <Box sx={{ p: 2, display: 'flex', gap: 1.5, flexWrap: 'wrap', borderBottom: 1, borderColor: 'divider' }}>
          <FilterSelect label="Year" value={String(selectedYear)} options={yearOptions.map((y) => ({ value: String(y), label: String(y) }))} onChange={(v) => setSelectedYear(Number(v))} />
          <FilterSelect label="Company" value={billingEntity} options={ENTITIES} onChange={changeEntity} />
          <FilterSelect label="Currency" value={currency} options={CURRENCIES} onChange={setCurrency} />
        </Box>
        <TableContainer sx={{ borderRadius: 0 }}>
          <Table aria-label="Revenue per month">
            <TableHead>
              <TableRow>
                <TableCell>Month</TableCell>
                {KINDS.map(({ key, label }) => <TableCell key={key} align="right" sx={hideOnPhone}>{label}</TableCell>)}
                <TableCell align="right">Total</TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {loading ? [0, 1, 2, 3, 4, 5].map((i) => (
                <TableRow key={i}><TableCell colSpan={6}><Skeleton width={`${85 - i * 6}%`} /></TableCell></TableRow>
              )) : monthlyData.map((month) => (
                <TableRow key={month.month} hover sx={{ '& td, & th': { fontVariantNumeric: 'tabular-nums' } }}>
                  <TableCell component="th" scope="row">
                    <Typography sx={{ fontWeight: 600, fontSize: '0.875rem' }}>{month.month_name}</Typography>
                    {KINDS.filter(({ key }) => month[key].count > 0).map(({ key, label }) => (
                      <Typography key={key} variant="body2" color="text.secondary" sx={phoneOnly}>{label}: {money(month[key].value)} ({month[key].count})</Typography>
                    ))}
                  </TableCell>
                  {KINDS.map(({ key }) => (
                    <TableCell key={key} align="right" sx={hideOnPhone}>
                      {month[key].count === 0 && month[key].value === 0 ? <Box component="span" sx={{ color: 'text.disabled' }}>—</Box> : (
                        <>
                          <Typography variant="body2" sx={{ color: key === 'churn' ? lostMoney : undefined }}>{money(month[key].value)}</Typography>
                          <Typography variant="caption" color="text.secondary">{contracts(month[key].count)}</Typography>
                        </>
                      )}
                    </TableCell>
                  ))}
                  <TableCell align="right" sx={{ fontWeight: 600, whiteSpace: 'nowrap', color: monthTotal(month) < 0 ? lostMoney : undefined }}>{money(monthTotal(month))}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </TableContainer>
      </Paper>

      <Snackbar
        open={snackbar.open}
        autoHideDuration={6000}
        onClose={() => setSnackbar({ ...snackbar, open: false })}
      >
        <Alert
          onClose={() => setSnackbar({ ...snackbar, open: false })}
          severity={snackbar.severity}
          sx={{ width: '100%' }}
        >
          {snackbar.message}
        </Alert>
      </Snackbar>
    </Box>
  );
};

export default RevenueDashboard;
