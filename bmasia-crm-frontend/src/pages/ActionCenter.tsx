import React, { useState, useEffect } from 'react';
import {
  Box,
  Paper,
  Typography,
  Chip,
  IconButton,
  Tooltip,
  ButtonBase,
  Skeleton,
  Alert,
  Button,
} from '@mui/material';
import {
  Assignment,
  Receipt,
  Handshake,
  Description,
  Person,
  ErrorOutline,
  Today,
  CalendarMonth,
  Refresh,
  CheckCircle,
  ChevronRight,
} from '@mui/icons-material';
import { Link as RouterLink, useSearchParams } from 'react-router-dom';
import { useAuth } from '../contexts/AuthContext';
import ApiService from '../services/api';
import { PageHeader, EmptyState } from '../components/ui';
import NeedsFixingCard from '../components/NeedsFixingCard';
import { formatMoney } from '../theme/format';

interface ActionItem {
  id: string;
  type: 'task' | 'invoice' | 'opportunity' | 'contract';
  urgency: 'overdue' | 'today' | 'upcoming';
  title: string;
  subtitle: string;
  contact_name: string;
  contact_email: string;
  contact_phone: string;
  time_context: string;
  priority?: string;
  amount?: number;
  currency?: string;
  link_url: string;
  link_id: string;
  meta?: {
    task_type?: string;
    assigned_to?: string;
    stage?: string;
    auto_renew?: boolean;
    [key: string]: any;
  };
}

interface ActionCenterData {
  items: ActionItem[];
  summary: {
    overdue_count: number;
    today_count: number;
    upcoming_count: number;
    expiring_count: number;
  };
}

/** The record a Today row is about: its own page, not the list it belongs to. */
export const recordPath = (item: Pick<ActionItem, 'type' | 'link_id' | 'link_url'>): string => {
  if (!item.link_id) return item.link_url;
  const id = encodeURIComponent(item.link_id);
  switch (item.type) {
    case 'contract':
      return `/contracts/${id}`;
    case 'opportunity':
      return `/opportunities/${id}`;
    case 'task':
      return `/tasks/${id}`;
    case 'invoice':
      // Invoices have no page of their own; the list opens the invoice.
      return `/invoices?open=${id}`;
    default:
      return item.link_url;
  }
};

/** How many rows of a group are shown before "Show more". */
const ROWS_SHOWN = 8;
const PRIORITY_ORDER = ['Urgent', 'High', 'Medium', 'Low'];
const KIND_NAMES: Record<string, [string, string]> = {
  task: ['task', 'tasks'],
  invoice: ['invoice', 'invoices'],
  opportunity: ['opportunity', 'opportunities'],
  contract: ['contract', 'contracts'],
  addendum: ['addendum', 'addenda'],
};

/** The most urgent first: by priority, then the longest overdue or the soonest due. The server's order decides a tie. */
export const mostUrgentFirst = <T extends Pick<ActionItem, 'priority' | 'time_context' | 'urgency'>>(items: T[]): T[] => {
  const rank = (item: T) => {
    const i = PRIORITY_ORDER.indexOf(item.priority || 'Medium');
    return i < 0 ? 2 : i;
  };
  const days = (item: T) => {
    const n = Number(/(\d+) day/.exec(item.time_context)?.[1] ?? (item.time_context.includes('tomorrow') ? 1 : 0));
    return item.urgency === 'overdue' ? -n : n;
  };
  return items.map((item, i) => ({ item, i })).sort((a, b) => rank(a.item) - rank(b.item) || days(a.item) - days(b.item) || a.i - b.i).map(({ item }) => item);
};

/**
 * The rows shown before "Show more". Every kind of row in the group keeps up to two places for its most urgent ones,
 * so that 31 overdue tasks do not push every overdue invoice out of sight. The other places go by priority.
 */
export const rowsToShow = <T extends Pick<ActionItem, 'type'>>(sorted: T[], size = ROWS_SHOWN): T[] => {
  const kinds = new Set(sorted.map((item) => item.type)).size;
  const kept = Math.min(2, Math.max(1, Math.floor(size / kinds)));
  const seen: Record<string, number> = {};
  const chosen = new Set(sorted.filter(({ type }) => { seen[type] = (seen[type] || 0) + 1; return seen[type] <= kept; }).slice(0, size));
  sorted.forEach((item) => { if (chosen.size < size) chosen.add(item); });
  return sorted.filter((item) => chosen.has(item));
};

