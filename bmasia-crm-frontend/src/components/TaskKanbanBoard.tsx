import React, { useState } from 'react';
import { DragDropContext, Draggable, Droppable, DropResult } from 'react-beautiful-dnd';
import { Avatar, Box, Button, Chip, IconButton, ListItemIcon, ListItemText, Menu, MenuItem, Paper, Tooltip, Typography } from '@mui/material';
import { DeleteOutline, EditOutlined, MoreVert } from '@mui/icons-material';
import { Task } from '../types';
import { initialsOf, statusTone } from '../theme';
import { dueLabel } from '../utils/taskList';

interface TaskKanbanBoardProps {
  tasks: Task[];
  onTaskClick: (task: Task) => void;
  onTaskEdit: (task: Task) => void;
  onTaskDelete: (task: Task) => void;
  onTaskStatusChange: (taskId: string, newStatus: Task['status']) => void;
}

// Cancelled tasks are in the list view; a column for them would only fill up.
const COLUMNS: Task['status'][] = ['To Do', 'In Progress', 'On Hold', 'Done'];
const FIRST_CARDS = 25;

const TaskCard: React.FC<{ task: Task; index: number; onOpen: () => void; onMenu: (anchor: HTMLElement) => void }> = ({ task, index, onOpen, onMenu }) => {
  const due = dueLabel(task);
  return (
    <Draggable draggableId={task.id} index={index}>
      {(provided, snapshot) => (
        <Paper
          ref={provided.innerRef}
          {...provided.draggableProps}
          {...provided.dragHandleProps}
          onClick={onOpen}
          onKeyDown={(e) => { if (e.key === 'Enter') onOpen(); }}
          elevation={snapshot.isDragging ? 6 : 0}
          variant={snapshot.isDragging ? 'elevation' : 'outlined'}
          sx={{ p: 1.5, mb: 1, cursor: 'pointer', '&:hover': { borderColor: 'text.secondary' } }}
        >
          <Box sx={{ display: 'flex', alignItems: 'flex-start', gap: 0.5 }}>
            <Typography sx={{ flex: 1, minWidth: 0, fontWeight: 600, fontSize: '0.875rem', overflowWrap: 'anywhere' }}>{task.title}</Typography>
            <IconButton
              size="small" sx={{ mt: -0.5, mr: -0.75 }} aria-label={`More actions for ${task.title}`}
              onClick={(e) => { e.stopPropagation(); onMenu(e.currentTarget); }}
            >
              <MoreVert fontSize="small" />
            </IconButton>
          </Box>
          <Typography variant="body2" color="text.secondary" noWrap>{task.company_name}</Typography>
          <Box sx={{ display: 'flex', alignItems: 'flex-end', gap: 1, mt: 1 }}>
            <Box sx={{ display: 'flex', flexWrap: 'wrap', gap: 0.5, flex: 1, minWidth: 0 }}>
              {due && <Chip size="small" label={due.tone === 'error' ? `Overdue · ${due.text}` : due.text} color={due.tone} />}
              {(task.priority === 'High' || task.priority === 'Urgent') && (
                <Chip size="small" variant="outlined" label={task.priority} color={statusTone(task.priority)} />
              )}
            </Box>
            <Tooltip title={task.assigned_to_name || 'Unassigned'}>
              <Avatar sx={{ width: 24, height: 24, fontSize: '0.6875rem' }}>{task.assigned_to_name ? initialsOf(task.assigned_to_name) : '?'}</Avatar>
            </Tooltip>
          </Box>
        </Paper>
      )}
    </Draggable>
  );
};

const TaskKanbanBoard: React.FC<TaskKanbanBoardProps> = ({ tasks, onTaskClick, onTaskEdit, onTaskDelete, onTaskStatusChange }) => {
  const [menu, setMenu] = useState<{ anchor: HTMLElement; task: Task } | null>(null);
  const [expanded, setExpanded] = useState<string[]>([]);

  const handleDragEnd = ({ destination, draggableId }: DropResult) => {
    const task = tasks.find((t) => t.id === draggableId);
    const status = destination?.droppableId as Task['status'] | undefined;
    if (task && status && task.status !== status) onTaskStatusChange(task.id, status);
  };
  const pick = (action: (task: Task) => void) => () => { if (menu) action(menu.task); setMenu(null); };

  return (
    <DragDropContext onDragEnd={handleDragEnd}>
      <Box sx={{ display: 'grid', gridTemplateColumns: 'repeat(4, minmax(240px, 1fr))', gap: 1.5, p: 2, overflowX: 'auto' }}>
        {COLUMNS.map((status) => {
          const inColumn = tasks.filter((task) => task.status === status);
          const shown = expanded.includes(status) ? inColumn : inColumn.slice(0, FIRST_CARDS);
          return (
            <Box key={status} component="section" aria-label={`${status}, ${inColumn.length} tasks`} sx={{ bgcolor: 'action.hover', borderRadius: 2, p: 1, minWidth: 0 }}>
              <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, px: 0.5, pb: 1 }}>
                <Typography variant="subtitle2" component="h2" sx={{ fontWeight: 600 }}>{status}</Typography>
                <Chip size="small" label={inColumn.length} />
              </Box>
              <Droppable droppableId={status}>
                {(provided, snapshot) => (
                  <Box ref={provided.innerRef} {...provided.droppableProps} sx={{ minHeight: 160, borderRadius: 1, bgcolor: snapshot.isDraggingOver ? 'action.selected' : undefined }}>
                    {shown.map((task, index) => (
                      <TaskCard key={task.id} task={task} index={index} onOpen={() => onTaskClick(task)} onMenu={(anchor) => setMenu({ anchor, task })} />
                    ))}
                    {provided.placeholder}
                    {inColumn.length === 0 && (
                      <Typography variant="body2" color="text.secondary" sx={{ textAlign: 'center', py: 4 }}>No tasks here</Typography>
                    )}
                  </Box>
                )}
              </Droppable>
              {shown.length < inColumn.length && (
                <Button size="small" fullWidth onClick={() => setExpanded((all) => [...all, status])}>Show {inColumn.length - shown.length} more</Button>
              )}
            </Box>
          );
        })}
      </Box>
      <Menu anchorEl={menu?.anchor} open={Boolean(menu)} onClose={() => setMenu(null)}>
        <MenuItem onClick={pick(onTaskEdit)}><ListItemIcon><EditOutlined fontSize="small" /></ListItemIcon><ListItemText>Edit</ListItemText></MenuItem>
        {COLUMNS.filter((status) => status !== menu?.task.status).map((status) => (
          <MenuItem key={status} onClick={pick((task) => onTaskStatusChange(task.id, status))}><ListItemText inset>Move to {status}</ListItemText></MenuItem>
        ))}
        <MenuItem onClick={pick(onTaskDelete)} sx={{ color: 'error.main' }}>
          <ListItemIcon sx={{ color: 'inherit' }}><DeleteOutline fontSize="small" /></ListItemIcon><ListItemText>Delete</ListItemText>
        </MenuItem>
      </Menu>
    </DragDropContext>
  );
};

export default TaskKanbanBoard;
