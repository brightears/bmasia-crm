import React, { useState, useCallback } from 'react';
import {
  Box,
  Paper,
  Typography,
  GridLegacy as Grid,
  Card,
  CardContent,
  Alert,
  CircularProgress,
  FormControl,
  InputLabel,
  Select,
  MenuItem,
  SelectChangeEvent,
  ToggleButtonGroup,
  ToggleButton,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  Chip,
  Button,
} from '@mui/material';
import {
  TrendingUp as TrendingUpIcon,
  CheckCircle as CheckCircleIcon,
  AttachMoney as AttachMoneyIcon,
  ShowChart as ShowChartIcon,
  PictureAsPdf as PdfIcon,
} from '@mui/icons-material';
import { useNavigate } from 'react-router-dom';
import { Opportunity, ApiResponse } from '../types';
import ApiService from '../services/api';
import {
  EntityFilter, ServiceFilter, DEFAULT_ENTITY,
  ENTITY_OPTIONS, SERVICE_OPTIONS,
  currencyForEntity, formatCurrency as formatCurrencyFn, getServiceLabel,
} from '../constants/entities';
import { useCurrentLoad } from '../hooks/useCurrentLoad';
import { logApiError } from '../utils/logApiError';
import { parseCalendarDate } from '../utils/calendarDate';

interface PeriodData {
  period: string;
  dealsWon: number;
  totalValue: number;
  avgValue: number;
}

/** The day a deal was closed. Only deals with a closing date are counted here, so the other date is never reached. */
const closedOn = (opp: Opportunity): Date => parseCalendarDate(opp.actual_close_date) ?? new Date(opp.updated_at);