/** "23 tasks, 24 invoices": what the rows still hidden are. */
export const countByKind = (items: Pick<ActionItem, 'type'>[]): string => {
  const counts = new Map<string, number>();
  items.forEach(({ type }) => counts.set(type, (counts.get(type) || 0) + 1));
  return Array.from(counts, ([type, n]) => `${n} ${(KIND_NAMES[type] || ['other', 'others'])[n === 1 ? 0 : 1]}`).join(', ');
};

const ActionCenter: React.FC = () => {
  const { user } = useAuth();
  const [data, setData] = useState<ActionCenterData | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [lastRefreshed, setLastRefreshed] = useState<Date>(new Date());
  const [refreshKey, setRefreshKey] = useState(0);
  // The groups shown in full are in the address, so that Back from a record returns to the same list.
  const [searchParams, setSearchParams] = useSearchParams();
  const openGroups = (searchParams.get('all') || '').split(',').filter(Boolean);
  const toggleGroup = (group: string) => {
    const next = openGroups.includes(group) ? openGroups.filter((g) => g !== group) : [...openGroups, group];
    setSearchParams((prev) => {
      const params = new URLSearchParams(prev);
      if (next.length) params.set('all', next.join(','));
      else params.delete('all');
      return params;
    }, { replace: true });
  };

  const fetchActionItems = async () => {
    setLoading(true);
    setError(null);
    try {
      const response = await ApiService.getActionCenterItems();
      setData(response);
      setLastRefreshed(new Date());
    } catch (err: any) {
      setError(err.message || 'Failed to load action items');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    fetchActionItems();
  }, []);

  const refreshAll = () => {
    fetchActionItems();
    setRefreshKey((k) => k + 1);
  };

  const getGreeting = () => {
    const hour = new Date().getHours();
    if (hour < 12) return 'Good morning';
    if (hour < 18) return 'Good afternoon';
    return 'Good evening';
  };

  const getTypeIcon = (type: ActionItem['type']) => {
    switch (type) {
      case 'task':
        return <Assignment />;
      case 'invoice':
        return <Receipt />;
      case 'opportunity':
        return <Handshake />;
      case 'contract':
        return <Description />;
      default:
        return <Assignment />;
    }
  };

  const urgencyTone = (urgency: ActionItem['urgency']): 'error' | 'warning' | 'info' =>
    urgency === 'overdue' ? 'error' : urgency === 'today' ? 'warning' : 'info';

  const renderSummary = () => {
    if (!data) return null;

    const tiles = [
      { label: 'Overdue tasks, invoices and follow-ups', value: data.summary.overdue_count, tone: 'error' as const, icon: <ErrorOutline /> },
      { label: 'Due soon', value: data.summary.today_count, tone: 'warning' as const, icon: <Today /> },
      { label: 'Coming up', value: data.summary.upcoming_count, tone: 'info' as const, icon: <CalendarMonth /> },
      { label: 'Contracts ending within 60 days', value: data.summary.expiring_count, tone: 'warning' as const, icon: <Description /> },
    ];

    return (
      <Box
        sx={{
          display: 'grid',
          gridTemplateColumns: { xs: 'repeat(2, minmax(0, 1fr))', md: 'repeat(4, minmax(0, 1fr))' },
          gap: { xs: 1.5, sm: 2 },
          mb: 3,
        }}
      >
        {tiles.map((tile) => (
          <Paper key={tile.label} sx={{ p: { xs: 1.5, sm: 2 }, display: 'flex', alignItems: 'center', gap: 1.5, minWidth: 0 }}>
            <Box
              sx={{
                width: 40,
                height: 40,
                borderRadius: 2,
                display: 'grid',
                placeItems: 'center',
                flexShrink: 0,
                bgcolor: tile.value > 0 ? `${tile.tone}.main` : 'action.hover',
                color: tile.value > 0 ? '#fff' : 'text.secondary',
                opacity: tile.value > 0 ? 1 : 0.8,
                '& svg': { fontSize: 20 },
              }}
            >
              {tile.icon}
            </Box>
            <Box sx={{ minWidth: 0 }}>
              <Typography sx={{ fontSize: '1.5rem', fontWeight: 700, lineHeight: 1.1, fontVariantNumeric: 'tabular-nums' }}>
                {tile.value}
              </Typography>
              <Typography variant="body2" color="text.secondary" sx={{ lineHeight: 1.3 }}>
                {tile.label}
              </Typography>
            </Box>
          </Paper>
        ))}
      </Box>
    );
  };

  const renderActionItem = (item: ActionItem) => {
    const tone = urgencyTone(item.urgency);

    return (
      <ButtonBase
        key={`${item.type}-${item.id}`}
        component={RouterLink}
        to={recordPath(item)}
        sx={{
          width: '100%',
          textAlign: 'left',
          display: 'flex',
          flexWrap: { xs: 'wrap', sm: 'nowrap' },
          alignItems: 'center',
          columnGap: 2,
          rowGap: 1,
          px: { xs: 2, sm: 2.5 },
          py: 1.75,
          borderTop: 1,
          borderColor: 'divider',
          '&:hover': { bgcolor: 'action.hover' },
          '&:hover .row-chevron': { color: 'text.primary', transform: 'translateX(2px)' },
        }}
      >
        <Box
          sx={{
            width: 36,
            height: 36,
            borderRadius: 2,
            display: 'grid',
            placeItems: 'center',
            flexShrink: 0,
            bgcolor: 'action.hover',
            color: `${tone}.main`,
            '& svg': { fontSize: 20 },
          }}
        >
          {getTypeIcon(item.type)}
        </Box>

        <Box sx={{ flex: { xs: '1 1 calc(100% - 56px)', sm: 1 }, minWidth: 0 }}>
          <Typography sx={{ fontWeight: 600, fontSize: '0.875rem' }} noWrap>
            {item.title}
          </Typography>
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap', color: 'text.secondary' }}>
            <Typography variant="body2" color="text.secondary" noWrap>
              {item.subtitle}
            </Typography>
            {item.contact_name && (
              <Tooltip
                title={
                  <Box>
                    <Typography variant="body2">{item.contact_email}</Typography>
                    {item.contact_phone && (
                      <Typography variant="body2">{item.contact_phone}</Typography>
                    )}
                  </Box>
                }
                arrow
              >
                <Typography
                  variant="body2"
                  color="text.secondary"
                  sx={{ display: 'inline-flex', alignItems: 'center', gap: 0.5 }}
                >
                  <Person sx={{ fontSize: 15 }} />
                  {item.contact_name}
                </Typography>
              </Tooltip>
            )}
          </Box>
        </Box>

        <Box
          sx={{
            display: 'flex',
            alignItems: 'center',
            justifyContent: { xs: 'flex-start', sm: 'flex-end' },
            gap: 1,
            flexWrap: 'wrap',
            width: { xs: '100%', sm: 'auto' },
            pl: { xs: '52px', sm: 0 },
          }}
        >
          {item.amount && item.currency && (
            <Typography
              variant="body2"
              sx={{ fontWeight: 600, fontVariantNumeric: 'tabular-nums', display: { xs: 'none', sm: 'block' } }}
            >
              {formatMoney(item.amount, item.currency)}
            </Typography>
          )}
          {item.priority && (
            <Chip
              label={item.priority}
              size="small"
              variant="outlined"
              color={item.priority === 'High' || item.priority === 'Urgent' ? 'error' : 'default'}
              sx={{ display: { xs: 'none', sm: 'inline-flex' } }}
            />
          )}
          {item.type === 'contract' && item.meta?.auto_renew !== undefined && (
            <Chip
              label={item.meta.auto_renew ? 'Auto-renew' : 'Needs Renewal'}
              size="small"
              color={item.meta.auto_renew ? 'success' : 'warning'}
              sx={{ display: { xs: 'none', sm: 'inline-flex' } }}
            />
          )}
          <Chip label={item.time_context} size="small" color={tone} />
        </Box>
        <ChevronRight
          className="row-chevron"
          sx={{ color: 'text.disabled', transition: 'transform 120ms, color 120ms', flexShrink: 0, display: { xs: 'none', sm: 'block' } }}
        />
      </ButtonBase>
    );
  };

  const renderSection = (
    title: string,
    icon: React.ReactNode,
    tone: 'error' | 'warning' | 'info',
    items: ActionItem[],
    description?: string
  ) => {
    if (items.length === 0) return null;
    const group = items[0].urgency;
    const sorted = mostUrgentFirst(items);
    const open = openGroups.includes(group);
    // A single hidden row would take as much room as the button.
    const shown = open || items.length <= ROWS_SHOWN + 1 ? sorted : rowsToShow(sorted);
    const hidden = sorted.filter((item) => !shown.includes(item));

    return (
      <Paper component="section" sx={{ mb: 3, overflow: 'hidden' }}>
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, px: 2.5, py: 1.75 }}>
          <Box sx={{ color: `${tone}.main`, display: 'flex', '& svg': { fontSize: 20 } }}>{icon}</Box>
          <Typography variant="h6" component="h2" sx={{ whiteSpace: 'nowrap' }}>
            {title}
          </Typography>
          <Chip label={items.length} size="small" color={tone} sx={{ ml: 0.5 }} />
          {description && (
            <Typography variant="body2" color="text.secondary" sx={{ ml: 1, display: { xs: 'none', sm: 'block' } }}>
              {description}
            </Typography>
          )}
        </Box>
        {shown.map(renderActionItem)}
        {items.length > ROWS_SHOWN + 1 && (
          <Box sx={{ borderTop: 1, borderColor: 'divider', px: 2, py: 1 }}>
            <Button size="small" aria-expanded={open} onClick={() => toggleGroup(group)} sx={{ textAlign: 'left', whiteSpace: 'normal', height: 'auto' }}>
              {open ? 'Show Only the Most Urgent' : `Show ${hidden.length} More: ${countByKind(hidden)}`}
            </Button>
          </Box>
        )}
      </Paper>
    );
  };

  // Today's own items on the left, the data-quality card on the right (below them on phones).
  // The card loads on its own, so it still shows when Today's items fail to load.
  const withCard = (content: React.ReactNode) => (
    <Box
      sx={{
        display: 'grid',
        gridTemplateColumns: { xs: 'minmax(0, 1fr)', lg: 'minmax(0, 1fr) 340px', xl: 'minmax(0, 1fr) 380px' },
        columnGap: 3,
        alignItems: 'start',
      }}
    >
      <Box sx={{ minWidth: 0 }}>{content}</Box>
      <Box sx={{ minWidth: 0, mb: 3 }}>
        <NeedsFixingCard refreshKey={refreshKey} />
      </Box>
    </Box>
  );

  if (loading) {
    return (
      <Box>
        <PageHeader title="Today" subtitle="Loading what needs your attention…" />
        <Box sx={{ display: 'grid', gridTemplateColumns: { xs: 'repeat(2, 1fr)', md: 'repeat(4, 1fr)' }, gap: 2, mb: 3 }}>
          {[0, 1, 2, 3].map((i) => (
            <Skeleton key={i} variant="rounded" height={72} />
          ))}
        </Box>
        {withCard(<Skeleton variant="rounded" height={260} sx={{ mb: 3 }} />)}
      </Box>
    );
  }

  if (error) {
    return (
      <Box>
        <PageHeader title="Today" />
        {withCard(
          <Alert
            severity="error"
            sx={{ mb: 3 }}
            action={
              <Button color="inherit" size="small" onClick={refreshAll}>
                Try again
              </Button>
            }
          >
            Could not load today's items: {error}
          </Alert>
        )}
      </Box>
    );
  }

  if (!data) return null;

  const overdueItems = data.items.filter((item) => item.urgency === 'overdue');
  const todayItems = data.items.filter((item) => item.urgency === 'today');
  const upcomingItems = data.items.filter((item) => item.urgency === 'upcoming');

  return (
    <Box>
      <PageHeader
        title="Today"
        subtitle={`${getGreeting()}, ${user?.first_name || 'there'}. Here's what needs your attention.`}
        actions={
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
            <Typography variant="caption" color="text.secondary">
              Updated {lastRefreshed.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}
            </Typography>
            <Tooltip title="Refresh">
              <IconButton onClick={refreshAll} aria-label="Refresh" sx={{ border: 1, borderColor: 'divider' }}>
                <Refresh fontSize="small" />
              </IconButton>
            </Tooltip>
          </Box>
        }
      />

      {renderSummary()}

      {withCard(
        data.items.length === 0 ? (
          <Paper sx={{ mb: 3 }}>
            <EmptyState
              icon={<CheckCircle />}
              title="All caught up!"
              description="No urgent items need your attention right now."
            />
          </Paper>
        ) : (
          <>
            {renderSection(
              'Overdue',
              <ErrorOutline />,
              'error',
              overdueItems,
              'Tasks due before today, invoices past due, opportunities waiting for a follow-up'
            )}
            {/* Groups as the server defines them (see ActionCenterViewSet in views.py). */}
            {renderSection('Due soon', <Today />, 'warning', todayItems, 'Tasks due today or tomorrow, invoices due within 7 days')}
            {renderSection(
              'Coming up',
              <CalendarMonth />,
              'info',
              upcomingItems,
              'Tasks this week, follow-ups in the next 2 weeks, contracts ending within 60 days'
            )}
          </>
        )
      )}
    </Box>
  );
};

export default ActionCenter;
