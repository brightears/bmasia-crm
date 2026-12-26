import {
  DEAL_KIND_OPTIONS, LOST_REASON_OPTIONS, MARKET_OPTIONS, getServiceLabel, optionLabel,
} from '../constants/entities';
import { formatDate, formatMoney } from '../theme/format';
import { Cell, DealFilters, SalesDeal, SalesOverviewData, Totals } from '../services/salesOverview';
import { csvCell } from './renewalsView';

/** Names, links and CSV for the Sales page. No figures are worked out here: they all come from the server. */

export const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

/** The tabs of the page, and what each one asks the server for. */
export const VIEWS: { key: string; label: string; scope: DealFilters }[] = [
  { key: 'all', label: 'All new business', scope: {} },
  { key: 'beatbreeze_thailand', label: 'Beat Breeze Thailand', scope: { section: 'sales', product: 'beatbreeze', market: 'thailand' } },
  { key: 'beatbreeze_international', label: 'Beat Breeze International', scope: { section: 'sales', product: 'beatbreeze', market: 'international' } },
  { key: 'soundtrack_thailand', label: 'Soundtrack Thailand', scope: { section: 'sales', product: 'soundtrack', market: 'thailand' } },
  { key: 'soundtrack_international', label: 'Soundtrack International', scope: { section: 'sales', product: 'soundtrack', market: 'international' } },
  { key: 'undecided', label: 'Undecided', scope: { section: 'sales', product: 'undecided' } },
  { key: 'partners', label: 'Partners', scope: { section: 'partners' } },
  { key: 'signups', label: 'Self sign-ups', scope: { section: 'signups' } },
];

/** Names of the rows in the overview table; the first eight also name their tab. */
export const LINE_LABELS: Record<string, string> = {
  ...Object.fromEntries(VIEWS.map((v) => [v.key, v.label])),
  undecided: 'Undecided, looking at both',
  not_set: 'Product not set',
  partners: 'Resellers and partners',
  renewals: 'Renewals',
  prospects: 'Prospecting leads',
};

const ENTITY_LABELS: Record<string, string> = { hk: 'BMAsia Limited', th: 'BMAsia (Thailand) Co., Ltd.' };
export const entityLabel = (key: string) => ENTITY_LABELS[key] ?? key;

const SECTION_LABELS: Record<string, string> = {
  sales: 'Direct sales',
  partners: 'Resellers and partners',
  signups: 'Self sign-ups',
  renewals: 'Renewals',
  prospects: 'Prospecting leads',
};

/** The keys the deal list accepts in its address, in the order they are described. */
export const FILTER_KEYS = [
  'section', 'product', 'market', 'entity', 'kind', 'currency', 'outcome', 'stage', 'industry', 'reason',
  'overdue', 'no_follow_up', 'undated', 'via_partner', 'closed_year', 'closed_month', 'closed_until', 'q',
];

export const dealsPath = (filters: DealFilters): string => `/sales/deals?${new URLSearchParams(filters)}`;

export const filtersFrom = (params: URLSearchParams): DealFilters =>
  Object.fromEntries(FILTER_KEYS.filter((k) => params.get(k)).map((k) => [k, params.get(k) as string]));

/** The heading of a deal list, e.g. "Won deals, December 2026". */
export const listTitle = (f: DealFilters): string => {
  const what = f.overdue ? 'Overdue follow-ups'
    : f.no_follow_up ? 'Open deals without a follow-up date'
    : ({ open: 'Open deals', won: 'Won deals', lost: 'Lost deals', decided: 'Won and lost deals' }[f.outcome] ?? 'Deals');
  if (f.undated) return `${what} without a closing date`;
  if (!f.closed_year) return what;
  if (f.closed_month) return `${what}, ${MONTHS[Number(f.closed_month) - 1]} ${f.closed_year}`;
  return f.closed_until ? `${what}, ${f.closed_year} up to ${formatDate(f.closed_until)}` : `${what}, ${f.closed_year}`;
};

