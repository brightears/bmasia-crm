import { authApi } from './authService';
import { CurrencyTotal, Opportunity } from '../types';

/**
 * The Sales page API (GET /api/v1/sales-overview/ and …/deals/). Read-only.
 * What counts as open, won or lost is decided on the server (services/sales_overview.py). Every figure
 * carries the filters that open the list of deals behind it, so a list always adds up to its number.
 * The Owner role gets the totals only, without filters or deals.
 */

export type DealFilters = Record<string, string>;

export interface Totals {
  count: number;
  zones: number;
  /** Deals with no zone count recorded. */
  zones_missing: number;
  /** One entry per currency, never added together. */
  values: CurrencyTotal[];
  /** Deals with no amount recorded. */
  value_missing: number;
}

export interface Cell extends Totals {
  /** What opens the deals behind the figure. Absent in an owner's answer, where no figure opens anything. */
  filters?: DealFilters;
}

export interface Line {
  key: string;
  open: Cell;
  won: Cell;
  lost: Cell;
  /** Only for the current year. */
  won_month?: Cell;
}

export interface SalesDeal {
  id: string;
  name: string;
  company: string;
  company_name: string;
  country: string;
  industry: string;
  industry_label: string;
  product: '' | 'soundtrack' | 'beatbreeze' | 'undecided';
  kind: string;
  market: 'thailand' | 'international';
  section: string;
  stage: Opportunity['stage'];
  value: string | null;
  currency: string;
  zone_count: number | null;
  probability: number;
  owner_name: string;
  follow_up_date: string | null;
  next_step: string;
  days_overdue: number | null;
  expected_close_date: string | null;
  actual_close_date: string | null;
  lost_reason: string;
  lost_reason_label: string;
  partner_name: string;
  lead_source: string;
}

export interface Breakdown {
  key: string;
  label: string;
  cell: Cell;
}

export interface TargetRow {
  entity: 'hk' | 'th';
  currency: string;
  months_set: number;
  target_value: string;
  target_deals: number;
  won: Cell;
}

/** The totals of the page, which every role that may open it gets. */
export interface SalesTotals {
  as_of: string;
  year: number;
  years: number[];
  scope: DealFilters;
  totals: Omit<Line, 'key'> & { decided: Cell };
  win_rate: number | null;
  /** Last year up to the same day; the whole of last year. */
  won_previous: Cell;
  won_previous_year: Cell;
  lines: Line[];
  /** Renewals and prospecting leads: in none of the totals above. */
  separate: Line[];
  stages: { stage: Opportunity['stage']; cell: Cell }[];
  months: { month: number; current: Cell | null; previous: Cell }[];
  lost_reasons: Breakdown[];
  undated: { won: Cell; lost: Cell };
  kind_not_set: Cell;
  targets: { status: 'set' | 'none' | 'hidden' | 'not_split'; rows: TargetRow[] };
  /** Second copies of a deal, left out of everything. */
  duplicates: number;
}

/** An owner's answer: the totals and nothing else. */
export interface OwnerTotalsData extends SalesTotals {
  visibility: 'totals';
  /** The day of last year `won_previous` counts up to; null when it is the whole year. */
  previous_until: string | null;
}

export interface SalesOverviewData extends SalesTotals {
  /** 'own': a Sales user sees the figures of their own deals. */
  visibility: 'own' | 'all';
  industries: Breakdown[];
  biggest: { currency: string; cell: Cell; deals: SalesDeal[] }[];
  overdue: { cell: Cell; deals: SalesDeal[] };
  no_follow_up: Cell;
  via_partner: { open: Cell; won: Cell };
}

export interface SalesDealsData {
  as_of: string;
  filters: DealFilters;
  visibility: 'own' | 'all';
  total: Totals;
  deals: SalesDeal[];
}

export const getSalesOverview = async (params: DealFilters): Promise<SalesOverviewData | OwnerTotalsData> =>
  (await authApi.get<SalesOverviewData | OwnerTotalsData>('/sales-overview/', { params })).data;

export const getSalesDeals = async (filters: DealFilters): Promise<SalesDealsData> =>
  (await authApi.get<SalesDealsData>('/sales-overview/deals/', { params: filters })).data;
