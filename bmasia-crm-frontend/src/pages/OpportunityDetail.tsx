import React, { useState, useEffect } from 'react';
import { useParams, useNavigate, Link as RouterLink } from 'react-router-dom';
import {
  Typography,
  Box,
  Paper,
  Button,
  Chip,
  CircularProgress,
  Alert,
  IconButton,
  Stepper,
  Step,
  StepLabel,
  Tabs,
  Tab,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  Dialog,
  DialogTitle,
  DialogContent,
  DialogActions,
  GridLegacy as Grid,
  Link,
} from '@mui/material';
import {
  ArrowBack,
  Edit,
  Delete,
  Person,
  Add,
  Pause,
  PlayArrow,
  Cancel,
  AutoAwesome,
  Email,
  Phone,
  TrendingUp,
  Reply,
} from '@mui/icons-material';
import ApiService from '../services/api';
import { Opportunity, Quote, Contract, Task, ProspectEnrollment, ProspectStepExecution, ProspectReply } from '../types';
import OpportunityForm from '../components/OpportunityForm';
import CompanyTimeline from '../components/timeline/CompanyTimeline';
import ActivityForm from '../components/ActivityForm';
import {
  DEAL_KIND_OPTIONS, LOST_REASON_OPTIONS, MARKET_OPTIONS, dealMoney, formatCurrency, getServiceLabel, optionLabel,
} from '../constants/entities';
import { useAuth } from '../contexts/AuthContext';
import { canDo, canOpenModule } from '../utils/access';
import { formatDate as formatDisplayDate, formatMoney } from '../theme';
import { DetailField, PageHeader, ProductChip } from '../components/ui';
import { useListReturnPath } from '../hooks/listReturn';
import { statusTone, status } from '../theme';
import { logApiError } from '../utils/logApiError';

const stageConfig = [
  { id: 'Contacted', label: 'Contacted', color: '#2196f3' },
  { id: 'Quotation Sent', label: 'Quotation Sent', color: '#ff9800' },
  { id: 'Contract Sent', label: 'Contract Sent', color: '#9c27b0' },
  { id: 'Won', label: 'Won', color: '#4caf50' },
  { id: 'Lost', label: 'Lost', color: '#f44336' },
];

/** Where the deal belongs on the Sales page: product, market, zones, partner, and why it was lost. */
const DealCard: React.FC<{ deal: Opportunity }> = ({ deal }) => (
  <Paper variant="outlined" sx={{ p: 2, borderRadius: 2, mb: 3 }}>
    <Typography variant="h6" gutterBottom>Deal</Typography>
    <Box sx={{ display: 'grid', gridTemplateColumns: 'repeat(2, minmax(0, 1fr))', gap: 2 }}>
      <DetailField label="Product">{getServiceLabel(deal.service_type)}</DetailField>
      <DetailField label="Kind of deal">{optionLabel(DEAL_KIND_OPTIONS, deal.deal_kind)}</DetailField>
      <DetailField label="Market">
        {optionLabel(MARKET_OPTIONS, deal.effective_market)}
        {!deal.market && (
          <Typography component="span" variant="body2" color="text.secondary"> (from the company)</Typography>
        )}
      </DetailField>
      <DetailField label="Zones">{deal.zone_count ?? 'Not known'}</DetailField>
      <DetailField label="Reseller or partner">{deal.is_partner ? 'Yes' : 'No'}</DetailField>
      <DetailField label="Brought in by partner">{deal.partner_company_name}</DetailField>
      <DetailField label="Next step">{deal.next_step}</DetailField>
      {(deal.stage === 'Won' || deal.stage === 'Lost') && (
        <DetailField label={deal.stage === 'Won' ? 'Won on' : 'Lost on'} empty="No date: not counted in any year">
          {deal.actual_close_date && formatDisplayDate(deal.actual_close_date)}
        </DetailField>
      )}
      {deal.stage === 'Lost' && (
        <DetailField label="Why it was lost">{optionLabel(LOST_REASON_OPTIONS, deal.lost_reason)}</DetailField>
      )}
      {deal.duplicate_of && (
        <DetailField label="Duplicate of">
          <Link component={RouterLink} to={`/opportunities/${deal.duplicate_of}`}>{deal.duplicate_of_name}</Link>
        </DetailField>
      )}
    </Box>
  </Paper>
);

