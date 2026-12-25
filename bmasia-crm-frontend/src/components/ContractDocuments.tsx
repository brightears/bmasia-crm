import React, { useState, useEffect } from 'react';
import {
  Alert, Box, Button, Checkbox, Chip, CircularProgress, Dialog, DialogActions, DialogContent, DialogTitle, FormControl, FormControlLabel, IconButton,
  InputLabel, MenuItem, Select, Skeleton, Stack, TextField, Typography,
} from '@mui/material';
import { Close, DeleteOutline, Download, Upload } from '@mui/icons-material';
import { DatePicker } from '@mui/x-date-pickers/DatePicker';
import { LocalizationProvider } from '@mui/x-date-pickers/LocalizationProvider';
import { AdapterDateFns } from '@mui/x-date-pickers/AdapterDateFns';
import { ContractDocument } from '../types';
import ApiService from '../services/api';
import { formatDate } from '../theme';
import { ConfirmDialog, SectionCard } from './ui';
import { logApiError } from '../utils/logApiError';
import { formatCalendarDate } from '../utils/calendarDate';

interface ContractDocumentsProps {
  contractId: string;
}

const DOCUMENT_TYPES = [
  { value: 'generated', label: 'Generated Contract' },
  { value: 'principal_terms', label: 'Principal Terms' },
  { value: 'attachment_a', label: 'Attachment A' },
  { value: 'exhibit_d', label: 'Exhibit D' },
  { value: 'master_agreement', label: 'Master Agreement' },
  { value: 'participation_agreement', label: 'Participation Agreement' },
  { value: 'standard_terms', label: 'Standard Terms' },
  { value: 'insurance', label: 'Insurance Documents' },
  { value: 'other', label: 'Other' },
];