/** The rest of the filters in words, for the chips under the heading. */
export const filterLabels = (f: DealFilters, industryLabel: (key: string) => string): string[] => [
  f.section && SECTION_LABELS[f.section],
  f.product && (f.product === 'not_set' ? 'Product not set' : getServiceLabel(f.product)),
  f.market && optionLabel(MARKET_OPTIONS, f.market),
  f.entity && entityLabel(f.entity),
  f.kind && (f.kind === 'not_set' ? 'Kind not set' : optionLabel(DEAL_KIND_OPTIONS, f.kind)),
  f.currency && `In ${f.currency}`,
  f.stage,
  f.industry && (f.industry === 'not_set' ? 'Industry not set' : industryLabel(f.industry)),
  f.reason && (f.reason === 'not_set' ? 'No reason recorded' : optionLabel(LOST_REASON_OPTIONS, f.reason)),
  f.via_partner && 'Brought in by a partner',
].filter((label): label is string => !!label);

/** ["THB 108,000", "USD 2,160"], or nothing when no amount is recorded. */
export const moneyOf = (t: Totals): string[] => t.values.map((v) => formatMoney(Math.round(Number(v.total)), v.currency));

export const deals = (n: number) => `${n.toLocaleString('en-US')} ${n === 1 ? 'deal' : 'deals'}`;
export const zones = (n: number) => `${n.toLocaleString('en-US')} ${n === 1 ? 'zone' : 'zones'}`;

/** What is missing behind a figure, or '' when everything is recorded. */
export const missingNote = (t: Totals): string => {
  const parts = [t.value_missing && `${deals(t.value_missing)} without a value`, t.zones_missing && `${deals(t.zones_missing)} without a zone count`];
  return parts.filter(Boolean).join(', ');
};

/** A round number at or above `max`, for the top of an axis. */
export const niceMax = (max: number): number => {
  if (max <= 4) return 4;
  const unit = 10 ** Math.floor(Math.log10(max));
  return [1, 2, 4, 5, 8, 10].map((m) => m * unit).find((n) => n >= max) as number;
};

const toCsv = (rows: (string | number | null | undefined)[][]): string =>
  `\uFEFF${rows.map((row) => row.map(csvCell).join(',')).join('\r\n')}\r\n`;