const SalesPerformance: React.FC = () => {
  const navigate = useNavigate();
  const [wonOpportunities, setWonOpportunities] = useState<Opportunity[]>([]);
  const [lostOpportunities, setLostOpportunities] = useState<Opportunity[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [selectedYear, setSelectedYear] = useState<number>(new Date().getFullYear());
  const [periodType, setPeriodType] = useState<'monthly' | 'quarterly'>('monthly');
  const [entityFilter, setEntityFilter] = useState<EntityFilter>(DEFAULT_ENTITY);
  const [serviceFilter, setServiceFilter] = useState<ServiceFilter>('all');
  const [exporting, setExporting] = useState(false);

  // Generate year options (current year and previous 2 years)
  const currentYear = new Date().getFullYear();
  const yearOptions = [currentYear, currentYear - 1, currentYear - 2];

  const load = useCallback(async (isCurrent: () => boolean) => {
    try {
      setLoading(true);
      setError('');

      const baseParams: any = {
        page_size: 1000,
        is_active: true,
        is_duplicate: false,
        company__billing_entity: entityFilter,
      };

      if (serviceFilter !== 'all') {
        baseParams.service_type = serviceFilter;
      }

      // New business closed in the year, in the entity's currency: the page adds everything into one total.
      const counts = (opp: Opportunity) =>
        opp.deal_kind !== 'renewal' && opp.deal_kind !== 'prospecting'
        && !!opp.actual_close_date?.startsWith(`${selectedYear}-`)
        && (opp.effective_currency ?? currencyForEntity(entityFilter)) === currencyForEntity(entityFilter);

      // Load Won opportunities
      const wonResponse: ApiResponse<Opportunity> = await ApiService.getOpportunities({
        ...baseParams,
        stage: 'Won',
        page_size: 1000,
      });

      if (!isCurrent()) return;

      // Load Lost opportunities for win rate calculation
      const lostResponse: ApiResponse<Opportunity> = await ApiService.getOpportunities({
        ...baseParams,
        stage: 'Lost',
        page_size: 1000,
      });

      if (!isCurrent()) return;
      setWonOpportunities(wonResponse.results.filter(counts));
      setLostOpportunities(lostResponse.results.filter(counts));
    } catch (err: any) {
      if (!isCurrent()) return;
      setWonOpportunities([]);
      setLostOpportunities([]);
      setError('Failed to load sales performance data');
      logApiError('Sales performance error:', err);
    } finally {
      if (isCurrent()) setLoading(false);
    }
  }, [selectedYear, entityFilter, serviceFilter]);
  const loadData = useCurrentLoad(load);

  const handleYearChange = useCallback((event: SelectChangeEvent<number>) => {
    setSelectedYear(event.target.value as number);
  }, []);

  const handlePeriodTypeChange = useCallback((_: React.MouseEvent<HTMLElement>, newValue: 'monthly' | 'quarterly' | null) => {
    if (newValue !== null) {
      setPeriodType(newValue);
    }
  }, []);

  const handleEntityChange = useCallback((event: SelectChangeEvent<EntityFilter>) => {
    setEntityFilter(event.target.value as EntityFilter);
  }, []);

  const handleServiceChange = useCallback((event: SelectChangeEvent<ServiceFilter>) => {
    setServiceFilter(event.target.value as ServiceFilter);
  }, []);

  const handleExportPDF = async () => {
    setExporting(true);
    try {
      const token = localStorage.getItem('bmasia_access_token') || sessionStorage.getItem('bmasia_access_token');
      const baseUrl = process.env.REACT_APP_API_URL || '';
      const params = new URLSearchParams();

      params.append('year', selectedYear.toString());
      params.append('period_type', periodType);
      params.append('entity', entityFilter);
      if (serviceFilter !== 'all') params.append('service_type', serviceFilter);

      const response = await fetch(
        `${baseUrl}/api/v1/opportunities/export/sales-performance-pdf/?${params.toString()}`,
        { headers: { 'Authorization': `Bearer ${token}` } }
      );

      if (!response.ok) throw new Error('Export failed');

      const blob = await response.blob();
      const url = window.URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `Sales_Performance_${selectedYear}.pdf`;
      document.body.appendChild(a);
      a.click();
      window.URL.revokeObjectURL(url);
      document.body.removeChild(a);
    } catch (err) {
      logApiError('Export error:', err);
      setError('Failed to export PDF');
    } finally {
      setExporting(false);
    }
  };

  // Calculate KPIs. The API sends amounts as text ("18500.00"): convert before adding.
  const totalWonValue = wonOpportunities.reduce((sum, opp) => sum + Number(opp.expected_value || 0), 0);
  const dealsWon = wonOpportunities.length;
  const avgDealSize = dealsWon > 0 ? totalWonValue / dealsWon : 0;
  const totalDeals = wonOpportunities.length + lostOpportunities.length;
  const winRate = totalDeals > 0 ? (wonOpportunities.length / totalDeals) * 100 : 0;


  // Get month/quarter from opportunity date
  const getOpportunityPeriod = (opp: Opportunity): string => {
    const date = closedOn(opp);
    const month = date.getMonth(); // 0-11

    if (periodType === 'monthly') {
      return new Date(date.getFullYear(), month, 1).toLocaleDateString('en-US', { month: 'short' });
    } else {
      const quarter = Math.floor(month / 3) + 1;
      return `Q${quarter}`;
    }
  };

  // Group opportunities by period
  const getPeriodBreakdown = (): PeriodData[] => {
    const periodMap = new Map<string, Opportunity[]>();

    // Initialize all periods
    if (periodType === 'monthly') {
      const months = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
      months.forEach(month => periodMap.set(month, []));
    } else {
      ['Q1', 'Q2', 'Q3', 'Q4'].forEach(quarter => periodMap.set(quarter, []));
    }

    // Group opportunities
    wonOpportunities.forEach(opp => {
      const period = getOpportunityPeriod(opp);
      const existing = periodMap.get(period) || [];
      periodMap.set(period, [...existing, opp]);
    });

    // Calculate totals for each period
    const periodData: PeriodData[] = [];
    periodMap.forEach((opps, period) => {
      const totalValue = opps.reduce((sum, opp) => sum + Number(opp.expected_value || 0), 0);
      const dealsWon = opps.length;
      const avgValue = dealsWon > 0 ? totalValue / dealsWon : 0;

      periodData.push({
        period,
        dealsWon,
        totalValue,
        avgValue,
      });
    });

    return periodData;
  };

  // Get top 5 won deals
  const getTopDeals = (): Opportunity[] => {
    return [...wonOpportunities]
      .sort((a, b) => Number(b.expected_value || 0) - Number(a.expected_value || 0))
      .slice(0, 5);
  };

  const periodBreakdown = getPeriodBreakdown();
  const topDeals = getTopDeals();

  // Calculate totals
  const totals = periodBreakdown.reduce(
    (acc, period) => ({
      dealsWon: acc.dealsWon + period.dealsWon,
      totalValue: acc.totalValue + period.totalValue,
      avgValue: 0, // Will be calculated after
    }),
    { dealsWon: 0, totalValue: 0, avgValue: 0 }
  );
  totals.avgValue = totals.dealsWon > 0 ? totals.totalValue / totals.dealsWon : 0;

  // Shared filter controls
  const renderFilters = () => (
    <Box sx={{ display: 'flex', gap: 2, alignItems: 'center' }}>
      <Button
        variant="outlined"
        size="small"
        startIcon={exporting ? <CircularProgress size={16} /> : <PdfIcon />}
        onClick={handleExportPDF}
        disabled={exporting || loading || wonOpportunities.length === 0}
        sx={{ whiteSpace: 'nowrap' }}
      >
        PDF
      </Button>
      <ToggleButtonGroup
        value={periodType}
        exclusive
        onChange={handlePeriodTypeChange}
        size="small"
      >
        <ToggleButton value="monthly" sx={{ whiteSpace: 'nowrap' }}>
          Monthly
        </ToggleButton>
        <ToggleButton value="quarterly" sx={{ whiteSpace: 'nowrap' }}>
          Quarterly
        </ToggleButton>
      </ToggleButtonGroup>
      <FormControl size="small" sx={{ minWidth: 180 }}>
        <InputLabel>Entity</InputLabel>
        <Select value={entityFilter} onChange={handleEntityChange} label="Entity">
          {ENTITY_OPTIONS.map((opt) => (
            <MenuItem key={opt.value} value={opt.value}>{opt.label}</MenuItem>
          ))}
        </Select>
      </FormControl>
      <FormControl size="small" sx={{ minWidth: 150 }}>
        <InputLabel>Service</InputLabel>
        <Select value={serviceFilter} onChange={handleServiceChange} label="Service">
          {SERVICE_OPTIONS.map((opt) => (
            <MenuItem key={opt.value} value={opt.value}>{opt.label}</MenuItem>
          ))}
        </Select>
      </FormControl>
      <FormControl size="small" sx={{ minWidth: 100 }}>
        <InputLabel>Year</InputLabel>
        <Select value={selectedYear} onChange={handleYearChange} label="Year">
          {yearOptions.map(year => (
            <MenuItem key={year} value={year}>
              {year}
            </MenuItem>
          ))}
        </Select>
      </FormControl>
    </Box>
  );

  if (loading) {
    return (
      <Box>
        <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', mb: 3 }}>
          <Typography variant="h4" component="h1">
            Sales Performance
          </Typography>
          {renderFilters()}
        </Box>
        <Box sx={{ display: 'flex', justifyContent: 'center', alignItems: 'center', minHeight: '400px' }}>
          <CircularProgress />
        </Box>
      </Box>
    );
  }

  if (error) {
    return (
      <Box>
        <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', mb: 3 }}>
          <Typography variant="h4" component="h1">
            Sales Performance
          </Typography>
          {renderFilters()}
        </Box>
        <Alert severity="error" action={<Button color="inherit" size="small" onClick={loadData}>Try again</Button>}>{error}</Alert>
      </Box>
    );
  }

  if (wonOpportunities.length === 0) {
    return (
      <Box>
        <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', mb: 3 }}>
          <Typography variant="h4" component="h1">
            Sales Performance
          </Typography>
          {renderFilters()}
        </Box>
        <Alert severity="info">No won deals with a closing date in {selectedYear} ({entityFilter})</Alert>
      </Box>
    );
  }

  return (
    <Box>
      {/* Header */}
      <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', mb: 3 }}>
        <Typography variant="h4" component="h1">
          Sales Performance
        </Typography>
        {renderFilters()}
      </Box>

      <Typography variant="body2" color="text.secondary" sx={{ mb: 3 }}>
        New business closed in {selectedYear} with a closing date, in {currencyForEntity(entityFilter)}. Renewals,
        prospecting leads and duplicates are left out.
      </Typography>

      {/* KPI Cards */}
      <Grid container spacing={3} sx={{ mb: 4 }}>
        <Grid item xs={12} sm={6} md={3}>
          <Card sx={{ bgcolor: 'success.light', color: 'success.contrastText' }}>
            <CardContent>
              <Box sx={{ display: 'flex', alignItems: 'center', mb: 1 }}>
                <TrendingUpIcon sx={{ mr: 1, fontSize: 32 }} />
                <Typography variant="h5" component="div">
                  {formatCurrencyFn(totalWonValue, entityFilter)}
                </Typography>
              </Box>
              <Typography variant="body2">Total Won Value</Typography>
            </CardContent>
          </Card>
        </Grid>

        <Grid item xs={12} sm={6} md={3}>
          <Card sx={{ bgcolor: 'info.light', color: 'info.contrastText' }}>
            <CardContent>
              <Box sx={{ display: 'flex', alignItems: 'center', mb: 1 }}>
                <CheckCircleIcon sx={{ mr: 1, fontSize: 32 }} />
                <Typography variant="h5" component="div">
                  {dealsWon}
                </Typography>
              </Box>
              <Typography variant="body2">Deals Won</Typography>
            </CardContent>
          </Card>
        </Grid>

        <Grid item xs={12} sm={6} md={3}>
          <Card sx={{ bgcolor: 'warning.light', color: 'warning.contrastText' }}>
            <CardContent>
              <Box sx={{ display: 'flex', alignItems: 'center', mb: 1 }}>
                <AttachMoneyIcon sx={{ mr: 1, fontSize: 32 }} />
                <Typography variant="h5" component="div">
                  {formatCurrencyFn(avgDealSize, entityFilter)}
                </Typography>
              </Box>
              <Typography variant="body2">Average Deal Size</Typography>
            </CardContent>
          </Card>
        </Grid>

        <Grid item xs={12} sm={6} md={3}>
          <Card sx={{ bgcolor: 'secondary.light', color: 'secondary.contrastText' }}>
            <CardContent>
              <Box sx={{ display: 'flex', alignItems: 'center', mb: 1 }}>
                <ShowChartIcon sx={{ mr: 1, fontSize: 32 }} />
                <Typography variant="h5" component="div">
                  {winRate.toFixed(1)}%
                </Typography>
              </Box>
              <Typography variant="body2">Win Rate</Typography>
            </CardContent>
          </Card>
        </Grid>
      </Grid>

      {/* Main Content */}
      <Grid container spacing={3}>
        {/* Period Breakdown Table */}
        <Grid item xs={12} md={8}>
          <Paper sx={{ p: 3 }}>
            <Typography variant="h6" sx={{ mb: 2 }}>
              {periodType === 'monthly' ? 'Monthly' : 'Quarterly'} Breakdown
            </Typography>
            <TableContainer>
              <Table size="small">
                <TableHead>
                  <TableRow>
                    <TableCell>
                      <strong>Period</strong>
                    </TableCell>
                    <TableCell align="right">
                      <strong>Deals Won</strong>
                    </TableCell>
                    <TableCell align="right">
                      <strong>Total Value</strong>
                    </TableCell>
                    <TableCell align="right">
                      <strong>Avg Value</strong>
                    </TableCell>
                  </TableRow>
                </TableHead>
                <TableBody>
                  {periodBreakdown.map((period) => (
                    <TableRow key={period.period} hover>
                      <TableCell>{period.period}</TableCell>
                      <TableCell align="right">{period.dealsWon}</TableCell>
                      <TableCell align="right">{formatCurrencyFn(period.totalValue, entityFilter)}</TableCell>
                      <TableCell align="right">{formatCurrencyFn(period.avgValue, entityFilter)}</TableCell>
                    </TableRow>
                  ))}
                  <TableRow sx={{ bgcolor: 'grey.100' }}>
                    <TableCell>
                      <strong>Total</strong>
                    </TableCell>
                    <TableCell align="right">
                      <strong>{totals.dealsWon}</strong>
                    </TableCell>
                    <TableCell align="right">
                      <strong>{formatCurrencyFn(totals.totalValue, entityFilter)}</strong>
                    </TableCell>
                    <TableCell align="right">
                      <strong>{formatCurrencyFn(totals.avgValue, entityFilter)}</strong>
                    </TableCell>
                  </TableRow>
                </TableBody>
              </Table>
            </TableContainer>
          </Paper>
        </Grid>

        {/* Top Won Deals */}
        <Grid item xs={12} md={4}>
          <Paper sx={{ p: 3 }}>
            <Typography variant="h6" sx={{ mb: 2 }}>
              Top Won Deals
            </Typography>
            {topDeals.length === 0 ? (
              <Typography variant="body2" color="text.secondary">
                No deals to display
              </Typography>
            ) : (
              <Box sx={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
                {topDeals.map((deal) => (
                  <Card
                    key={deal.id}
                    sx={{
                      cursor: 'pointer',
                      transition: 'all 0.2s',
                      '&:hover': {
                        boxShadow: 3,
                        transform: 'translateY(-2px)',
                      },
                    }}
                    onClick={() => navigate(`/opportunities/${deal.id}`)}
                  >
                    <CardContent sx={{ p: 2, '&:last-child': { pb: 2 } }}>
                      <Typography variant="subtitle2" noWrap sx={{ mb: 0.5 }}>
                        {deal.company_name}
                      </Typography>
                      <Typography variant="body2" color="text.secondary" noWrap sx={{ mb: 1 }}>
                        {deal.name}
                      </Typography>
                      <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                        <Chip
                          label={formatCurrencyFn(deal.expected_value || 0, deal.company_billing_entity)}
                          size="small"
                          color="success"
                        />
                        <Typography variant="caption" color="text.secondary">
                          {deal.owner_name}
                        </Typography>
                      </Box>
                    </CardContent>
                  </Card>
                ))}
              </Box>
            )}
          </Paper>
        </Grid>
      </Grid>
    </Box>
  );
};

export default SalesPerformance;
