import React from 'react';
import { Box, SxProps, Theme } from '@mui/material';
import DOMPurify from 'dompurify';

interface SafeHtmlProps {
  html: string;
  sx?: SxProps<Theme>;
}

const ALLOWED_TAGS = ['p', 'br', 'strong', 'b', 'em', 'i', 'u', 's', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'ul', 'ol', 'li', 'a', 'img', 'code', 'pre', 'blockquote',
  'span', 'table', 'thead', 'tbody', 'tr', 'th', 'td', 'hr'];
const ALLOWED_ATTR = ['href', 'src', 'alt', 'title', 'class', 'data-list'];

/** Text written in the editor, cleaned before it is shown. Plain text keeps its line breaks. */
const SafeHtml: React.FC<SafeHtmlProps> = ({ html, sx }) => {
  const style = {
    overflowWrap: 'anywhere', lineHeight: 1.6,
    '& > :first-of-type': { mt: 0 }, '& > :last-child': { mb: 0 },
    '& p': { mt: 0, mb: 1 }, '& ul, & ol': { pl: 3, my: 1 },
    '& li[data-list="bullet"]': { listStyleType: 'disc' },
    '& img': { maxWidth: '100%', height: 'auto', borderRadius: 1 },
    '& a': { color: 'text.primary', textDecorationColor: 'inherit' },
    '& table': { display: 'block', overflowX: 'auto', borderCollapse: 'collapse' },
    '& th, & td': { border: 1, borderColor: 'divider', px: 1, py: 0.5 },
    '& pre': { overflowX: 'auto', p: 1.5, borderRadius: 1, bgcolor: 'action.hover', fontSize: '0.8125rem' },
    '& .ql-align-center': { textAlign: 'center' }, '& .ql-align-right': { textAlign: 'right' }, '& .ql-align-justify': { textAlign: 'justify' },
    '& code': { fontSize: '0.875em' },
    '& blockquote': { borderLeft: 3, borderColor: 'divider', pl: 2, ml: 0, color: 'text.secondary' },
    ...((sx as object) || {}),
  };
  if (!/<[a-z][\s\S]*>/i.test(html || '')) return <Box sx={{ ...style, whiteSpace: 'pre-wrap' }}>{html}</Box>;
  return <Box sx={style} dangerouslySetInnerHTML={{ __html: DOMPurify.sanitize(html, { ALLOWED_TAGS, ALLOWED_ATTR }) }} />;
};

export default SafeHtml;