/** Everything on the overview, one figure per row and one column per currency. */
export const overviewCsv = (data: SalesOverviewData, viewLabel: string): string => {
  const cells: [string, string, Cell | null][] = [];
  const add = (section: string, item: string, cell?: Cell | null) => cell !== undefined && cells.push([section, item, cell]);
  const { totals, year } = data;
  const line = (section: string, name: string, l: Omit<typeof data.lines[0], 'key'>) => {
    add(section, `${name}: open`, l.open);
    add(section, `${name}: won this month`, l.won_month);
    add(section, `${name}: won in ${year}`, l.won);
    add(section, `${name}: lost in ${year}`, l.lost);
  };
  line('Totals', viewLabel, totals);
  add('Totals', `Won in ${year - 1}, up to the same day`, data.won_previous);
  add('Totals', `Won in ${year - 1}, whole year`, data.won_previous_year);
  data.lines.forEach((l) => line('By view', LINE_LABELS[l.key], l));
  data.separate.forEach((l) => line('Counted apart', LINE_LABELS[l.key], l));
  data.stages.forEach((s) => add('Open by stage', s.stage, s.cell));
  data.months.forEach((m) => {
    add('Won by month', `${MONTHS[m.month - 1]} ${year}`, m.current ?? undefined);
    add('Won by month', `${MONTHS[m.month - 1]} ${year - 1}`, m.previous);
  });
  data.lost_reasons.forEach((r) => add('Lost by reason', r.label || 'No reason recorded', r.cell));
  data.industries.forEach((r) => add('Won by industry', r.label || 'Industry not set', r.cell));
  add('Brought in by a partner', 'Open', data.via_partner.open);
  add('Brought in by a partner', `Won in ${year}`, data.via_partner.won);
  add('Follow-ups', 'Overdue', data.overdue.cell);
  add('Follow-ups', 'Open deals without a follow-up date', data.no_follow_up);
  add('Not in any year', 'Won without a closing date', data.undated.won);
  add('Not in any year', 'Lost without a closing date', data.undated.lost);
  data.targets.rows.forEach((t) => add('Won against target', `${entityLabel(t.entity)}: won`, t.won));

  const money = [
    ...cells.flatMap(([, , c]) => c?.values.map((v) => v.currency) ?? []),
    ...data.biggest.map((b) => b.currency),
    ...data.targets.rows.map((t) => t.currency),
  ];
  const currencies = Array.from(new Set(money)).sort();
  const inCurrency = (currency: string, amount: string | null) =>
    currencies.map((c) => (c === currency && amount !== null ? Number(amount) : ''));
  return toCsv([
    ['Section', 'Item', 'Deals', 'Zones', 'Deals without a zone count', ...currencies.map((c) => `Value ${c}`), 'Deals without a value', 'Percent'],
    ...cells.map(([section, item, c]) => c ? [
      section, item, c.count, c.zones, c.zones_missing,
      ...currencies.map((cur) => { const v = c.values.find((x) => x.currency === cur); return v ? Number(v.total) : ''; }),
      c.value_missing, '',
    ] : [section, item]),
    ['Totals', `Win rate in ${year}`, '', '', '', ...currencies.map(() => ''), '', data.win_rate],
    ...data.targets.rows.map((t) => [
      'Won against target', `${entityLabel(t.entity)}: target (${t.months_set} of 12 months set)`, t.target_deals || '', '', '',
      ...inCurrency(t.currency, t.target_value), '', '',
    ]),
    ...data.biggest.flatMap((b) => b.deals.map((d) => [
      `Biggest open deals in ${b.currency}`, `${d.name} (${d.company_name})`, 1, d.zone_count, '', ...inCurrency(d.currency, d.value), '', '',
    ])),
    ...data.overdue.deals.map((d) => [
      'Overdue follow-ups shown', `${d.name} (${d.company_name}), due ${d.follow_up_date}`, 1, d.zone_count, '', ...inCurrency(d.currency, d.value), '', '',
    ]),
  ]);
};

/** A deal list, one deal per row. */
export const dealsCsv = (rows: SalesDeal[]): string => toCsv([
  [
    'Deal', 'Company', 'Country', 'Industry', 'Product', 'Kind of deal', 'Market', 'Section', 'Stage', 'Currency', 'Value', 'Zones',
    'Probability %', 'Owner', 'Follow-up date', 'Days overdue', 'Next step', 'Expected close', 'Closed on', 'Why it was lost',
    'Brought in by partner', 'Lead source',
  ],
  ...rows.map((d) => [
    d.name, d.company_name, d.country, d.industry_label || 'Not set', getServiceLabel(d.product), optionLabel(DEAL_KIND_OPTIONS, d.kind),
    optionLabel(MARKET_OPTIONS, d.market), SECTION_LABELS[d.section] ?? d.section, d.stage, d.currency, d.value === null ? '' : Number(d.value),
    d.zone_count, d.probability, d.owner_name, d.follow_up_date, d.days_overdue, d.next_step, d.expected_close_date, d.actual_close_date,
    d.lost_reason_label, d.partner_name, d.lead_source,
  ]),
]);

export const downloadCsv = (name: string, csv: string): void => {
  const url = window.URL.createObjectURL(new Blob([csv], { type: 'text/csv;charset=utf-8' }));
  const a = document.createElement('a');
  a.href = url;
  a.download = name;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  window.URL.revokeObjectURL(url);
};
