import React from 'react';
import { Chip } from '@mui/material';
import { PersonAddAlt1 } from '@mui/icons-material';

/** The customer opened the Beat Breeze account online; nobody on our team did. */
const SelfSignupChip: React.FC = () => (
  <Chip label="Self sign-up" size="small" color="info" variant="outlined" icon={<PersonAddAlt1 />} />
);

export default SelfSignupChip;
