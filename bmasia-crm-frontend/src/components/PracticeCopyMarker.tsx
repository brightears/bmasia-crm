import React from 'react';
import { Box } from '@mui/material';

/**
 * A label on every page of the local practice copy (docs/local-demo.md), so nobody takes it for
 * the live CRM. Shown only in a build made with REACT_APP_PRACTICE_COPY=true. Clicks go through it.
 */
const PracticeCopyMarker: React.FC = () => {
  const on = process.env.REACT_APP_PRACTICE_COPY === 'true';
  React.useEffect(() => {
    if (on) document.title = 'PRACTICE COPY - BMAsia CRM';
  }, [on]);
  if (!on) return null;
  return (
    <Box
      role="note"
      sx={{
        position: 'fixed', inset: 0, zIndex: 2000, pointerEvents: 'none', border: '4px solid #C62828',
        display: 'flex', alignItems: 'flex-end', justifyContent: 'center',
      }}
    >
      <Box sx={{ bgcolor: '#C62828', color: '#fff', px: 2, py: 0.5, fontWeight: 700, fontSize: 14, borderRadius: '8px 8px 0 0' }}>
        PRACTICE COPY: invented clients, nothing is sent
      </Box>
    </Box>
  );
};

export default PracticeCopyMarker;