const ContractDocuments: React.FC<ContractDocumentsProps> = ({ contractId }) => {
  const [documents, setDocuments] = useState<ContractDocument[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [uploadDialogOpen, setUploadDialogOpen] = useState(false);
  const [deleteConfirmOpen, setDeleteConfirmOpen] = useState(false);
  const [documentToDelete, setDocumentToDelete] = useState<string | null>(null);

  // Upload form state
  const [uploadFile, setUploadFile] = useState<File | null>(null);
  const [uploadData, setUploadData] = useState({
    title: '',
    document_type: 'other' as ContractDocument['document_type'],
    is_official: false,
    is_signed: false,
    signed_date: null as Date | null,
    notes: '',
  });
  const [uploading, setUploading] = useState(false);
  const [uploadError, setUploadError] = useState('');

  useEffect(() => {
    loadDocuments();
  }, [contractId]);

  const loadDocuments = async () => {
    try {
      setLoading(true);
      setError('');
      const docs = await ApiService.getContractDocuments(contractId);
      // Safety filter: ensure only this contract's documents display
      setDocuments(docs.filter(d => d.contract === contractId));
    } catch (err: any) {
      setError('Failed to load documents');
      logApiError('Failed to load contract documents:', err);
    } finally {
      setLoading(false);
    }
  };

  const handleFileSelect = (event: React.ChangeEvent<HTMLInputElement>) => {
    if (event.target.files && event.target.files.length > 0) {
      const file = event.target.files[0];
      setUploadFile(file);

      // Auto-populate title from filename if empty
      if (!uploadData.title) {
        const nameWithoutExtension = file.name.replace(/\.[^/.]+$/, '');
        setUploadData(prev => ({ ...prev, title: nameWithoutExtension }));
      }
    }
  };

  const handleUploadSubmit = async () => {
    if (!uploadFile) {
      setUploadError('Please select a file to upload');
      return;
    }

    if (!uploadData.title.trim()) {
      setUploadError('Please enter a document title');
      return;
    }

    try {
      setUploading(true);
      setUploadError('');

      const formData = new FormData();
      formData.append('file', uploadFile);
      formData.append('contract', contractId);
      formData.append('title', uploadData.title);
      formData.append('document_type', uploadData.document_type);
      formData.append('is_official', uploadData.is_official.toString());
      formData.append('is_signed', uploadData.is_signed.toString());

      if (uploadData.is_signed && uploadData.signed_date) {
        formData.append('signed_date', formatCalendarDate(uploadData.signed_date));
      }

      if (uploadData.notes) {
        formData.append('notes', uploadData.notes);
      }

      await ApiService.uploadContractDocument(contractId, formData);

      // Reset form and reload documents
      resetUploadForm();
      setUploadDialogOpen(false);
      await loadDocuments();
    } catch (err: any) {
      setUploadError(err.response?.data?.detail || 'Failed to upload document');
      logApiError('Upload error:', err);
    } finally {
      setUploading(false);
    }
  };

  const handleDeleteClick = (documentId: string) => {
    setDocumentToDelete(documentId);
    setDeleteConfirmOpen(true);
  };

  const handleDeleteConfirm = async () => {
    if (!documentToDelete) return;
    await ApiService.deleteContractDocument(documentToDelete);
    await loadDocuments();
  };

  const resetUploadForm = () => {
    setUploadFile(null);
    setUploadData({
      title: '',
      document_type: 'other',
      is_official: false,
      is_signed: false,
      signed_date: null,
      notes: '',
    });
    setUploadError('');
  };

  const handleUploadDialogClose = () => {
    setUploadDialogOpen(false);
    resetUploadForm();
  };

  const getDocumentTypeLabel = (type: string): string => {
    const docType = DOCUMENT_TYPES.find(dt => dt.value === type);
    return docType ? docType.label : type;
  };

  return (
    <LocalizationProvider dateAdapter={AdapterDateFns}>
      <SectionCard
        title="Documents"
        action={<Button size="small" variant="outlined" startIcon={<Upload />} onClick={() => setUploadDialogOpen(true)}>Upload</Button>}
      >
        {error && <Alert severity="error" sx={{ mb: 2 }} onClose={() => setError('')}>{error}</Alert>}
        {loading ? <Skeleton width="70%" /> : documents.length === 0 ? (
          !error && <Typography variant="body2" color="text.secondary">No documents yet. Upload the signed contract here.</Typography>
        ) : (
          <Stack spacing={2}>
            {documents.map((doc) => (
              <Box key={doc.id} sx={{ display: 'flex', alignItems: 'flex-start', gap: 1 }}>
                <Box sx={{ flex: 1, minWidth: 0 }}>
                  <Typography variant="body2" sx={{ fontWeight: 600, overflowWrap: 'anywhere' }}>{doc.title}</Typography>
                  <Typography variant="body2" color="text.secondary">
                    {[getDocumentTypeLabel(doc.document_type), formatDate(doc.uploaded_at), doc.uploaded_by_name].filter(Boolean).join(' · ')}
                  </Typography>
                  {doc.notes && <Typography variant="body2" color="text.secondary" sx={{ overflowWrap: 'anywhere' }}>{doc.notes}</Typography>}
                  {(doc.is_official || doc.is_signed) && (
                    <Stack direction="row" spacing={0.75} sx={{ mt: 0.75 }}>
                      {doc.is_official && <Chip label="Official" size="small" variant="outlined" />}
                      {doc.is_signed && <Chip label={doc.signed_date ? `Signed ${formatDate(doc.signed_date)}` : 'Signed'} size="small" color="success" />}
                    </Stack>
                  )}
                </Box>
                <Box sx={{ display: 'flex', flexShrink: 0 }}>
                  <IconButton size="small" aria-label={`Download ${doc.title}`} onClick={() => window.open(doc.file, '_blank')}><Download fontSize="small" /></IconButton>
                  <IconButton size="small" aria-label={`Delete ${doc.title}`} onClick={() => handleDeleteClick(doc.id)}><DeleteOutline fontSize="small" /></IconButton>
                </Box>
              </Box>
            ))}
          </Stack>
        )}

        {/* Upload Dialog */}
        <Dialog
          open={uploadDialogOpen}
          onClose={handleUploadDialogClose}
          maxWidth="sm"
          fullWidth
        >
          <DialogTitle>
            <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
              <span>Upload Document</span>
              <IconButton aria-label="Close" onClick={handleUploadDialogClose}>
                <Close />
              </IconButton>
            </Box>
          </DialogTitle>
          <DialogContent dividers>
            {uploadError && (
              <Alert severity="error" sx={{ mb: 2 }}>
                {uploadError}
              </Alert>
            )}

            <Stack spacing={3}>
              {/* File Input */}
              <Box>
                <input
                  accept=".pdf,.doc,.docx"
                  style={{ display: 'none' }}
                  id="document-file-upload"
                  type="file"
                  onChange={handleFileSelect}
                />
                <label htmlFor="document-file-upload">
                  <Button
                    variant="outlined"
                    component="span"
                    fullWidth
                    startIcon={<Upload />}
                    sx={{ py: 2 }}
                  >
                    {uploadFile ? uploadFile.name : 'Select File (PDF, DOC, DOCX)'}
                  </Button>
                </label>
              </Box>

              {/* Title */}
              <TextField
                label="Document Title *"
                fullWidth
                value={uploadData.title}
                onChange={(e) => setUploadData(prev => ({ ...prev, title: e.target.value }))}
                placeholder="Enter a descriptive title"
              />

              {/* Document Type */}
              <FormControl fullWidth>
                <InputLabel>Document Type *</InputLabel>
                <Select
                  value={uploadData.document_type}
                  onChange={(e) => setUploadData(prev => ({ ...prev, document_type: e.target.value as any }))}
                  label="Document Type *"
                >
                  {DOCUMENT_TYPES.map(type => (
                    <MenuItem key={type.value} value={type.value}>
                      {type.label}
                    </MenuItem>
                  ))}
                </Select>
              </FormControl>

              {/* Official Checkbox */}
              <FormControlLabel
                control={
                  <Checkbox
                    checked={uploadData.is_official}
                    onChange={(e) => setUploadData(prev => ({ ...prev, is_official: e.target.checked }))}
                  />
                }
                label="Mark as Official Document"
              />

              {/* Signed Checkbox and Date */}
              <Box>
                <FormControlLabel
                  control={
                    <Checkbox
                      checked={uploadData.is_signed}
                      onChange={(e) => setUploadData(prev => ({
                        ...prev,
                        is_signed: e.target.checked,
                        signed_date: e.target.checked ? new Date() : null
                      }))}
                    />
                  }
                  label="Document is Signed"
                />
                {uploadData.is_signed && (
                  <Box sx={{ mt: 2 }}>
                    <DatePicker
                      label="Signed Date"
                      format="d MMM yyyy"
                      value={uploadData.signed_date}
                      onChange={(date) => setUploadData(prev => ({ ...prev, signed_date: date }))}
                      slotProps={{
                        textField: {
                          fullWidth: true,
                        },
                      }}
                    />
                  </Box>
                )}
              </Box>

              {/* Notes */}
              <TextField
                label="Notes"
                fullWidth
                multiline
                rows={3}
                value={uploadData.notes}
                onChange={(e) => setUploadData(prev => ({ ...prev, notes: e.target.value }))}
                placeholder="Add any additional notes about this document"
              />
            </Stack>
          </DialogContent>
          <DialogActions>
            <Button onClick={handleUploadDialogClose}>
              Cancel
            </Button>
            <Button
              variant="contained"
              onClick={handleUploadSubmit}
              disabled={uploading || !uploadFile}
              startIcon={uploading ? <CircularProgress size={20} /> : <Upload />}
            >
              {uploading ? 'Uploading...' : 'Upload'}
            </Button>
          </DialogActions>
        </Dialog>

        <ConfirmDialog
          open={deleteConfirmOpen} title="Delete this document?" confirmLabel="Delete" destructive
          onConfirm={handleDeleteConfirm} onClose={() => setDeleteConfirmOpen(false)}
        >
          {documents.find((doc) => doc.id === documentToDelete)?.title} is removed from this contract. This cannot be undone.
        </ConfirmDialog>
      </SectionCard>
    </LocalizationProvider>
  );
};

export default ContractDocuments;
