import React, { useEffect, useState } from 'react';
import { Box, Button, Chip, Link, Skeleton, Table, TableBody, TableCell, TableContainer, TableHead, TableRow, Typography } from '@mui/material';
import { formatDistanceToNow } from 'date-fns';
import { Link as RouterLink, useNavigate, useParams } from 'react-router-dom';
import { ConfirmDialog, DetailField, EmptyState, PageHeader, ProductChip, SectionCard } from '../components/ui';
import ApiService from '../services/api';
import { formatDate, formatDateTime, statusTone } from '../theme';
import { ContractZone, Ticket, Zone } from '../types';
import { logApiError } from '../utils/logApiError';
import { labelOf, TICKET_PRIORITIES, TICKET_STATUSES, ticketTone } from '../utils/tickets';
import { zoneStatusLabel, zoneTone } from '../utils/zones';

const hideBelowSm = { display: { xs: 'none', sm: 'table-cell' } };

const ZoneDetail: React.FC = () => {
  const { id } = useParams<{ id: string }>();
  const navigate = useNavigate();
  const [zone, setZone] = useState<Zone | null>(null);
  const [contracts, setContracts] = useState<ContractZone[]>([]);
  const [tickets, setTickets] = useState<Ticket[]>([]);
  const [loading, setLoading] = useState(true);
  const [confirmDelete, setConfirmDelete] = useState(false);

  useEffect(() => {
    if (!id) return;
    let cancelled = false;
    setLoading(true);
    Promise.all([
      ApiService.getZone(id),
      ApiService.getZoneContracts(id),
      ApiService.getTickets({ zone: id, page_size: 50 }).catch(() => ({ results: [] })),
    ])
      .then(([zoneData, contractsData, ticketsData]) => {
        if (cancelled) return;
        setZone(zoneData);
        // The current contracts first, then the most recent ones.
        setContracts([...contractsData].sort((a, b) =>
          Number(b.is_active) - Number(a.is_active) || (b.end_date || b.start_date).localeCompare(a.end_date || a.start_date)));
        setTickets(ticketsData.results || []);
      })
      .catch((err) => { if (!cancelled) { logApiError('Zone load error:', err); setZone(null); } })
      .finally(() => { if (!cancelled) setLoading(false); });
    return () => { cancelled = true; };
  }, [id]);

  if (loading) {
    return (
      <Box>
        <Skeleton width={280} height={48} />
        <Skeleton width={200} sx={{ mb: 3 }} />
        <Skeleton variant="rounded" height={220} />
      </Box>
    );
  }
  if (!zone) {
    return (
      <EmptyState
        title="This zone could not be opened" description="It may have been deleted, or you may not have access to it."
        action={<Button variant="contained" onClick={() => navigate('/zones')}>Back to music zones</Button>}
      />
    );
  }

  return (
    <Box>
      <PageHeader
        breadcrumbs={[{ label: 'Music zones', to: '/zones' }, { label: zone.name }]}
        title={zone.name}
        subtitle={<Link component={RouterLink} to={`/companies/${zone.company}`} color="inherit" underline="hover">{zone.company_name}</Link>}
        meta={
          <>
            <Chip size="small" label={zoneStatusLabel(zone.status)} color={zoneTone(zone.status)} />
            <ProductChip value={zone.platform} />
            {zone.is_orphaned && <Chip size="small" label="Orphaned" color="error" variant="outlined" />}
          </>
        }
        actions={
          <>
            <Button color="error" onClick={() => setConfirmDelete(true)}>Delete</Button>
            <Button variant="outlined" onClick={() => navigate(`/tickets/new?company=${zone.company}&zone=${zone.id}`)}>New ticket</Button>
            <Button variant="contained" onClick={() => navigate(`/zones/${id}/edit`)}>Edit</Button>
          </>
        }
      />

      <Box sx={{ display: 'grid', gap: 2.5 }}>
        <SectionCard title="Details">
          <Box sx={{ display: 'grid', gridTemplateColumns: { xs: 'repeat(2, minmax(0, 1fr))', md: 'repeat(4, minmax(0, 1fr))' }, gap: 2 }}>
            <DetailField label="Device">{zone.device_name}</DetailField>
            {zone.platform === 'soundtrack' && (
              <>
                <DetailField label="Soundtrack zone ID">{zone.soundtrack_zone_id}</DetailField>
                <DetailField label="Last checked" empty="Never">
                  {zone.last_api_sync && `${formatDistanceToNow(new Date(zone.last_api_sync), { addSuffix: true })} (${formatDateTime(zone.last_api_sync)})`}
                </DetailField>
              </>
            )}
            <DetailField label="Added">{formatDate(zone.created_at)}</DetailField>
          </Box>
          {zone.notes && <Box sx={{ mt: 2 }}><DetailField label="Notes"><Box sx={{ whiteSpace: 'pre-wrap' }}>{zone.notes}</Box></DetailField></Box>}
        </SectionCard>

        <SectionCard title="Contracts" subtitle="Contracts this zone is or was part of." disablePadding>
          {contracts.length === 0 ? (
            <EmptyState compact title="No contracts" description="Link this zone from the contract it belongs to." />
          ) : (
            <TableContainer sx={{ borderRadius: 0 }}>
              <Table aria-label="Contracts">
                <TableHead><TableRow><TableCell>Contract</TableCell><TableCell>From</TableCell><TableCell>To</TableCell><TableCell sx={hideBelowSm}>In this contract</TableCell></TableRow></TableHead>
                <TableBody>
                  {contracts.map((link) => (
                    <TableRow key={link.id} hover sx={{ cursor: 'pointer' }} onClick={() => navigate(`/contracts/${link.contract}`)}>
                      <TableCell>
                        <Typography sx={{ fontWeight: 600, fontSize: '0.875rem' }}>{link.contract_number}</Typography>
                        {link.notes && <Typography variant="body2" color="text.secondary">{link.notes}</Typography>}
                      </TableCell>
                      <TableCell>{formatDate(link.start_date)}</TableCell>
                      <TableCell>{formatDate(link.end_date)}</TableCell>
                      <TableCell sx={hideBelowSm}><Chip size="small" label={link.is_active ? 'Active' : 'Ended'} color={link.is_active ? 'success' : 'default'} /></TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </TableContainer>
          )}
        </SectionCard>

        <SectionCard title="Tickets" disablePadding>
          {tickets.length === 0 ? (
            <EmptyState compact title="No tickets for this zone" description="Problems reported for this zone show here." />
          ) : (
            <TableContainer sx={{ borderRadius: 0 }}>
              <Table aria-label="Tickets">
                <TableHead><TableRow><TableCell>Ticket</TableCell><TableCell>Status</TableCell><TableCell sx={hideBelowSm}>Priority</TableCell><TableCell sx={hideBelowSm}>Created</TableCell></TableRow></TableHead>
                <TableBody>
                  {tickets.map((ticket) => (
                    <TableRow key={ticket.id} hover sx={{ cursor: 'pointer' }} onClick={() => navigate(`/tickets/${ticket.id}`)}>
                      <TableCell>
                        <Typography sx={{ fontWeight: 600, fontSize: '0.875rem', overflowWrap: 'anywhere' }}>{ticket.subject}</Typography>
                        <Typography variant="body2" color="text.secondary">{ticket.ticket_number}</Typography>
                      </TableCell>
                      <TableCell><Chip size="small" label={labelOf(TICKET_STATUSES, ticket.status)} color={ticketTone(ticket.status)} /></TableCell>
                      <TableCell sx={hideBelowSm}><Chip size="small" variant="outlined" label={labelOf(TICKET_PRIORITIES, ticket.priority)} color={statusTone(ticket.priority)} /></TableCell>
                      <TableCell sx={hideBelowSm}>{formatDate(ticket.created_at)}</TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </TableContainer>
          )}
        </SectionCard>
      </Box>

      <ConfirmDialog
        open={confirmDelete} title="Delete this zone?" confirmLabel="Delete" destructive onClose={() => setConfirmDelete(false)}
        onConfirm={async () => { await ApiService.deleteZone(zone.id); navigate('/zones'); }}
      >
        “{zone.name}” of {zone.company_name} will be removed. This cannot be undone.
      </ConfirmDialog>
    </Box>
  );
};

export default ZoneDetail;
