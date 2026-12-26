import React from 'react';
import { Button, Paper } from '@mui/material';
import { SearchOff } from '@mui/icons-material';
import { useNavigate } from 'react-router-dom';
import { EmptyState } from '../components/ui';
import { useAuth } from '../contexts/AuthContext';
import { homePath, isOwner } from '../utils/access';

/** Shown for any address the app does not know, instead of an empty page. */
const NotFoundPage: React.FC = () => {
  const navigate = useNavigate();
  const { user } = useAuth();
  const home = isOwner(user) ? 'Sales overview' : 'Today';
  return (
    <Paper>
      <EmptyState
        icon={<SearchOff />}
        title="This page does not exist"
        description={`The link may be old or mistyped. Use the menu, or go back to ${home}.`}
        action={
          <Button variant="contained" onClick={() => navigate(homePath(user))}>
            Go to {home}
          </Button>
        }
      />
    </Paper>
  );
};

export default NotFoundPage;
