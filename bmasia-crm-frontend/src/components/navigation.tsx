import React, { useEffect, useState } from 'react';
import { canSeeMenuPath } from '../utils/access';
import {
  TodayOutlined,
  SpaceDashboardOutlined,
  BusinessOutlined,
  PeopleAltOutlined,
  TrendingUp,
  RequestQuoteOutlined,
  HistoryEduOutlined,
  TaskAltOutlined,
  MarkEmailReadOutlined,
  TravelExploreOutlined,
  TrackChangesOutlined,
  ReplayOutlined,
  ReceiptLongOutlined,
  ShowChartOutlined,
  CallReceivedOutlined,
  CallMadeOutlined,
  AssessmentOutlined,
  WaterfallChartOutlined,
  AccountBalanceOutlined,
  EventRepeatOutlined,
  SupportAgentOutlined,
  SpeakerGroupOutlined,
  RouterOutlined,
  MenuBookOutlined,
  CampaignOutlined,
  AutoFixHighOutlined,
  AutoModeOutlined,
  DraftsOutlined,
  GroupsOutlined,
  ManageAccountsOutlined,
  ArticleOutlined,
  CalendarMonthOutlined,
  FactCheckOutlined,
  AutorenewOutlined,
  InsightsOutlined,
  AltRouteOutlined,
  GraphicEqOutlined,
} from '@mui/icons-material';

export interface NavItem {
  text: string;
  path: string;
  icon: React.ReactNode;
  badge?: number;
  /** Older name, kept for the breadcrumb tooltip and search later. */
  formerly?: string;
}

export interface NavGroup {
  id: string;
  title?: string;
  items: NavItem[];
}

/** What the server last said about case routing; read when the menu is built. */
let caseRoutingAvailable = false;

/**
 * Asks the server once, with `read`, whether it has case routing, so that the menu offers the page only then.
 * Any failure, such as a server without the feature, counts as no. Call it above the menu: its
 * answer renders the menu again. With `ask` false nothing is read; only administrators may.
 */
export const useCaseRoutingAvailable = (ask: boolean, read: () => Promise<any>): boolean => {
  const [available, setAvailable] = useState(false);

  useEffect(() => {
    let alive = true;
    const answer = (value: boolean) => {
      if (!alive) return;
      caseRoutingAvailable = value;
      setAvailable(value);
    };
    answer(false);
    if (ask) {
      (async () => {
        try {
          answer(typeof (await read())?.routing_enabled === 'boolean');
        } catch {
          answer(false);
        }
      })();
    }
    return () => {
      alive = false;
      caseRoutingAvailable = false;
    };
  }, [ask, read]);

  return available;
};

/** The same for the link with Beat Breeze: the page is in the menu only while the server has it switched on. */
let beatBreezeAvailable = false;

export const useBeatBreezeAvailable = (ask: boolean, read: () => Promise<{ enabled?: boolean }>): boolean => {
  const [available, setAvailable] = useState(false);

  useEffect(() => {
    let alive = true;
    const answer = (value: boolean) => {
      if (!alive) return;
      beatBreezeAvailable = value;
      setAvailable(value);
    };
    answer(false);
    if (ask) {
      (async () => {
        try {
          answer((await read())?.enabled === true);
        } catch {
          answer(false);
        }
      })();
    }
    return () => {
      alive = false;
      beatBreezeAvailable = false;
    };
  }, [ask, read]);

  return available;
};

/**
 * Menu structure in plain business words. Only labels and grouping change; every item
 * still opens the same page as before.
 */
