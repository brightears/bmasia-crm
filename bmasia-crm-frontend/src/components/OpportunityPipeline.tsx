import React, { useState, useEffect } from 'react';
import {
  Box,
  Paper,
  Typography,
  Card,
  CardContent,
  Avatar,
  Chip,
  IconButton,
  Tooltip,
  Dialog,
  DialogContent,
  DialogTitle,
  useTheme,
  GridLegacy as Grid,
  CircularProgress,
  Alert,
} from '@mui/material';
import {
  DragIndicator as DragIcon,
  Visibility as VisibilityIcon,
  Edit as EditIcon,
  Close as CloseIcon,
  AttachMoney as MoneyIcon,
  Person as PersonIcon,
  Business as BusinessIcon,
  Timeline as TimelineIcon,
  Phone as PhoneIcon,
  Email as EmailIcon,
  Groups as GroupsIcon,
} from '@mui/icons-material';
import { Opportunity } from '../types';
import ApiService from '../services/api';
import { DEAL_KIND_OPTIONS, currencyForEntity, dealMoney, getServiceLabel } from '../constants/entities';
import { formatDate as formatDisplayDate, formatMoney, totalsByCurrency } from '../theme';
import { brand, status } from '../theme';
import { ProductChip } from './ui';
import { logApiError } from '../utils/logApiError';

interface OpportunityPipelineProps {
  opportunities: Opportunity[];
  onOpportunityUpdate: (opportunity: Opportunity) => void;
  onOpportunityEdit: (opportunity: Opportunity) => void;
  loading?: boolean;
  /** Hides editing and dragging. */
  readOnly?: boolean;
  /** How many opportunities match the filters on the server; more than were loaded means the board is cut off. */
  totalCount?: number;
  /** The kind-of-deal filter. On renewals or prospecting leads the summary is about those. */
  kind?: string;
}

interface StageColumn {
  id: string;
  label: string;
  color: string;
  opportunities: Opportunity[];
  /** One line per currency. */
  totalValue: string[];
  weightedValue: string[];
}

interface OpportunityDetailDialogProps {
  opportunity: Opportunity | null;
  open: boolean;
  onClose: () => void;
  /** Absent when the person may only read. */
  onEdit?: (opportunity: Opportunity) => void;
}

const stageConfig = [
  // Stage colours from the shared palette (white text on each passes AA).
  { id: 'Contacted', label: 'Contacted', color: status.neutral.main },
  { id: 'Quotation Sent', label: 'Quotation Sent', color: status.info.main },
  { id: 'Contract Sent', label: 'Contract Sent', color: brand.amberText },
  { id: 'Won', label: 'Won', color: status.success.main },
  { id: 'Lost', label: 'Lost', color: status.error.main },
];

/** The amounts of some deals, one line per currency; currencies are never added together. */
const moneyByCurrency = (deals: Opportunity[], field: 'expected_value' | 'weighted_value'): string[] => {
  const totals = totalsByCurrency(deals.filter((d) => Number(d[field])).map((d) => ({
    amount: d[field],
    currency: d.effective_currency || currencyForEntity(d.company_billing_entity),
  })));
  return totals.length ? totals.map(([currency, total]) => formatMoney(Math.round(total), currency)) : ['No value'];
};

const MoneyLines: React.FC<{ lines: string[] }> = ({ lines }) => (
  <>
    {lines.map((line, i) => (
      <Box key={line} component="span" sx={{ display: 'block', fontSize: i ? '1.25rem' : undefined }}>{line}</Box>
    ))}
  </>
);

/** Renewals and prospecting leads are on the board but not in the pipeline total, as on the Sales page. */
const isNewBusiness = (deal: Opportunity) => deal.deal_kind !== 'renewal' && deal.deal_kind !== 'prospecting';

