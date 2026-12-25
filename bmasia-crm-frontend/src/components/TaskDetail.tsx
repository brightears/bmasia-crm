import React, { useState } from 'react';
import {
  Alert, Avatar, Box, Button, Chip, Dialog, DialogActions, DialogContent, DialogTitle, FormControl, IconButton, InputLabel, Link,
  MenuItem, Select, TextField, Typography,
} from '@mui/material';
import { Close } from '@mui/icons-material';
import { Link as RouterLink } from 'react-router-dom';
import { formatDistanceToNow } from 'date-fns';
import { Task } from '../types';
import ApiService from '../services/api';
import { formatDate, initialsOf, statusTone } from '../theme';
import { apiErrorMessage, logApiError } from '../utils/logApiError';
import { dueLabel, TASK_STATUSES } from '../utils/taskList';
import { DetailField } from './ui';

interface TaskDetailProps {
  open: boolean;
  onClose: () => void;
  task: Task;
  onEdit: () => void;
  onDelete: () => void;
  onStatusChange: (taskId: string, newStatus: Task['status']) => void;
  onTaskUpdate: (task: Task) => void;
}

const TaskDetail: React.FC<TaskDetailProps> = ({ open, onClose, task, onEdit, onDelete, onStatusChange, onTaskUpdate }) => {
  const [comment, setComment] = useState('');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const due = dueLabel(task);

  const addComment = async () => {
    setSaving(true);
    setError('');
    try {
      await ApiService.addTaskComment(task.id, comment.trim());
      setComment('');
      onTaskUpdate(await ApiService.getTask(task.id));
    } catch (err) {
      logApiError('Error adding comment:', err);
      setError(apiErrorMessage(err, 'The comment could not be saved.'));
    } finally {
      setSaving(false);
    }
  };

  const recordLink = (to: string, text?: string) => (
    <Link component={RouterLink} to={to} underline="hover" color="inherit" sx={{ fontWeight: 500 }}>{text}</Link>
  );

  return (
    <Dialog open={open} onClose={onClose} maxWidth="md" fullWidth aria-labelledby="task-title">
      <DialogTitle component="div" sx={{ display: 'flex', alignItems: 'flex-start', gap: 1 }}>
        <Box sx={{ flex: 1, minWidth: 0 }}>
          <Typography id="task-title" variant="h6" component="h2" sx={{ overflowWrap: 'anywhere' }}>{task.title}</Typography>
          <Box sx={{ display: 'flex', flexWrap: 'wrap', gap: 1, mt: 1 }}>
            <Chip size="small" label={task.priority} color={statusTone(task.priority)} variant="outlined" />
            {task.task_type && <Chip size="small" label={task.task_type} variant="outlined" />}
            {due?.tone === 'error' && <Chip size="small" label="Overdue" color="error" />}
          </Box>
        </Box>
        <IconButton onClick={onClose} aria-label="Close"><Close /></IconButton>
      </DialogTitle>

      <DialogContent dividers>
        <Box sx={{ display: 'grid', gridTemplateColumns: { xs: '1fr', sm: 'repeat(2, 1fr)', md: 'repeat(3, 1fr)' }, gap: 2 }}>
          <FormControl size="small" fullWidth>
            <InputLabel id="task-status">Status</InputLabel>
            <Select labelId="task-status" label="Status" value={task.status} onChange={(e) => onStatusChange(task.id, e.target.value as Task['status'])}>
              {TASK_STATUSES.map((status) => <MenuItem key={status} value={status}>{status}</MenuItem>)}
            </Select>
          </FormControl>
          <DetailField label="Due">{due?.text}</DetailField>
          <DetailField label="Assignee">{task.assigned_to_name || 'Unassigned'}</DetailField>
          <DetailField label="Company">{recordLink(`/companies/${task.company}`, task.company_name)}</DetailField>
          {task.related_opportunity && <DetailField label="Opportunity">{recordLink(`/opportunities/${task.related_opportunity}`, task.related_opportunity_name)}</DetailField>}
          {task.related_contract && <DetailField label="Contract">{recordLink(`/contracts/${task.related_contract}`, task.related_contract_number)}</DetailField>}
          {task.related_contact && <DetailField label="Contact">{task.related_contact_name}</DetailField>}
          <DetailField label="Created">{`${formatDate(task.created_at)}${task.created_by_name ? ` by ${task.created_by_name}` : ''}`}</DetailField>
          {task.completed_at && <DetailField label="Completed">{formatDate(task.completed_at)}</DetailField>}
        </Box>

        <Typography variant="subtitle2" component="h3" sx={{ mt: 3, mb: 0.5 }}>Description</Typography>
        <Typography variant="body2" color={task.description ? 'text.primary' : 'text.secondary'} sx={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }}>
          {task.description || 'No description.'}
        </Typography>

        <Typography variant="subtitle2" component="h3" sx={{ mt: 3, mb: 1 }}>Comments</Typography>
        {(task.comments || []).map((item) => (
          <Box key={item.id} sx={{ display: 'flex', gap: 1.5, mb: 2 }}>
            <Avatar sx={{ width: 32, height: 32, fontSize: '0.75rem' }}>{initialsOf(item.user_name)}</Avatar>
            <Box sx={{ minWidth: 0 }}>
              <Typography variant="body2">
                <strong>{item.user_name}</strong>{' '}
                <Box component="span" sx={{ color: 'text.secondary' }}>{formatDistanceToNow(new Date(item.created_at), { addSuffix: true })}</Box>
              </Typography>
              <Typography variant="body2" sx={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }}>{item.comment}</Typography>
            </Box>
          </Box>
        ))}
        {error && <Alert severity="error" sx={{ mb: 1 }}>{error}</Alert>}
        <TextField
          fullWidth multiline minRows={2} placeholder="Add a comment" inputProps={{ 'aria-label': 'Add a comment' }}
          value={comment} onChange={(e) => setComment(e.target.value)} disabled={saving}
        />
        <Box sx={{ display: 'flex', justifyContent: 'flex-end', mt: 1 }}>
          <Button size="small" variant="outlined" onClick={addComment} disabled={saving || !comment.trim()}>{saving ? 'Saving…' : 'Add comment'}</Button>
        </Box>
      </DialogContent>

      <DialogActions>
        <Button color="error" onClick={onDelete} sx={{ mr: 'auto' }}>Delete</Button>
        <Button onClick={onClose}>Close</Button>
        <Button variant="contained" onClick={onEdit}>Edit</Button>
      </DialogActions>
    </Dialog>
  );
};

export default TaskDetail;