const OpportunityDetail: React.FC = () => {
  const { id } = useParams<{ id: string }>();
  const navigate = useNavigate();
  const { user } = useAuth();
  const canEdit = canDo(user, 'opportunity-edit');
  const opensCompany = canOpenModule(user, 'companies');
  /** Row click for a page this role may open; nothing otherwise. */
  const goTo = (module: string, path: string) =>
    canOpenModule(user, module) ? { hover: true, sx: { cursor: 'pointer' }, onClick: () => navigate(path) } : {};
  // The list view the user came from (search, filters, page), for the breadcrumb and after delete.
  const listPath = useListReturnPath('/opportunities');

  const [opportunity, setOpportunity] = useState<Opportunity | null>(null);
  // Bumped after an activity is logged so the timeline reloads.
  const [activityRefresh, setActivityRefresh] = useState(0);
  const [quotes, setQuotes] = useState<Quote[]>([]);
  const [contracts, setContracts] = useState<Contract[]>([]);
  const [tasks, setTasks] = useState<Task[]>([]);
  const [enrollments, setEnrollments] = useState<ProspectEnrollment[]>([]);
  const [replies, setReplies] = useState<ProspectReply[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [currentTab, setCurrentTab] = useState(0);
  const [editDialogOpen, setEditDialogOpen] = useState(false);
  const [activityDialogOpen, setActivityDialogOpen] = useState(false);
  const [deleteDialogOpen, setDeleteDialogOpen] = useState(false);

  useEffect(() => {
    if (id) {
      loadOpportunityData();
    }
  }, [id]);

  const loadOpportunityData = async () => {
    try {
      setLoading(true);
      setError(null);
      const oppData = await ApiService.getOpportunity(id!);
      setOpportunity(oppData);
      await loadTabData(currentTab);
      setLoading(false);
    } catch (err: any) {
      logApiError('Error loading opportunity:', err);
      setError(err.response?.data?.detail || 'Failed to load opportunity');
      setLoading(false);
    }
  };

  const loadTabData = async (tabIndex: number) => {
    try {
      // Tab 1 (Activities) loads its own data: the company timeline filtered to this opportunity.
      if (tabIndex === 2) {
        const quotesData = await ApiService.getQuotes({ opportunity: id });
        setQuotes(quotesData.results || []);
      } else if (tabIndex === 3) {
        const contractsData = await ApiService.getContracts({ opportunity: id });
        setContracts(contractsData.results || []);
      } else if (tabIndex === 4) {
        const tasksData = await ApiService.getTasks({ related_opportunity: id });
        setTasks(tasksData.results || []);
      } else if (tabIndex === 5) {
        const [enrollData, replyData] = await Promise.all([
          ApiService.getProspectEnrollments({ opportunity: id }),
          ApiService.getProspectReplies({ ordering: '-received_at' }),
        ]);
        const enrolls = enrollData.results || enrollData;
        setEnrollments(enrolls);
        // Filter replies to only those belonging to this opportunity's enrollments
        const enrollmentIds = new Set(enrolls.map((e: ProspectEnrollment) => e.id));
        const allReplies = replyData.results || replyData;
        setReplies(allReplies.filter((r: ProspectReply) => enrollmentIds.has(r.enrollment_id)));
      }
    } catch (err) {
      logApiError('Error loading tab data:', err);
    }
  };

  const handleTabChange = (_event: React.SyntheticEvent, newValue: number) => {
    setCurrentTab(newValue);
    loadTabData(newValue);
  };

  const handleEditSave = (updatedOpportunity: Opportunity) => {
    setOpportunity(updatedOpportunity);
    setEditDialogOpen(false);
  };

  const handleDelete = async () => {
    try {
      await ApiService.deleteOpportunity(id!);
      navigate(listPath);
    } catch (err: any) {
      setError(err.response?.data?.detail || 'Failed to delete opportunity');
    }
  };

  const handleActivitySaved = () => {
    setActivityDialogOpen(false);
    setActivityRefresh((n) => n + 1);
  };

  const formatDate = (dateString?: string | null) => {
    if (!dateString) return 'N/A';
    return formatDisplayDate(dateString);
  };


  const getActiveStep = (stage: string) => {
    const idx = stageConfig.findIndex(s => s.id === stage);
    return idx >= 0 ? idx : 0;
  };

  if (loading) {
    return (
      <Box display="flex" justifyContent="center" alignItems="center" minHeight="400px">
        <CircularProgress />
      </Box>
    );
  }

  if (error || !opportunity) {
    return (
      <Box>
        <Alert severity="error">{error || 'Opportunity not found'}</Alert>
        <Button startIcon={<ArrowBack />} onClick={() => navigate(listPath)} sx={{ mt: 2 }}>
          Back to Opportunities
        </Button>
      </Box>
    );
  }

  return (
    <Box>
      <PageHeader
        breadcrumbs={[{ label: 'Opportunities', to: listPath }, { label: opportunity.name }]}
        title={opportunity.name}
        subtitle={
          <Box component="span" sx={{ display: 'inline-flex', flexWrap: 'wrap', gap: 1.5, alignItems: 'center' }}>
            {opensCompany ? (
              <Link component={RouterLink} to={`/companies/${opportunity.company}`} underline="hover" sx={{ fontWeight: 600 }}>
                {opportunity.company_name}
              </Link>
            ) : (
              <Box component="span" sx={{ fontWeight: 600 }}>{opportunity.company_name}</Box>
            )}
            {opportunity.owner_name && (
              <Box component="span" sx={{ display: 'inline-flex', alignItems: 'center', gap: 0.5 }}>
                <Person sx={{ fontSize: 16 }} />
                {opportunity.owner_name}
              </Box>
            )}
          </Box>
        }
        meta={
          <>
            <Chip label={opportunity.stage} size="small" color={statusTone(opportunity.stage)} />
            {opportunity.service_type && <ProductChip value={opportunity.service_type} />}
            {opportunity.is_duplicate && <Chip label="Duplicate, not counted" size="small" />}
          </>
        }
        actions={canEdit &&
          <>
            <Button variant="outlined" color="error" startIcon={<Delete />} onClick={() => setDeleteDialogOpen(true)}>
              Delete
            </Button>
            <Button variant="contained" startIcon={<Edit />} onClick={() => setEditDialogOpen(true)}>
              Edit
            </Button>
          </>
        }
      />

      {/* Key facts */}
      <Paper sx={{ mb: 3, display: 'grid', gridTemplateColumns: { xs: 'repeat(2, 1fr)', md: 'repeat(4, 1fr)' } }}>
        {[
          { label: 'Expected value', value: dealMoney(opportunity.expected_value, opportunity) },
          { label: 'Weighted value', value: dealMoney(opportunity.weighted_value, opportunity) },
          { label: 'Probability', value: `${opportunity.probability}%` },
          { label: 'Days in stage', value: `${opportunity.days_in_stage} days` },
        ].map((fact, i) => (
          <Box
            key={fact.label}
            sx={{
              px: 2.5,
              py: 2,
              borderLeft: { md: i === 0 ? 0 : 1 },
              borderTop: { xs: i < 2 ? 0 : 1, md: 0 },
              // Responsive so it comes after the responsive borders above in the CSS.
              borderColor: { xs: 'divider', md: 'divider' },
            }}
          >
            <Typography variant="caption" color="text.secondary" component="div">
              {fact.label}
            </Typography>
            <Typography sx={{ fontSize: '1.25rem', fontWeight: 600, fontVariantNumeric: 'tabular-nums', mt: 0.25 }}>
              {fact.value}
            </Typography>
          </Box>
        ))}
      </Paper>

      {/* Stage Stepper */}
      <Paper sx={{ p: 3, mb: 3, borderRadius: 2 }}>
        <Stepper activeStep={getActiveStep(opportunity.stage)} alternativeLabel>
          {stageConfig.map((stage) => (
            <Step key={stage.id} completed={
              opportunity.stage === 'Won' ? stageConfig.findIndex(s => s.id === stage.id) <= 3 :
              opportunity.stage === 'Lost' ? stageConfig.findIndex(s => s.id === stage.id) < getActiveStep(opportunity.stage) :
              stageConfig.findIndex(s => s.id === stage.id) < getActiveStep(opportunity.stage)
            }>
              <StepLabel
                StepIconProps={{
                  sx: {
                    ...(opportunity.stage === 'Won' && stage.id === 'Won' ? { color: `${status.success.main} !important` } : {}),
                    ...(opportunity.stage === 'Lost' && stage.id === 'Lost' ? { color: `${status.error.main} !important` } : {}),
                  },
                }}
              >
                {stage.label}
              </StepLabel>
            </Step>
          ))}
        </Stepper>
      </Paper>

      {/* Tabs */}
      <Paper sx={{ borderRadius: 2 }}>
        <Tabs value={currentTab} onChange={handleTabChange}>
          <Tab label="Overview" />
          <Tab label="Activities" />
          <Tab label="Quotes" />
          <Tab label="Contracts" />
          <Tab label="Tasks" />
          <Tab label="Automation" />
        </Tabs>

        <Box p={3}>
          {/* Overview Tab */}
          {currentTab === 0 && (
            <Grid container spacing={3}>
              <Grid item xs={12} md={6}>
                <Paper variant="outlined" sx={{ p: 2, borderRadius: 2 }}>
                  <Typography variant="h6" gutterBottom>Basic Information</Typography>
                  <Grid container spacing={2}>
                    <Grid item xs={6}>
                      <Typography variant="body2" color="text.secondary">Company</Typography>
                      <Typography
                        variant="body1"
                        color={opensCompany ? 'primary' : undefined}
                        sx={{ cursor: opensCompany ? 'pointer' : undefined }}
                        onClick={opensCompany ? () => navigate(`/companies/${opportunity.company}`) : undefined}
                      >
                        {opportunity.company_name}
                      </Typography>
                    </Grid>
                    <Grid item xs={6}>
                      <Typography variant="body2" color="text.secondary">Owner</Typography>
                      <Typography variant="body1">{opportunity.owner_name || 'No owner'}</Typography>
                    </Grid>
                    {opportunity.lead_source && (
                      <Grid item xs={6}>
                        <Typography variant="body2" color="text.secondary">Lead Source</Typography>
                        <Typography variant="body1">{opportunity.lead_source}</Typography>
                      </Grid>
                    )}
                    {opportunity.contact_method && (
                      <Grid item xs={6}>
                        <Typography variant="body2" color="text.secondary">Contact Method</Typography>
                        <Typography variant="body1">{opportunity.contact_method}</Typography>
                      </Grid>
                    )}
                    {opportunity.last_contact_date && (
                      <Grid item xs={6}>
                        <Typography variant="body2" color="text.secondary">Last Contact</Typography>
                        <Typography variant="body1">{formatDate(opportunity.last_contact_date)}</Typography>
                      </Grid>
                    )}
                    {opportunity.follow_up_date && (
                      <Grid item xs={6}>
                        <Typography variant="body2" color="text.secondary">Follow-up Date</Typography>
                        <Typography variant="body1" sx={{ color: opportunity.is_overdue ? 'error.main' : 'text.primary' }}>
                          {formatDate(opportunity.follow_up_date)}
                        </Typography>
                      </Grid>
                    )}
                    {opportunity.expected_close_date && (
                      <Grid item xs={6}>
                        <Typography variant="body2" color="text.secondary">Expected Close</Typography>
                        <Typography variant="body1">{formatDate(opportunity.expected_close_date)}</Typography>
                      </Grid>
                    )}
                    <Grid item xs={6}>
                      <Typography variant="body2" color="text.secondary">Created</Typography>
                      <Typography variant="body1">{formatDate(opportunity.created_at)}</Typography>
                    </Grid>
                  </Grid>
                </Paper>
              </Grid>

              <Grid item xs={12} md={6}>
                <DealCard deal={opportunity} />
                <Paper variant="outlined" sx={{ p: 2, borderRadius: 2, mb: 3 }}>
                  <Typography variant="h6" gutterBottom>Financial Details</Typography>
                  <Grid container spacing={2}>
                    <Grid item xs={6}>
                      <Typography variant="body2" color="text.secondary">Expected Value</Typography>
                      <Typography variant="body1">{dealMoney(opportunity.expected_value, opportunity)}</Typography>
                    </Grid>
                    <Grid item xs={6}>
                      <Typography variant="body2" color="text.secondary">Weighted Value</Typography>
                      <Typography variant="body1">{dealMoney(opportunity.weighted_value, opportunity)}</Typography>
                    </Grid>
                    <Grid item xs={6}>
                      <Typography variant="body2" color="text.secondary">Probability</Typography>
                      <Typography variant="body1">{opportunity.probability}%</Typography>
                    </Grid>
                  </Grid>
                </Paper>

                {(opportunity.notes || opportunity.competitors || opportunity.pain_points || opportunity.decision_criteria) && (
                  <Paper variant="outlined" sx={{ p: 2, borderRadius: 2 }}>
                    <Typography variant="h6" gutterBottom>Additional Details</Typography>
                    <Grid container spacing={2}>
                      {opportunity.notes && (
                        <Grid item xs={12}>
                          <Typography variant="body2" color="text.secondary">Notes</Typography>
                          <Typography variant="body1" sx={{ whiteSpace: 'pre-wrap' }}>{opportunity.notes}</Typography>
                        </Grid>
                      )}
                      {opportunity.competitors && (
                        <Grid item xs={12}>
                          <Typography variant="body2" color="text.secondary">Competitors</Typography>
                          <Typography variant="body1">{opportunity.competitors}</Typography>
                        </Grid>
                      )}
                      {opportunity.pain_points && (
                        <Grid item xs={12}>
                          <Typography variant="body2" color="text.secondary">Pain Points</Typography>
                          <Typography variant="body1">{opportunity.pain_points}</Typography>
                        </Grid>
                      )}
                      {opportunity.decision_criteria && (
                        <Grid item xs={12}>
                          <Typography variant="body2" color="text.secondary">Decision Criteria</Typography>
                          <Typography variant="body1">{opportunity.decision_criteria}</Typography>
                        </Grid>
                      )}
                    </Grid>
                  </Paper>
                )}
              </Grid>
            </Grid>
          )}

          {/* Activities Tab */}
          {currentTab === 1 && (
            <Box>
              {canEdit && (
                <Box display="flex" justifyContent="flex-end" mb={2}>
                  <Button variant="contained" startIcon={<Add />} onClick={() => setActivityDialogOpen(true)}>
                    Log Activity
                  </Button>
                </Box>
              )}
              <CompanyTimeline
                companyId={opportunity.company}
                record={{ type: 'opportunity', id: opportunity.id }}
                refreshKey={activityRefresh}
                label={`Activity for ${opportunity.name}`}
                urlState
              />
            </Box>
          )}

          {/* Quotes Tab */}
          {currentTab === 2 && (
            <Box>
              {canEdit && (
                <Box display="flex" justifyContent="flex-end" mb={2}>
                  <Button
                    variant="contained"
                    startIcon={<Add />}
                    onClick={() => navigate(`/quotes?new=true&opportunity=${id}&company=${opportunity.company}`)}
                  >
                    Create Quote
                  </Button>
                </Box>
              )}
              {quotes.length > 0 ? (
                <TableContainer>
                  <Table>
                    <TableHead>
                      <TableRow>
                        <TableCell>Quote #</TableCell>
                        <TableCell>Status</TableCell>
                        <TableCell align="right">Value</TableCell>
                        <TableCell>Valid From</TableCell>
                        <TableCell>Valid Until</TableCell>
                      </TableRow>
                    </TableHead>
                    <TableBody>
                      {quotes.map((quote) => (
                        <TableRow
                          key={quote.id}
                          {...goTo('quotes', `/quotes/${quote.id}`)}
                        >
                          <TableCell>{quote.quote_number}</TableCell>
                          <TableCell>
                            <Chip
                              label={quote.status}
                              size="small"
                              color={
                                quote.status === 'Accepted' ? 'success' :
                                quote.status === 'Rejected' ? 'error' : 'default'
                              }
                            />
                          </TableCell>
                          <TableCell align="right">{formatCurrency(quote.total_value || 0, opportunity?.company_billing_entity)}</TableCell>
                          <TableCell>{formatDate(quote.valid_from)}</TableCell>
                          <TableCell>{formatDate(quote.valid_until)}</TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                </TableContainer>
              ) : (
                <Box textAlign="center" py={4}>
                  <Typography variant="body1" color="text.secondary">
                    No quotes linked to this opportunity
                  </Typography>
                </Box>
              )}
            </Box>
          )}

          {/* Contracts Tab */}
          {currentTab === 3 && (
            <Box>
              {contracts.length > 0 ? (
                <TableContainer>
                  <Table>
                    <TableHead>
                      <TableRow>
                        <TableCell>Contract #</TableCell>
                        <TableCell>Status</TableCell>
                        <TableCell align="right">Value</TableCell>
                        <TableCell>Start Date</TableCell>
                        <TableCell>End Date</TableCell>
                      </TableRow>
                    </TableHead>
                    <TableBody>
                      {contracts.map((contract) => (
                        <TableRow
                          key={contract.id}
                          {...goTo('contracts', `/contracts/${contract.id}`)}
                        >
                          <TableCell>{contract.contract_number}</TableCell>
                          <TableCell>
                            <Chip
                              label={contract.status}
                              size="small"
                              color={
                                contract.status === 'Active' ? 'success' :
                                contract.status === 'Expired' ? 'error' : 'default'
                              }
                            />
                          </TableCell>
                          <TableCell align="right">{formatCurrency(contract.value || 0, opportunity?.company_billing_entity)}</TableCell>
                          <TableCell>{formatDate(contract.start_date)}</TableCell>
                          <TableCell>{formatDate(contract.end_date)}</TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                </TableContainer>
              ) : (
                <Box textAlign="center" py={4}>
                  <Typography variant="body1" color="text.secondary">
                    No contracts linked to this opportunity
                  </Typography>
                </Box>
              )}
            </Box>
          )}

          {/* Tasks Tab */}
          {currentTab === 4 && (
            <Box>
              {canEdit && (
                <Box display="flex" justifyContent="flex-end" mb={2}>
                  <Button
                    variant="contained"
                    startIcon={<Add />}
                    onClick={() => navigate(`/tasks?new=true&opportunity=${id}&company=${opportunity.company}`)}
                  >
                    Create Task
                  </Button>
                </Box>
              )}
              {tasks.length > 0 ? (
                <TableContainer>
                  <Table>
                    <TableHead>
                      <TableRow>
                        <TableCell>Title</TableCell>
                        <TableCell>Type</TableCell>
                        <TableCell>Priority</TableCell>
                        <TableCell>Status</TableCell>
                        <TableCell>Due Date</TableCell>
                        <TableCell>Assignee</TableCell>
                      </TableRow>
                    </TableHead>
                    <TableBody>
                      {tasks.map((task) => (
                        <TableRow
                          key={task.id}
                          {...goTo('tasks', '/tasks')}
                        >
                          <TableCell>{task.title}</TableCell>
                          <TableCell>{task.task_type || 'N/A'}</TableCell>
                          <TableCell>
                            <Chip
                              label={task.priority}
                              size="small"
                              color={
                                task.priority === 'Urgent' ? 'error' :
                                task.priority === 'High' ? 'warning' :
                                task.priority === 'Medium' ? 'info' : 'default'
                              }
                            />
                          </TableCell>
                          <TableCell>
                            <Chip
                              label={task.status}
                              size="small"
                              color={
                                task.status === 'Done' ? 'success' :
                                task.status === 'In Progress' ? 'primary' :
                                task.status === 'Cancelled' ? 'error' : 'default'
                              }
                            />
                          </TableCell>
                          <TableCell>{formatDate(task.due_date)}</TableCell>
                          <TableCell>{task.assigned_to_name || 'Unassigned'}</TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                </TableContainer>
              ) : (
                <Box textAlign="center" py={4}>
                  <Typography variant="body1" color="text.secondary">
                    No tasks linked to this opportunity
                  </Typography>
                </Box>
              )}
            </Box>
          )}

          {/* Automation Tab */}
          {currentTab === 5 && (
            <Box>
              {enrollments.length > 0 ? (
                <>
                  {enrollments.map((enrollment) => (
                    <Paper key={enrollment.id} variant="outlined" sx={{ p: 2, mb: 2 }}>
                      {/* Enrollment Header */}
                      <Box display="flex" justifyContent="space-between" alignItems="center" mb={1}>
                        <Box display="flex" alignItems="center" gap={1}>
                          <AutoAwesome fontSize="small" color="primary" />
                          <Typography variant="subtitle1" fontWeight={600}>
                            {enrollment.sequence_name}
                          </Typography>
                          <Chip
                            label={enrollment.status}
                            size="small"
                            color={
                              enrollment.status === 'active' ? 'primary' :
                              enrollment.status === 'paused' ? 'warning' :
                              enrollment.status === 'completed' ? 'success' :
                              enrollment.status === 'replied' ? 'info' : 'default'
                            }
                          />
                          {replies.filter(r => r.enrollment_id === enrollment.id).length > 0 && (
                            <Chip
                              icon={<Reply />}
                              label={`${replies.filter(r => r.enrollment_id === enrollment.id).length} ${replies.filter(r => r.enrollment_id === enrollment.id).length === 1 ? 'reply' : 'replies'}`}
                              size="small"
                              color="info"
                              variant="outlined"
                            />
                          )}
                        </Box>
                        <Box sx={{ display: canEdit ? undefined : 'none' }}>
                          {enrollment.status === 'active' && (
                            <Button
                              size="small"
                              startIcon={<Pause />}
                              onClick={async (e) => {
                                e.stopPropagation();
                                await ApiService.pauseEnrollment(enrollment.id);
                                loadTabData(5);
                              }}
                            >
                              Pause
                            </Button>
                          )}
                          {enrollment.status === 'paused' && (
                            <Button
                              size="small"
                              startIcon={<PlayArrow />}
                              color="success"
                              onClick={async (e) => {
                                e.stopPropagation();
                                await ApiService.resumeEnrollment(enrollment.id);
                                loadTabData(5);
                              }}
                            >
                              Resume
                            </Button>
                          )}
                          {(enrollment.status === 'active' || enrollment.status === 'paused') && (
                            <Button
                              size="small"
                              startIcon={<Cancel />}
                              color="error"
                              onClick={async (e) => {
                                e.stopPropagation();
                                await ApiService.cancelEnrollment(enrollment.id);
                                loadTabData(5);
                              }}
                            >
                              Cancel
                            </Button>
                          )}
                        </Box>
                      </Box>

                      {/* Enrollment Info */}
                      <Box display="flex" gap={3} mb={2}>
                        <Typography variant="body2" color="text.secondary">
                          Contact: {enrollment.contact_name}
                        </Typography>
                        <Typography variant="body2" color="text.secondary">
                          Enrolled: {formatDate(enrollment.enrolled_at)}
                        </Typography>
                        <Typography variant="body2" color="text.secondary">
                          Step {enrollment.current_step} of {enrollment.total_steps}
                        </Typography>
                        {enrollment.pause_reason && (
                          <Typography variant="body2" color="text.secondary">
                            Pause reason: {enrollment.pause_reason.replace(/_/g, ' ')}
                          </Typography>
                        )}
                      </Box>

                      {/* Step Executions */}
                      {enrollment.step_executions && enrollment.step_executions.length > 0 && (
                        <TableContainer>
                          <Table size="small">
                            <TableHead>
                              <TableRow>
                                <TableCell>Step</TableCell>
                                <TableCell>Type</TableCell>
                                <TableCell>Scheduled</TableCell>
                                <TableCell>Executed</TableCell>
                                <TableCell>Status</TableCell>
                              </TableRow>
                            </TableHead>
                            <TableBody>
                              {Array.from(enrollment.step_executions)
                                .sort((a: ProspectStepExecution, b: ProspectStepExecution) => a.step_number - b.step_number)
                                .map((exec: ProspectStepExecution) => (
                                <TableRow key={exec.id}>
                                  <TableCell>{exec.step_number}</TableCell>
                                  <TableCell>
                                    <Box display="flex" alignItems="center" gap={0.5}>
                                      {exec.action_type === 'email' || exec.action_type === 'ai_email' ? (
                                        <Email fontSize="small" color="action" />
                                      ) : exec.action_type === 'task' ? (
                                        <Phone fontSize="small" color="action" />
                                      ) : (
                                        <TrendingUp fontSize="small" color="action" />
                                      )}
                                      {exec.action_type === 'ai_email' ? 'AI Email' :
                                       exec.action_type === 'email' ? 'Email' :
                                       exec.action_type === 'task' ? 'Task' :
                                       exec.action_type === 'stage_update' ? 'Stage Update' : exec.action_type}
                                    </Box>
                                  </TableCell>
                                  <TableCell>{formatDate(exec.scheduled_for)}</TableCell>
                                  <TableCell>{exec.executed_at ? formatDate(exec.executed_at) : '—'}</TableCell>
                                  <TableCell>
                                    <Chip
                                      label={exec.status === 'pending_approval' ? 'Pending Approval' : exec.status}
                                      size="small"
                                      color={
                                        exec.status === 'sent' ? 'success' :
                                        exec.status === 'pending_approval' ? 'warning' :
                                        exec.status === 'failed' ? 'error' :
                                        exec.status === 'pending' ? 'default' : 'default'
                                      }
                                    />
                                  </TableCell>
                                </TableRow>
                              ))}
                            </TableBody>
                          </Table>
                        </TableContainer>
                      )}

                      {/* Replies Section */}
                      {replies.filter(r => r.enrollment_id === enrollment.id).length > 0 && (
                        <Box mt={2}>
                          <Typography variant="subtitle2" gutterBottom sx={{ display: 'flex', alignItems: 'center', gap: 0.5 }}>
                            <Reply fontSize="small" /> Replies Detected
                          </Typography>
                          {replies
                            .filter(r => r.enrollment_id === enrollment.id)
                            .map((reply) => (
                            <Paper key={reply.id} variant="outlined" sx={{ p: 1.5, mb: 1, bgcolor: 'grey.50' }}>
                              <Box display="flex" justifyContent="space-between" alignItems="center" mb={0.5}>
                                <Box display="flex" alignItems="center" gap={1}>
                                  <Typography variant="body2" fontWeight={600}>
                                    {reply.from_email}
                                  </Typography>
                                  <Chip
                                    label={reply.classification.replace(/_/g, ' ')}
                                    size="small"
                                    color={
                                      reply.classification === 'interested' || reply.classification === 'meeting_request' ? 'success' :
                                      reply.classification === 'not_interested' ? 'error' :
                                      reply.classification === 'question' || reply.classification === 'objection' ? 'warning' :
                                      reply.classification === 'out_of_office' ? 'info' : 'default'
                                    }
                                  />
                                  {reply.needs_human_review && (
                                    <Chip label="Needs Review" size="small" color="warning" variant="outlined" />
                                  )}
                                </Box>
                                <Typography variant="caption" color="text.secondary">
                                  {formatDate(reply.received_at)}
                                </Typography>
                              </Box>
                              <Typography variant="body2" color="text.secondary" noWrap>
                                {reply.subject}
                              </Typography>
                            </Paper>
                          ))}
                        </Box>
                      )}
                    </Paper>
                  ))}
                </>
              ) : (
                <Box textAlign="center" py={4}>
                  <Typography variant="body1" color="text.secondary">
                    No automation sequences for this opportunity
                  </Typography>
                </Box>
              )}
            </Box>
          )}
        </Box>
      </Paper>

      {/* Edit Opportunity Dialog */}
      <OpportunityForm
        open={editDialogOpen}
        onClose={() => setEditDialogOpen(false)}
        onSave={handleEditSave}
        opportunity={opportunity}
        mode="edit"
      />

      {/* Log Activity Dialog */}
      <ActivityForm
        open={activityDialogOpen}
        onClose={() => setActivityDialogOpen(false)}
        onSave={handleActivitySaved}
        opportunity={opportunity}
        mode="create"
      />

      {/* Delete Confirmation Dialog */}
      <Dialog open={deleteDialogOpen} onClose={() => setDeleteDialogOpen(false)}>
        <DialogTitle>Confirm Delete</DialogTitle>
        <DialogContent>
          <Typography>
            Are you sure you want to delete "{opportunity.name}"? This action cannot be undone.
          </Typography>
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setDeleteDialogOpen(false)}>Cancel</Button>
          <Button onClick={handleDelete} color="error" variant="contained">Delete</Button>
        </DialogActions>
      </Dialog>
    </Box>
  );
};

export default OpportunityDetail;