const OpportunityDetailDialog: React.FC<OpportunityDetailDialogProps> = ({
  opportunity,
  open,
  onClose,
  onEdit,
}) => {
  if (!opportunity) return null;

  const formatDate = (dateString: string | null | undefined): string => {
    if (!dateString) return 'Not set';
    return formatDisplayDate(dateString);
  };

  return (
    <Dialog open={open} onClose={onClose} maxWidth="md" fullWidth>
      <DialogTitle>
        <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
          <Typography variant="h6">{opportunity.name}</Typography>
          <Box>
            {onEdit && (
              <IconButton onClick={() => onEdit(opportunity)} size="small" sx={{ mr: 1 }} aria-label="Edit">
                <EditIcon />
              </IconButton>
            )}
            <IconButton onClick={onClose} size="small">
              <CloseIcon />
            </IconButton>
          </Box>
        </Box>
      </DialogTitle>
      <DialogContent>
        <Grid container spacing={3}>
          <Grid item xs={12} md={6}>
            <Box sx={{ mb: 3 }}>
              <Typography variant="h6" gutterBottom color="primary">
                Basic Information
              </Typography>
              <Box sx={{ display: 'flex', alignItems: 'center', mb: 1 }}>
                <BusinessIcon sx={{ mr: 1, color: 'text.secondary' }} />
                <Typography><strong>Company:</strong> {opportunity.company_name}</Typography>
              </Box>
              <Box sx={{ display: 'flex', alignItems: 'center', mb: 1 }}>
                <PersonIcon sx={{ mr: 1, color: 'text.secondary' }} />
                <Typography><strong>Owner:</strong> {opportunity.owner_name}</Typography>
              </Box>
              <Box sx={{ display: 'flex', alignItems: 'center', mb: 1 }}>
                <Chip 
                  label={opportunity.stage}
                  size="small"
                  sx={{ 
                    backgroundColor: stageConfig.find(s => s.id === opportunity.stage)?.color,
                    color: 'white',
                    fontWeight: 600
                  }}
                />
              </Box>
            </Box>

            <Box sx={{ mb: 3 }}>
              <Typography variant="h6" gutterBottom color="primary">
                Financial Details
              </Typography>
              <Box sx={{ display: 'flex', alignItems: 'center', mb: 1 }}>
                <MoneyIcon sx={{ mr: 1, color: 'text.secondary' }} />
                <Typography><strong>Expected Value:</strong> {dealMoney(opportunity.expected_value, opportunity)}</Typography>
              </Box>
              <Typography><strong>Probability:</strong> {opportunity.probability}%</Typography>
              <Typography><strong>Weighted Value:</strong> {dealMoney(opportunity.weighted_value, opportunity)}</Typography>
            </Box>
          </Grid>

          <Grid item xs={12} md={6}>
            <Box sx={{ mb: 3 }}>
              <Typography variant="h6" gutterBottom color="primary">
                Timeline
              </Typography>
              <Typography><strong>Created:</strong> {formatDate(opportunity.created_at)}</Typography>
              <Typography><strong>Last Updated:</strong> {formatDate(opportunity.updated_at)}</Typography>
              <Typography><strong>Expected Close:</strong> {formatDate(opportunity.expected_close_date)}</Typography>
              <Typography><strong>Follow-up Date:</strong> {formatDate(opportunity.follow_up_date)}</Typography>
              <Typography><strong>Days in Stage:</strong> {opportunity.days_in_stage} days</Typography>
            </Box>

            <Box sx={{ mb: 3 }}>
              <Typography variant="h6" gutterBottom color="primary">
                Source & Contact
              </Typography>
              <Typography><strong>Lead Source:</strong> {opportunity.lead_source || 'Not specified'}</Typography>
              <Typography><strong>Contact Method:</strong> {opportunity.contact_method || 'Not specified'}</Typography>
              <Typography><strong>Last Contact:</strong> {formatDate(opportunity.last_contact_date)}</Typography>
            </Box>
          </Grid>

          {(opportunity.notes || opportunity.competitors || opportunity.pain_points) && (
            <Grid item xs={12}>
              <Typography variant="h6" gutterBottom color="primary">
                Additional Details
              </Typography>
              {opportunity.notes && (
                <Box sx={{ mb: 2 }}>
                  <Typography variant="subtitle2" gutterBottom>Notes:</Typography>
                  <Typography variant="body2" sx={{ whiteSpace: 'pre-wrap' }}>
                    {opportunity.notes}
                  </Typography>
                </Box>
              )}
              {opportunity.competitors && (
                <Box sx={{ mb: 2 }}>
                  <Typography variant="subtitle2" gutterBottom>Competitors:</Typography>
                  <Typography variant="body2">{opportunity.competitors}</Typography>
                </Box>
              )}
              {opportunity.pain_points && (
                <Box sx={{ mb: 2 }}>
                  <Typography variant="subtitle2" gutterBottom>Pain Points:</Typography>
                  <Typography variant="body2">{opportunity.pain_points}</Typography>
                </Box>
              )}
            </Grid>
          )}
        </Grid>
      </DialogContent>
    </Dialog>
  );
};

