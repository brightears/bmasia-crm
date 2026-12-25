import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  Alert, Box, Button, Chip, InputAdornment, Paper, Skeleton, Table, TableBody, TableCell, TableContainer, TableHead,
  TablePagination, TableRow, TextField, Typography,
} from '@mui/material';
import { Add, MenuBookOutlined, Search } from '@mui/icons-material';
import { Link as RouterLink, useNavigate } from 'react-router-dom';
import { KBArticle, KBCategory, KBTag } from '../types';
import ApiService from '../services/api';
import { EmptyState, FilterSelect, PageHeader } from '../components/ui';
import { useMissingPage } from '../hooks/useMissingPage';
import { idFromList, ROWS_PER_PAGE_OPTIONS, useListState } from '../hooks/useListState';
import { useListSearchBox } from '../hooks/useListSearchBox';
import { formatDate, humanize, statusTone } from '../theme';
import { logApiError } from '../utils/logApiError';

const STATUSES = [{ value: '', label: 'All' }, { value: 'published', label: 'Published' }, { value: 'draft', label: 'Draft' }, { value: 'archived', label: 'Archived' }];
const SORTS = [
  { value: '-created_at', label: 'Newest first' },
  { value: '-updated_at', label: 'Last changed' },
  { value: '-view_count', label: 'Most read' },
  { value: 'title', label: 'Title A–Z' },
];
const hideBelowMd = { display: { xs: 'none', md: 'table-cell' } };
const hideBelowSm = { display: { xs: 'none', sm: 'table-cell' } };