export const buildNavGroups = (
  aiDraftsPendingCount: number,
  /** The Review entry appears only while suggestions are switched on. */
  review?: { enabled: boolean; openCount: number },
  /** Case routing appears once the server has it. */
  caseRouting = caseRoutingAvailable,
  /** Beat Breeze appears while the link is switched on. */
  beatBreeze = beatBreezeAvailable
): NavGroup[] => [
  {
    id: 'home',
    items: [
      { text: 'Today', icon: <TodayOutlined />, path: '/today' },
      ...(review?.enabled
        ? [{ text: 'Review', icon: <FactCheckOutlined />, path: '/review', badge: review.openCount > 0 ? review.openCount : undefined }]
        : []),
      { text: 'Dashboard', icon: <SpaceDashboardOutlined />, path: '/dashboard' },
    ],
  },
  {
    id: 'customers',
    title: 'Customers',
    items: [
      { text: 'Companies', icon: <BusinessOutlined />, path: '/companies' },
      { text: 'Contacts', icon: <PeopleAltOutlined />, path: '/contacts' },
      ...(beatBreeze ? [{ text: 'Beat Breeze', icon: <GraphicEqOutlined />, path: '/beat-breeze' }] : []),
    ],
  },
  {
    id: 'sales',
    title: 'Sales',
    items: [
      { text: 'Sales overview', icon: <InsightsOutlined />, path: '/sales' },
      { text: 'Opportunities', icon: <TrendingUp />, path: '/opportunities' },
      { text: 'AI lead research', icon: <TravelExploreOutlined />, path: '/research-leads' },
      { text: 'Quotes', icon: <RequestQuoteOutlined />, path: '/quotes' },
      { text: 'Contracts', icon: <HistoryEduOutlined />, path: '/contracts' },
      { text: 'Renewals', icon: <AutorenewOutlined />, path: '/renewals' },
      { text: 'Tasks', icon: <TaskAltOutlined />, path: '/tasks' },
      {
        text: 'AI email drafts',
        icon: <MarkEmailReadOutlined />,
        path: '/ai-drafts',
        badge: aiDraftsPendingCount > 0 ? aiDraftsPendingCount : undefined,
        formerly: 'AI Drafts',
      },
      { text: 'Win-back', icon: <ReplayOutlined />, path: '/win-back' },
      { text: 'Sales targets', icon: <TrackChangesOutlined />, path: '/targets', formerly: 'Performance' },
    ],
  },
  {
    id: 'finance',
    title: 'Billing & finance',
    items: [
      { text: 'Invoices', icon: <ReceiptLongOutlined />, path: '/invoices' },
      { text: 'Revenue', icon: <ShowChartOutlined />, path: '/revenue' },
      { text: 'Receivables', icon: <CallReceivedOutlined />, path: '/finance/ar', formerly: 'AR Aging' },
      { text: 'Payables', icon: <CallMadeOutlined />, path: '/finance/ap', formerly: 'AP Aging' },
      { text: 'Profit & loss', icon: <AssessmentOutlined />, path: '/finance/pl' },
      { text: 'Cash flow', icon: <WaterfallChartOutlined />, path: '/finance/cash-flow' },
      { text: 'Balance sheet', icon: <AccountBalanceOutlined />, path: '/finance/balance-sheet' },
      {
        text: 'Revenue recognition',
        icon: <EventRepeatOutlined />,
        path: '/finance/revenue-accrual',
        formerly: 'Revenue Accrual',
      },
    ],
  },
  {
    id: 'support',
    title: 'Support',
    items: [
      { text: 'Tickets', icon: <SupportAgentOutlined />, path: '/tickets' },
      { text: 'Music zones', icon: <SpeakerGroupOutlined />, path: '/zones', formerly: 'Zones' },
      { text: 'Site tech details', icon: <RouterOutlined />, path: '/tech-details', formerly: 'Client Tech Details' },
      { text: 'Help articles', icon: <MenuBookOutlined />, path: '/knowledge-base', formerly: 'Knowledge Base' },
    ],
  },
  {
    id: 'marketing',
    title: 'Marketing',
    items: [
      { text: 'Campaigns', icon: <CampaignOutlined />, path: '/campaigns' },
      { text: 'Prospecting sequences', icon: <AutoFixHighOutlined />, path: '/prospect-sequences', formerly: 'Sequences' },
      { text: 'Email automations', icon: <AutoModeOutlined />, path: '/email-automations' },
      { text: 'Email templates', icon: <DraftsOutlined />, path: '/email-templates' },
      { text: 'Segments', icon: <GroupsOutlined />, path: '/segments' },
    ],
  },
  {
    id: 'admin',
    title: 'Admin',
    items: [
      { text: 'Users', icon: <ManageAccountsOutlined />, path: '/users' },
      ...(caseRouting ? [{ text: 'Case routing', icon: <AltRouteOutlined />, path: '/case-routing' }] : []),
      { text: 'Contract templates', icon: <ArticleOutlined />, path: '/contract-templates' },
      { text: 'Seasonal email dates', icon: <CalendarMonthOutlined />, path: '/settings', formerly: 'Settings' },
    ],
  },
];

/** True when `pathname` is this item's page or one of its sub-pages (e.g. a record). */
export const isActivePath = (itemPath: string, pathname: string): boolean =>
  pathname === itemPath || pathname.startsWith(`${itemPath}/`);

/** The menu group and item for the current page, used for the top bar location. */
export const findNavLocation = (
  groups: NavGroup[],
  pathname: string
): { group?: NavGroup; item?: NavItem } => {
  let best: { group?: NavGroup; item?: NavItem } = {};
  groups.forEach((group) =>
    group.items.forEach((item) => {
      if (isActivePath(item.path, pathname) && (!best.item || item.path.length > best.item.path.length)) {
        best = { group, item };
      }
    })
  );
  return best;
};

/**
 * The menu entries a role may open, from the one role table (utils/access.ts) that the
 * router guards also use, so the menu never offers a page the router refuses.
 * An account with no role sees Today only.
 */
export const filterNavForRole = (groups: NavGroup[], role?: string | null): NavGroup[] => {
  const user = { role, is_active: true };
  return groups
    .map((g) => ({ ...g, items: g.items.filter((i) => canSeeMenuPath(user, i.path)) }))
    .filter((g) => g.items.length > 0);
};