const OpportunityCard: React.FC<{
  opportunity: Opportunity;
  onView: (opportunity: Opportunity) => void;
  onEdit?: (opportunity: Opportunity) => void;
  onStageChange: (opportunityId: string, newStage: string) => void;
}> = ({ opportunity, onView, onEdit, onStageChange }) => {
  const theme = useTheme();
  const [draggedOver, setDraggedOver] = useState(false);

  const handleDragStart = (e: React.DragEvent) => {
    e.dataTransfer.setData('text/plain', JSON.stringify({
      id: opportunity.id,
      stage: opportunity.stage
    }));
  };

  const stageColor = stageConfig.find(s => s.id === opportunity.stage)?.color || '#2196f3';

  const getLastActivityDate = (): string => {
    if (!opportunity.recent_activities || opportunity.recent_activities.length === 0) {
      return opportunity.last_contact_date || 'No activity';
    }
    const lastActivity = opportunity.recent_activities[0];
    const date = new Date(lastActivity.date || lastActivity.created_at);
    const now = new Date();
    const diffTime = now.getTime() - date.getTime();
    const diffDays = Math.floor(diffTime / (1000 * 60 * 60 * 24));

    if (diffDays === 0) return 'Today';
    if (diffDays === 1) return 'Yesterday';
    if (diffDays < 7) return `${diffDays}d ago`;
    return formatDisplayDate(date);
  };

  const getLastActivityIcon = () => {
    if (!opportunity.recent_activities || opportunity.recent_activities.length === 0) {
      return TimelineIcon;
    }
    const lastActivity = opportunity.recent_activities[0];
    switch (lastActivity.activity_type) {
      case 'Call': return PhoneIcon;
      case 'Email': return EmailIcon;
      case 'Meeting': case 'Demo': return GroupsIcon;
      default: return TimelineIcon;
    }
  };

  const LastActivityIcon = getLastActivityIcon();

  return (
    <Card 
      sx={{ 
        mb: 1, 
        cursor: onEdit ? 'grab' : 'default',
        transition: 'border-color 120ms, box-shadow 120ms',
        boxShadow: draggedOver ? theme.shadows[4] : 'none',
        borderLeft: `3px solid ${stageColor}`,
        '&:hover': {
          borderColor: 'text.secondary',
          borderLeftColor: stageColor,
        },
        '&:active': {
          cursor: onEdit ? 'grabbing' : 'default',
        }
      }}
      draggable={!!onEdit}
      onDragStart={handleDragStart}
      onDragEnd={() => setDraggedOver(false)}
    >
      <CardContent sx={{ p: 2, '&:last-child': { pb: 2 } }}>
        <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', mb: 1 }}>
          <Typography variant="subtitle2" sx={{ fontWeight: 600, flex: 1 }}>
            {opportunity.name}
          </Typography>
          {onEdit && <DragIcon sx={{ color: 'text.disabled', fontSize: 16, ml: 1 }} />}
        </Box>
        
        <Typography variant="body2" color="text.secondary" sx={{ mb: 1 }}>
          {opportunity.company_name}
        </Typography>

        {opportunity.service_type && (
          <Box sx={{ mb: 1 }}>
            <ProductChip value={opportunity.service_type} />
          </Box>
        )}

        <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', mb: 1 }}>
          <Typography variant="body2" sx={{ fontWeight: 600, fontVariantNumeric: 'tabular-nums' }}>
            {dealMoney(opportunity.expected_value, opportunity)}
          </Typography>
          <Chip label={`${opportunity.probability}%`} size="small" variant="outlined" />
        </Box>
        
        <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
          <Box sx={{ display: 'flex', alignItems: 'center' }}>
            <Avatar
              sx={{
                width: 24,
                height: 24,
                fontSize: '0.75rem',
                backgroundColor: stageColor
              }}
            >
              {opportunity.owner_name?.split(' ').map(n => n[0]).join('').substring(0, 2)}
            </Avatar>
            <Typography variant="caption" sx={{ ml: 1, color: 'text.secondary' }}>
              {opportunity.days_in_stage}d
            </Typography>
          </Box>

          {/* Activity Indicator */}
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5 }}>
            <LastActivityIcon sx={{ fontSize: 12, color: 'text.secondary' }} />
            <Typography variant="caption" sx={{ color: 'text.secondary', fontSize: '0.7rem' }}>
              {getLastActivityDate()}
            </Typography>
          </Box>
        </Box>

        <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', mt: 1 }}>
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5 }}>
            {opportunity.recent_activities && opportunity.recent_activities.length > 0 && (
              <Chip
                label={`${opportunity.recent_activities.length} activities`}
                size="small"
                variant="outlined"
                sx={{
                  height: 16,
                  fontSize: '0.65rem',
                  borderColor: stageColor,
                  color: stageColor,
                  '& .MuiChip-label': { px: 1 }
                }}
              />
            )}
          </Box>

          <Box>
            <Tooltip title="View Details">
              <IconButton
                size="small"
                onClick={(e) => {
                  e.stopPropagation();
                  onView(opportunity);
                }}
              >
                <VisibilityIcon sx={{ fontSize: 16 }} />
              </IconButton>
            </Tooltip>
            {onEdit && (
              <Tooltip title="Edit">
                <IconButton
                  size="small"
                  onClick={(e) => {
                    e.stopPropagation();
                    onEdit(opportunity);
                  }}
                >
                  <EditIcon sx={{ fontSize: 16 }} />
                </IconButton>
              </Tooltip>
            )}
          </Box>
        </Box>
      </CardContent>
    </Card>
  );
};

