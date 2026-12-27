import React from 'react';
import { Box, Link, Typography } from '@mui/material';
import { Link as RouterLink } from 'react-router-dom';
import { DetailField, SectionCard } from './ui';
import { formatDateTime } from '../theme';
import { TicketCase } from '../types';
import { toldText } from '../utils/tickets';

/** Only web addresses become links; the server checks the same when the case is opened. */
const isWebLink = (url: string) => /^https?:\/\//i.test(url);

/**
 * For a ticket opened from a finding: who holds it, why, and what it is based on. Quotes and
 * summaries can come from outside emails, so they are shown as plain text.
 */
const TicketCaseCard: React.FC<{ item: TicketCase }> = ({ item }) => {
  const told = toldText(item);
  return (
    <SectionCard title="Case">
      <Box sx={{ display: 'grid', gap: 2 }}>
        <DetailField label="Held by">
          {item.agent ? `${item.agent_name} (AI agent)` : item.person_name}
          {item.agent && item.person && <Typography variant="body2" color="text.secondary">{item.person_name} is the person behind it</Typography>}
        </DetailField>
        <DetailField label="Why it is here">
          {item.reason}
          {told && <Typography variant="body2" color="text.secondary" sx={{ mt: 0.5 }}>{told}</Typography>}
        </DetailField>
        {item.previous_ticket && (
          <DetailField label="Earlier case">
            <Link component={RouterLink} to={`/tickets/${item.previous_ticket.id}`} color="inherit">{item.previous_ticket.ticket_number}</Link>
          </DetailField>
        )}
        {item.evidence && item.evidence.length > 0 && (
          <DetailField label="Based on">
            <Box component="ul" sx={{ listStyle: 'none', p: 0, m: 0, display: 'grid', gap: 1.5 }}>
              {item.evidence.map((row) => (
                <Box component="li" key={row.id} sx={{ borderLeft: 3, borderColor: 'divider', pl: 1.5 }}>
                  <Typography variant="body2" sx={{ fontWeight: 600 }}>
                    {row.source}{row.occurred_at && `, ${formatDateTime(row.occurred_at)}`}
                  </Typography>
                  {row.quote && <Typography variant="body2">“{row.quote}”</Typography>}
                  {row.summary && <Typography variant="body2" color="text.secondary" sx={{ whiteSpace: 'pre-wrap' }}>{row.summary}</Typography>}
                  {isWebLink(row.source_url) && (
                    <Link href={row.source_url} target="_blank" rel="noopener noreferrer" variant="body2" color="inherit">Open the source</Link>
                  )}
                </Box>
              ))}
            </Box>
          </DetailField>
        )}
      </Box>
    </SectionCard>
  );
};

export default TicketCaseCard;
