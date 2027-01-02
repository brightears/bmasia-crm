import React, { useEffect, useState } from 'react';
import { Alert, Link } from '@mui/material';
import ApiService from '../services/api';

/** Who an email from this window comes from, as the server will send it. Shown before sending. */
const MailSender: React.FC<{ sx?: object }> = ({ sx }) => {
  const [sender, setSender] = useState<{ from_email: string; own_mailbox: boolean } | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let current = true;
    (async () => {
      try {
        const answer = await ApiService.getMailSender();
        if (current) (answer?.from_email ? setSender(answer) : setFailed(true));
      } catch {
        if (current) setFailed(true);
      }
    })();
    return () => { current = false; };
  }, []);

  if (failed) return <Alert severity="warning" sx={sx}>The sending address could not be loaded, so it is not known who this email will come from.</Alert>;
  if (!sender) return <Alert severity="info" sx={sx}>Loading the sending address…</Alert>;
  return sender.own_mailbox
    ? <Alert severity="info" sx={sx}>Sent from your own mailbox: <strong>{sender.from_email}</strong></Alert>
    : (
      <Alert severity="warning" sx={{ overflowWrap: 'anywhere', ...sx }}>
        Sent from <strong>{sender.from_email}</strong>, not from you: you have no mailbox set up in the CRM.
        Replies go to that address. You can add your mailbox on your <Link href="/profile">profile page</Link>.
      </Alert>
    );
};

export default MailSender;