const OpportunityPipeline: React.FC<OpportunityPipelineProps> = ({
  opportunities,
  onOpportunityUpdate,
  onOpportunityEdit,
  loading = false,
  readOnly = false,
  totalCount,
  kind,
}) => {
  const [selectedOpportunity, setSelectedOpportunity] = useState<Opportunity | null>(null);
  const [detailDialogOpen, setDetailDialogOpen] = useState(false);
  const [draggedOver, setDraggedOver] = useState<string | null>(null);
  const [updating, setUpdating] = useState(false);
  const [error, setError] = useState('');

  // Archived deals and second copies of a deal are not on the board.
  const board = opportunities.filter((o) => o.is_active && !o.is_duplicate);

  const organizeOpportunitiesByStage = (): StageColumn[] => {
    return stageConfig.map(stage => {
      const stageOpportunities = board.filter(opp => opp.stage === stage.id);
      const totalValue = moneyByCurrency(stageOpportunities, 'expected_value');
      const weightedValue = moneyByCurrency(stageOpportunities, 'weighted_value');

      return {
        id: stage.id,
        label: stage.label,
        color: stage.color,
        opportunities: stageOpportunities,
        totalValue,
        weightedValue,
      };
    });
  };

  const handleOpportunityView = (opportunity: Opportunity) => {
    setSelectedOpportunity(opportunity);
    setDetailDialogOpen(true);
  };

  const handleStageChange = async (opportunityId: string, newStage: 'Contacted' | 'Quotation Sent' | 'Contract Sent' | 'Won' | 'Lost') => {
    try {
      setUpdating(true);
      setError('');
      
      const updatedOpportunity = await ApiService.updateOpportunity(opportunityId, { stage: newStage });
      onOpportunityUpdate(updatedOpportunity);
    } catch (err: any) {
      setError('Failed to update opportunity stage');
      logApiError('Stage update error:', err);
    } finally {
      setUpdating(false);
    }
  };

  const handleDragOver = (e: React.DragEvent, stageId: string) => {
    e.preventDefault();
    setDraggedOver(stageId);
  };

  const handleDragLeave = (e: React.DragEvent) => {
    e.preventDefault();
    setDraggedOver(null);
  };

  const handleDrop = (e: React.DragEvent, newStage: 'Contacted' | 'Quotation Sent' | 'Contract Sent' | 'Won' | 'Lost') => {
    e.preventDefault();
    setDraggedOver(null);
    
    try {
      const data = JSON.parse(e.dataTransfer.getData('text/plain'));
      if (data.id && data.stage !== newStage) {
        handleStageChange(data.id, newStage);
      }
    } catch (err) {
      logApiError('Drop error:', err);
    }
  };

  const stages = organizeOpportunitiesByStage();
  // A won or lost deal is no longer in the pipeline.
  const allOpen = board.filter((o) => o.stage !== 'Won' && o.stage !== 'Lost');
  // Renewals and prospecting leads are summed up only when the filter asks for them by name.
  const separateKind = DEAL_KIND_OPTIONS.find((o) => o.value === kind && !isNewBusiness({ deal_kind: o.value } as Opportunity));
  const openDeals = separateKind ? allOpen : allOpen.filter(isNewBusiness);
  const leftOut = allOpen.length - openDeals.length;

  if (loading) {
    return (
      <Box sx={{ display: 'flex', justifyContent: 'center', alignItems: 'center', height: 400 }}>
        <CircularProgress />
      </Box>
    );
  }

  return (
    <Box>
      {error && (
        <Alert severity="error" sx={{ mb: 3 }} onClose={() => setError('')}>
          {error}
        </Alert>
      )}

      {totalCount !== undefined && totalCount > opportunities.length && (
        <Alert severity="warning" sx={{ mb: 3 }}>
          The board shows the first {opportunities.length.toLocaleString('en-US')} of{' '}
          {totalCount.toLocaleString('en-US')} matching opportunities, and its totals cover only those. Narrow the
          filters to see the rest.
        </Alert>
      )}

      {/* Pipeline Summary */}
      <Paper sx={{ p: 3, mb: 3 }}>
        <Typography variant="h6" gutterBottom>
          Pipeline Summary{separateKind ? `: ${separateKind.label}` : ''}
        </Typography>
        {leftOut > 0 && (
          <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
            {leftOut} open {leftOut === 1 ? 'renewal or prospecting lead is' : 'renewals and prospecting leads are'} on the
            board but not in these totals.
          </Typography>
        )}
        <Grid container spacing={3}>
          <Grid item xs={12} sm={4}>
            <Typography variant="h4" color="primary">
              {openDeals.length}
            </Typography>
            <Typography variant="body2" color="text.secondary">
              Open Opportunities
            </Typography>
          </Grid>
          <Grid item xs={12} sm={4}>
            <Typography variant="h4" color="primary">
              <MoneyLines lines={moneyByCurrency(openDeals, 'expected_value')} />
            </Typography>
            <Typography variant="body2" color="text.secondary">
              Open Pipeline Value
            </Typography>
          </Grid>
          <Grid item xs={12} sm={4}>
            <Typography variant="h4" color="primary">
              <MoneyLines lines={moneyByCurrency(openDeals, 'weighted_value')} />
            </Typography>
            <Typography variant="body2" color="text.secondary">
              Weighted Pipeline Value
            </Typography>
          </Grid>
        </Grid>
      </Paper>

      {/* Pipeline Stages */}
      <Box sx={{ display: 'flex', gap: 2, overflowX: 'auto', pb: 2 }}>
        {stages.map((stage) => (
          <Paper
            key={stage.id}
            sx={{
              minWidth: 280,
              maxWidth: 320,
              p: 1.5,
              boxShadow: 'none',
              backgroundColor: draggedOver === stage.id ? 'action.selected' : 'background.default',
              border: draggedOver === stage.id ? `2px dashed ${stage.color}` : '1px solid',
              borderColor: draggedOver === stage.id ? stage.color : 'divider',
              transition: 'all 0.2s ease-in-out',
            }}
            onDragOver={(e) => handleDragOver(e, stage.id)}
            onDragLeave={handleDragLeave}
            onDrop={(e) => handleDrop(e, stage.id as 'Contacted' | 'Quotation Sent' | 'Contract Sent' | 'Won' | 'Lost')}
          >
            {/* Stage Header */}
            <Box sx={{ mb: 2 }}>
              <Box sx={{ display: 'flex', alignItems: 'center', mb: 1 }}>
                <Box
                  sx={{
                    width: 12,
                    height: 12,
                    borderRadius: '50%',
                    backgroundColor: stage.color,
                    mr: 1,
                  }}
                />
                <Typography variant="subtitle1" sx={{ fontWeight: 600 }}>
                  {stage.label}
                </Typography>
                <Chip 
                  label={stage.opportunities.length} 
                  size="small" 
                  sx={{ ml: 'auto', backgroundColor: stage.color, color: 'white' }}
                />
              </Box>
              
              <Typography variant="body2" color="text.secondary">
                {stage.totalValue.join(' + ')} total
              </Typography>
              <Typography variant="body2" color="text.secondary">
                {stage.weightedValue.join(' + ')} weighted
              </Typography>
            </Box>

            {/* Opportunities */}
            <Box sx={{ maxHeight: 600, overflowY: 'auto' }}>
              {stage.opportunities.length === 0 ? (
                <Typography 
                  variant="body2" 
                  color="text.secondary" 
                  sx={{ 
                    textAlign: 'center', 
                    py: 4,
                    border: '2px dashed',
                    borderColor: 'divider',
                    borderRadius: 1
                  }}
                >
                  {readOnly ? 'No opportunities' : 'Drop opportunities here'}
                </Typography>
              ) : (
                stage.opportunities.map((opportunity) => (
                  <OpportunityCard
                    key={opportunity.id}
                    opportunity={opportunity}
                    onView={handleOpportunityView}
                    onEdit={readOnly ? undefined : onOpportunityEdit}
                    onStageChange={(id: string, stage: string) => handleStageChange(id, stage as 'Contacted' | 'Quotation Sent' | 'Contract Sent' | 'Won' | 'Lost')}
                  />
                ))
              )}
            </Box>
          </Paper>
        ))}
      </Box>

      {/* Detail Dialog */}
      <OpportunityDetailDialog
        opportunity={selectedOpportunity}
        open={detailDialogOpen}
        onClose={() => {
          setDetailDialogOpen(false);
          setSelectedOpportunity(null);
        }}
        onEdit={readOnly ? undefined : (opportunity) => {
          setDetailDialogOpen(false);
          setSelectedOpportunity(null);
          onOpportunityEdit(opportunity);
        }}
      />

      {/* Loading Overlay */}
      {updating && (
        <Box
          sx={{
            position: 'fixed',
            top: 0,
            left: 0,
            right: 0,
            bottom: 0,
            backgroundColor: 'rgba(0, 0, 0, 0.3)',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
            zIndex: 9999,
          }}
        >
          <CircularProgress size={60} />
        </Box>
      )}
    </Box>
  );
};

export default OpportunityPipeline;