const KnowledgeBase: React.FC = () => {
  const navigate = useNavigate();
  const [articles, setArticles] = useState<KBArticle[]>([]);
  const [featured, setFeatured] = useState<KBArticle[]>([]);
  const [categories, setCategories] = useState<KBCategory[]>([]);
  const [tags, setTags] = useState<KBTag[]>([]);
  const [totalCount, setTotalCount] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  // Search, filters, sort and page live in the address, so Back returns to the same view.
  const list = useListState(
    { q: '', category: '', tag: '', status: '', sort: '-created_at', page: 0, size: 25 },
    { category: idFromList(categories), tag: idFromList(tags), status: STATUSES.map((s) => s.value), sort: SORTS.map((s) => s.value) },
    categories.length + tags.length,
  );
  const { q, category, tag, status, sort, page, size } = list.values;
  const setFilter = (key: 'q' | 'category' | 'tag' | 'status' | 'sort') => (value: string) => { list.set(key, value); list.set('page', 0); };
  const searchBox = useListSearchBox(q, setFilter('q'));
  const filtersActive = Boolean(q || category || tag || status);

  useEffect(() => {
    const rows = (response: any) => response.data?.results || response.data || [];
    ApiService.getKBCategories().then((r) => setCategories(rows(r))).catch((err) => logApiError('Failed to load categories:', err));
    ApiService.getKBTags().then((r) => setTags(rows(r))).catch((err) => logApiError('Failed to load tags:', err));
    ApiService.getFeaturedArticles().then((r) => setFeatured(rows(r))).catch((err) => logApiError('Failed to load featured articles:', err));
  }, []);

  const latest = useRef(0);
  const showPageBefore = useMissingPage(totalCount, size, (previous) => list.set('page', previous));
  const loadArticles = useCallback(async () => {
    const request = ++latest.current;
    setLoading(true);
    setError('');
    try {
      const response = await ApiService.getKBArticles({
        page: page + 1, page_size: size, ordering: sort,
        ...(q && { search: q }), ...(category && { category }), ...(tag && { tags: tag }), ...(status && { status }),
      });
      if (request !== latest.current) return;
      setArticles(response.results || []);
      setTotalCount(response.count || 0);
    } catch (err: any) {
      if (request !== latest.current) return;
      if (showPageBefore(err, page)) return;
      logApiError('Failed to load articles:', err);
      setError('The articles could not be loaded.');
      setArticles([]);
    } finally {
      if (request === latest.current) setLoading(false);
    }
    // list.set keeps its identity
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [q, category, tag, status, sort, page, size]);
  useEffect(() => { loadArticles(); }, [loadArticles]);

  return (
    <Box>
      <PageHeader
        title="Help articles"
        subtitle="How-tos and answers for the team and for clients."
        actions={(
          <>
            <Button variant="outlined" component={RouterLink} to="/knowledge-base/settings">Categories and Tags</Button>
            <Button variant="contained" startIcon={<Add />} component={RouterLink} to="/knowledge-base/new">New Article</Button>
          </>
        )}
      />
      {error && <Alert severity="error" sx={{ mb: 2 }} action={<Button color="inherit" size="small" onClick={loadArticles}>Try again</Button>}>{error}</Alert>}

      {!filtersActive && page === 0 && featured.length > 0 && (
        <Box component="section" aria-label="Featured articles" sx={{ mb: 3 }}>
          <Typography variant="subtitle2" component="h2" color="text.secondary" sx={{ mb: 1 }}>Featured</Typography>
          <Box sx={{ display: 'grid', gridTemplateColumns: { xs: '1fr', sm: '1fr 1fr', lg: 'repeat(4, 1fr)' }, gap: 2 }}>
            {featured.slice(0, 4).map((article) => (
              <Paper
                key={article.id} component={RouterLink} to={`/knowledge-base/${article.id}`}
                sx={{ p: 2, minWidth: 0, color: 'text.primary', textDecoration: 'none', '&:hover': { bgcolor: 'action.hover' } }}
              >
                <Typography sx={{ fontWeight: 600, fontSize: '0.875rem', overflowWrap: 'anywhere' }}>{article.title}</Typography>
                <Typography variant="body2" color="text.secondary">{article.category?.name}</Typography>
              </Paper>
            ))}
          </Box>
        </Box>
      )}

      <Paper sx={{ overflow: 'hidden' }}>
        <Box sx={{ p: 2, display: 'flex', gap: 1.5, flexWrap: 'wrap', borderBottom: 1, borderColor: 'divider' }}>
          <TextField
            sx={{ flex: '1 1 240px', maxWidth: { md: 340 } }}
            inputProps={{ 'aria-label': 'Search articles' }}
            placeholder="Search articles"
            value={searchBox.value}
            onChange={(e) => searchBox.onChange(e.target.value)}
            InputProps={{ startAdornment: <InputAdornment position="start"><Search /></InputAdornment> }}
          />
          <FilterSelect label="Category" value={category} options={[{ value: '', label: 'All' }, ...categories.map((c) => ({ value: c.id, label: c.full_path || c.name }))]} onChange={setFilter('category')} />
          {tags.length > 0 && <FilterSelect label="Tag" value={tag} options={[{ value: '', label: 'All' }, ...tags.map((t) => ({ value: t.id, label: t.name }))]} onChange={setFilter('tag')} minWidth={110} />}
          <FilterSelect label="Status" value={status} options={STATUSES} onChange={setFilter('status')} minWidth={110} />
          <FilterSelect label="Sort by" value={sort} options={SORTS} onChange={setFilter('sort')} />
        </Box>
        <TableContainer sx={{ borderRadius: 0 }}>
          <Table aria-label="Help articles">
            <TableHead>
              <TableRow>
                <TableCell>Article</TableCell>
                <TableCell sx={hideBelowSm}>Category</TableCell>
                <TableCell>Status</TableCell>
                <TableCell sx={hideBelowMd}>For</TableCell>
                <TableCell sx={hideBelowMd}>Published</TableCell>
                <TableCell align="right" sx={hideBelowMd}>Views</TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {loading && articles.length === 0 ? [0, 1, 2, 3, 4].map((i) => (
                <TableRow key={i}><TableCell colSpan={6}><Skeleton width={`${80 - i * 8}%`} /></TableCell></TableRow>
              )) : articles.length === 0 ? (
                <TableRow><TableCell colSpan={6}>
                  <EmptyState
                    icon={<MenuBookOutlined />}
                    title={filtersActive ? 'No articles match these filters' : 'No articles yet'}
                    description={filtersActive ? 'Try another word, category or status.' : 'Write down the first answer you give more than once.'}
                  />
                </TableCell></TableRow>
              ) : articles.map((article) => (
                <TableRow key={article.id} hover sx={{ cursor: 'pointer' }} onClick={() => navigate(`/knowledge-base/${article.id}`)}>
                  <TableCell>
                    <Typography sx={{ fontWeight: 600, fontSize: '0.875rem', overflowWrap: 'anywhere' }}>{article.title}</Typography>
                    <Typography variant="body2" color="text.secondary">{article.excerpt || article.article_number}</Typography>
                  </TableCell>
                  <TableCell sx={hideBelowSm}>{article.category?.name}</TableCell>
                  <TableCell><Chip size="small" label={humanize(article.status)} color={statusTone(article.status === 'published' ? 'Active' : article.status)} /></TableCell>
                  <TableCell sx={hideBelowMd}>{article.visibility === 'public' ? 'Clients' : 'Team'}</TableCell>
                  <TableCell sx={hideBelowMd}>{article.published_at ? formatDate(article.published_at) : '—'}</TableCell>
                  <TableCell align="right" sx={hideBelowMd}>{article.view_count}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </TableContainer>
        <TablePagination
          component="div" rowsPerPageOptions={[...ROWS_PER_PAGE_OPTIONS]} count={totalCount} rowsPerPage={size}
          page={Math.min(page, Math.max(0, Math.ceil(totalCount / size) - 1))}
          onPageChange={(_, next) => list.set('page', next)}
          onRowsPerPageChange={(e) => { list.set('size', Number(e.target.value)); list.set('page', 0); }}
        />
      </Paper>
    </Box>
  );
};

export default KnowledgeBase;
