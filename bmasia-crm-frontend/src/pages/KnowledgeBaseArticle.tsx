import React, { useCallback, useEffect, useState } from 'react';
import { Alert, Box, Button, Chip, Link, Skeleton, Stack, Typography } from '@mui/material';
import { AttachFile, ThumbDownOutlined, ThumbUpOutlined } from '@mui/icons-material';
import { Link as RouterLink, useNavigate, useParams } from 'react-router-dom';
import { KBArticle } from '../types';
import ApiService from '../services/api';
import SafeHtml from '../components/SafeHtml';
import { ConfirmDialog, DetailField, PageHeader, SectionCard } from '../components/ui';
import { formatDate, humanize, statusTone } from '../theme';
import { apiErrorMessage, logApiError } from '../utils/logApiError';

const fileSize = (bytes: number) => (bytes >= 1048576 ? `${(bytes / 1048576).toFixed(1)} MB` : `${Math.max(1, Math.round(bytes / 1024))} KB`);

const KnowledgeBaseArticle: React.FC = () => {
  const navigate = useNavigate();
  const { id = '' } = useParams<{ id: string }>();
  const [article, setArticle] = useState<KBArticle | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [vote, setVote] = useState<boolean | null>(null);
  const [deleting, setDeleting] = useState(false);

  const loadArticle = useCallback(async () => {
    setLoading(true);
    setError('');
    setVote(null);
    try {
      setArticle(await ApiService.getKBArticle(id));
      ApiService.recordArticleView(id).catch((err) => logApiError('Failed to record view:', err));
    } catch (err: any) {
      logApiError('Failed to load article:', err);
      setArticle(null);
      setError(err.response?.status === 404 ? 'This article does not exist, or it was deleted.' : 'The article could not be loaded.');
    } finally {
      setLoading(false);
    }
  }, [id]);
  useEffect(() => { loadArticle(); }, [loadArticle]);

  const rate = async (helpful: boolean) => {
    setError('');
    try {
      const counts = await ApiService.rateArticle(id, helpful);
      setVote(helpful);
      setArticle((a) => a && {
        ...a, helpful_count: counts.helpful_count, not_helpful_count: counts.not_helpful_count, helpfulness_ratio: counts.helpfulness_ratio,
      });
    } catch (err) {
      logApiError('Failed to submit vote:', err);
      setError(apiErrorMessage(err, 'Your answer could not be saved.'));
    }
  };

  const downloadPdf = async () => {
    if (!article) return;
    try {
      const url = window.URL.createObjectURL(await ApiService.downloadKBArticlePDF(id));
      const anchor = document.createElement('a');
      const safe = (text: string) => text.replace(/[^a-zA-Z0-9_-]/g, '_').slice(0, 60);
      anchor.href = url;
      anchor.download = `${safe(article.article_number || 'KB')}_${safe(article.slug || 'article')}.pdf`;
      anchor.click();
      window.URL.revokeObjectURL(url);
    } catch (err) {
      logApiError('Failed to download PDF:', err);
      setError('The PDF could not be made. Please try again.');
    }
  };

  const crumbs = [{ label: 'Help articles', to: '/knowledge-base' }];
  if (loading) return <Box><PageHeader title="Article" breadcrumbs={crumbs} /><Skeleton variant="rounded" height={320} /></Box>;
  if (!article) {
    return <Box><PageHeader title="Article" breadcrumbs={crumbs} /><Alert severity="error" action={<Button color="inherit" size="small" onClick={loadArticle}>Try again</Button>}>{error}</Alert></Box>;
  }

  const votes = article.helpful_count + article.not_helpful_count;
  return (
    <Box>
      <PageHeader
        title={article.title}
        subtitle={article.excerpt || undefined}
        breadcrumbs={[...crumbs, { label: article.article_number }]}
        meta={(
          <>
            <Chip size="small" label={humanize(article.status)} color={statusTone(article.status === 'published' ? 'Active' : article.status)} />
            <Chip size="small" variant="outlined" label={article.visibility === 'public' ? 'For clients' : 'Team only'} />
            {article.tags.map((tag) => <Chip key={tag.id} size="small" variant="outlined" label={tag.name} />)}
          </>
        )}
        actions={(
          <>
            <Button color="error" onClick={() => setDeleting(true)}>Delete</Button>
            <Button variant="outlined" onClick={downloadPdf}>Download PDF</Button>
            <Button variant="contained" component={RouterLink} to={`/knowledge-base/${id}/edit`}>Edit</Button>
          </>
        )}
      />
      {error && <Alert severity="error" sx={{ mb: 2 }} onClose={() => setError('')}>{error}</Alert>}

      <Box sx={{ display: 'grid', gridTemplateColumns: { xs: 'minmax(0, 1fr)', md: 'minmax(0, 1fr) 280px' }, gap: 3, alignItems: 'start' }}>
        <Stack spacing={3} sx={{ minWidth: 0 }}>
          <SectionCard>
            <SafeHtml html={article.content} />
            {(article.attachments || []).length > 0 && (
              <Box sx={{ mt: 3, pt: 2, borderTop: 1, borderColor: 'divider' }}>
                <Typography variant="subtitle2" component="h2" sx={{ mb: 1 }}>Files</Typography>
                {article.attachments!.map((file) => (
                  <Box key={file.id} sx={{ display: 'flex', gap: 1, alignItems: 'center', py: 0.5 }}>
                    <AttachFile fontSize="small" color="action" />
                    <Link href={file.file} target="_blank" rel="noopener noreferrer" color="inherit" sx={{ overflowWrap: 'anywhere' }}>{file.name}</Link>
                    <Typography variant="body2" color="text.secondary" sx={{ whiteSpace: 'nowrap' }}>{fileSize(file.size)}</Typography>
                  </Box>
                ))}
              </Box>
            )}
          </SectionCard>
          <SectionCard>
            <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5, flexWrap: 'wrap' }}>
              <Typography sx={{ fontWeight: 600, mr: 'auto' }}>{vote === null ? 'Did this article help?' : 'Thank you for your answer.'}</Typography>
              <Button variant="outlined" startIcon={<ThumbUpOutlined />} disabled={vote === true} onClick={() => rate(true)}>Yes</Button>
              <Button variant="outlined" startIcon={<ThumbDownOutlined />} disabled={vote === false} onClick={() => rate(false)}>No</Button>
            </Box>
          </SectionCard>
        </Stack>

        <Stack spacing={3} sx={{ minWidth: 0 }}>
          <SectionCard title="Details">
            <Box sx={{ display: 'grid', gridTemplateColumns: { xs: '1fr 1fr', md: '1fr' }, gap: 2 }}>
              <DetailField label="Category">{article.category?.name}</DetailField>
              <DetailField label="Written by">{article.author_detail?.full_name || article.author_detail?.username}</DetailField>
              <DetailField label="Published">{article.published_at && formatDate(article.published_at)}</DetailField>
              <DetailField label="Last changed">{formatDate(article.updated_at)}</DetailField>
              <DetailField label="Views">{article.view_count}</DetailField>
              <DetailField label="Found helpful">{votes > 0 ? `${article.helpful_count} of ${votes}` : 'No answers yet'}</DetailField>
            </Box>
          </SectionCard>
          {(article.related_articles || []).length > 0 && (
            <SectionCard title="Related articles">
              <Stack spacing={1.5}>
                {article.related_articles!.map((related) => (
                  <Link key={related.id} component={RouterLink} to={`/knowledge-base/${related.id}`} color="inherit" sx={{ overflowWrap: 'anywhere' }}>{related.title}</Link>
                ))}
              </Stack>
            </SectionCard>
          )}
        </Stack>
      </Box>

      <ConfirmDialog
        open={deleting} title="Delete this article?" confirmLabel="Delete" destructive onClose={() => setDeleting(false)}
        onConfirm={async () => {
          await ApiService.deleteKBArticle(id);
          navigate('/knowledge-base', { replace: true });
        }}
      >
        “{article.title}” will be removed. This cannot be undone. To keep it out of sight, set its status to Archived instead.
      </ConfirmDialog>
    </Box>
  );
};

export default KnowledgeBaseArticle;
