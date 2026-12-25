import React from 'react';
import { Box, FormHelperText, Typography } from '@mui/material';
import ReactQuill from 'react-quill-new';
import 'react-quill-new/dist/quill.snow.css';

interface RichTextEditorProps {
  label: string;
  value: string;
  onChange: (html: string) => void;
  placeholder?: string;
  disabled?: boolean;
  required?: boolean;
  error?: string;
  minHeight?: number;
  /** Adds quotes, code and alignment, for longer texts. */
  extended?: boolean;
  /** Leaves out the picture button: mail programs block pictures placed in the text. */
  forEmail?: boolean;
  editorRef?: React.Ref<ReactQuill>;
}

const MODULES = {
  toolbar: [
    [{ header: [1, 2, 3, false] }],
    ['bold', 'italic', 'underline'],
    [{ list: 'ordered' }, { list: 'bullet' }],
    ['link', 'image'],
    ['clean'],
  ],
};

const EXTENDED_MODULES = {
  toolbar: [
    [{ header: [1, 2, 3, false] }],
    ['bold', 'italic', 'underline', 'strike', 'blockquote', 'code-block'],
    [{ list: 'ordered' }, { list: 'bullet' }],
    [{ align: [] }],
    ['link', 'image'],
    ['clean'],
  ],
};

const EMAIL_MODULES = {
  toolbar: [
    [{ header: [1, 2, 3, false] }],
    ['bold', 'italic', 'underline'],
    [{ list: 'ordered' }, { list: 'bullet' }],
    [{ color: [] }, { background: [] }],
    ['link'],
    ['clean'],
  ],
};

/** The text editor with formatting, in the app's own colours so it also works in dark mode. */
const RichTextEditor: React.FC<RichTextEditorProps> = ({ label, value, onChange, placeholder, disabled, required, error, minHeight = 200, extended, forEmail, editorRef }) => (
  <Box>
    <Typography variant="body2" sx={{ mb: 0.75, fontWeight: 500, color: error ? 'error.main' : 'text.secondary' }}>
      {label}{required && ' *'}
    </Typography>
    <Box
      role="group" aria-label={label}
      sx={{
        '& .ql-toolbar.ql-snow, & .ql-container.ql-snow': { borderColor: error ? 'error.main' : 'divider', fontFamily: 'inherit' },
        '& .ql-toolbar.ql-snow': { borderRadius: '8px 8px 0 0', bgcolor: 'action.hover' },
        '& .ql-container.ql-snow': { borderRadius: '0 0 8px 8px', fontSize: '0.9375rem', minHeight },
        '& .ql-editor': { minHeight },
        '& .ql-editor.ql-blank::before': { color: 'text.secondary', fontStyle: 'normal' },
        '& .ql-snow .ql-stroke, & .ql-snow.ql-toolbar .ql-stroke': { stroke: 'currentColor' },
        '& .ql-snow .ql-fill, & .ql-snow.ql-toolbar .ql-fill': { fill: 'currentColor' },
        '& .ql-snow .ql-picker, & .ql-snow.ql-toolbar button': { color: 'text.primary' },
        '& .ql-snow .ql-picker-options': { bgcolor: 'background.paper', borderColor: 'divider' },
        '& .ql-snow.ql-toolbar button.ql-active, & .ql-snow.ql-toolbar button:hover': { bgcolor: 'action.selected', borderRadius: '4px' },
      }}
    >
      <ReactQuill
        ref={editorRef} theme="snow" value={value} onChange={onChange} placeholder={placeholder} readOnly={disabled}
        modules={forEmail ? EMAIL_MODULES : extended ? EXTENDED_MODULES : MODULES}
      />
    </Box>
    {error && <FormHelperText error sx={{ mx: 1.75 }}>{error}</FormHelperText>}
  </Box>
);

export default RichTextEditor;
