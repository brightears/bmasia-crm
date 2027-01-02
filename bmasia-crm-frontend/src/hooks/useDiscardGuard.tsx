import React, { useEffect, useRef, useState } from 'react';
import { ConfirmDialog } from '../components/ui';

/**
 * Keeps a long form from losing typed work: a click beside the window does nothing, and Cancel, the close button
 * and Escape ask first once something was changed. Choices in menus and calendars count too.
 * A form that knows exactly what differs from what was stored passes `changed`, which then decides alone.
 */
export const useDiscardGuard = (open: boolean, onClose: () => void, changed?: () => boolean) => {
  const touched = useRef(false);
  const [asking, setAsking] = useState(false);
  // A form that closes, e.g. because a save has worked, takes its question with it.
  useEffect(() => { if (open) touched.current = false; else setAsking(false); }, [open]);

  const requestClose = () => { if (changed ? changed() : touched.current) setAsking(true); else onClose(); };
  return {
    requestClose,
    onDialogClose: (_event: unknown, reason: string) => { if (reason !== 'backdropClick') requestClose(); },
    contentProps: {
      onChangeCapture: () => { touched.current = true; },
      onClickCapture: (event: React.MouseEvent) => {
        if ((event.target as HTMLElement).closest('button, [role="option"], [role="gridcell"]')) touched.current = true;
      },
    },
    question: (
      <ConfirmDialog open={open && asking} title="Discard your changes?" confirmLabel="Discard" cancelLabel="Keep Editing" destructive onConfirm={async () => onClose()} onClose={() => setAsking(false)}>
        What you changed in this window is not saved.
      </ConfirmDialog>
    ),
  };
};
