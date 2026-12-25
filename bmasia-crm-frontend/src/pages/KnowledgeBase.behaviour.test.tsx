import React from 'react';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import KnowledgeBaseArticle from './KnowledgeBaseArticle';
import KBArticleNew from './KBArticleNew';
import KBArticleEdit from './KBArticleEdit';
import KBSettings from './KBSettings';
import ApiService from '../services/api';

jest.mock('../services/authService', () => ({ __esModule: true, default: {}, authApi: {} }));
jest.mock('react-quill-new', () => ({
  __esModule: true,
  default: ({ value, onChange }: any) => <textarea aria-label="editor" value={value} onChange={(e) => onChange(e.target.value)} />,
}));
jest.mock('../services/api', () => {
  const names = ['getKBArticle', 'recordArticleView', 'rateArticle', 'getKBCategories', 'getKBTags', 'createKBArticle', 'updateKBArticle',
    'uploadKBAttachment', 'updateKBCategory', 'createKBCategory'];
  return { __esModule: true, default: Object.fromEntries(names.map((name) => [name, jest.fn()])) };
});

// Invented data.
const api = ApiService as any;
const LONG = `<p>${'Hold the button for five seconds. '.repeat(5)}</p>`;
const article = {
  id: 'a-1', article_number: 'KB-1', title: 'Pair a player', slug: 'pair', excerpt: '', content: LONG, category: { id: 'c-1', name: 'Players', slug: 'players' }, tags: [],
  status: 'published', visibility: 'internal', author: 'u-9', author_detail: { id: 'u-9', username: 'sam', full_name: 'Sam Writer' }, featured: false,
  view_count: 3, helpful_count: 1, not_helpful_count: 1, helpfulness_ratio: 50, published_at: '2026-03-04T03:00:00Z', created_at: '2026-03-04T03:00:00Z', updated_at: '2026-03-05T03:00:00Z',
};
beforeEach(() => {
  jest.spyOn(console, 'error').mockImplementation(() => {});
  Object.values(api).forEach((fn: any) => fn.mockReset().mockResolvedValue({}));
  api.getKBArticle.mockResolvedValue(article);
  api.getKBCategories.mockResolvedValue({ data: [
    { id: 'c-1', name: 'Players', full_path: 'Players', parent: null, is_active: true, article_count: 1, description: '' },
    { id: 'c-2', name: 'Cables', full_path: 'Players > Cables', parent: 'c-1', is_active: true, article_count: 0, description: '' },
  ] });
  api.getKBTags.mockResolvedValue({ data: [] });
});
afterEach(() => jest.useRealTimers());

const show = (path: string) => render(
  <MemoryRouter initialEntries={[path]}>
    <Routes>
      <Route path="/knowledge-base/settings" element={<KBSettings />} />
      <Route path="/knowledge-base/new" element={<KBArticleNew />} />
      <Route path="/knowledge-base/:id/edit" element={<KBArticleEdit />} />
      <Route path="/knowledge-base/:id" element={<KnowledgeBaseArticle />} />
    </Routes>
  </MemoryRouter>
);

test('an article names its author, and a vote updates the count without loading the page again', async () => {
  api.rateArticle.mockResolvedValue({ helpful_count: 2, not_helpful_count: 1, helpfulness_ratio: 66.7 });
  show('/knowledge-base/a-1');
  expect(await screen.findByText('Sam Writer')).toBeInTheDocument();
  expect(screen.getByText('1 of 2')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Yes' }));
  expect(await screen.findByText('2 of 3')).toBeInTheDocument();
  expect(api.getKBArticle).toHaveBeenCalledTimes(1);
});

const editTitleAndWait = async () => {
  jest.useFakeTimers();
  show('/knowledge-base/a-1/edit');
  const title = await screen.findByLabelText(/Title/);
  await waitFor(() => expect(title).toHaveValue('Pair a player'));
  await act(async () => { jest.advanceTimersByTime(60000); });
  expect(api.updateKBArticle).not.toHaveBeenCalled(); // nothing was changed
  fireEvent.change(title, { target: { value: 'Pair a play' } });
  await act(async () => { jest.advanceTimersByTime(60000); });
};

test('a published article is not changed while someone is still typing', async () => {
  await editTitleAndWait();
  expect(api.updateKBArticle).not.toHaveBeenCalled();
});

test('a draft saves itself once after a change', async () => {
  api.getKBArticle.mockResolvedValue({ ...article, status: 'draft' });
  await editTitleAndWait();
  expect(api.updateKBArticle).toHaveBeenCalledTimes(1);
  expect(api.updateKBArticle.mock.calls[0][1]).toMatchObject({ title: 'Pair a play', category_id: 'c-1' });
});

test('when a file is refused the article is not created twice', async () => {
  api.createKBArticle.mockResolvedValue({ ...article, id: 'a-2' });
  api.updateKBArticle.mockResolvedValue({ ...article, id: 'a-2' });
  api.uploadKBAttachment.mockRejectedValueOnce({ response: { status: 413 } }).mockResolvedValue({});
  show('/knowledge-base/new');
  fireEvent.change(await screen.findByLabelText(/Title/), { target: { value: 'New one' } });
  fireEvent.mouseDown(screen.getByRole('combobox', { name: /Category/ }));
  fireEvent.click(await screen.findByRole('option', { name: 'Players' }));
  fireEvent.change(screen.getByLabelText('editor'), { target: { value: LONG } });
  fireEvent.change(screen.getByLabelText('Files'), { target: { files: [new File(['x'], 'photo.png')] } });
  fireEvent.click(screen.getByRole('button', { name: 'Create Article' }));
  expect(await screen.findByText(/The article is saved, but not: photo.png/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Save' }));
  await waitFor(() => expect(api.uploadKBAttachment).toHaveBeenCalledTimes(2));
  expect(api.createKBArticle).toHaveBeenCalledTimes(1);
});

test('a sub-category can go back to the top level, and a name cannot be used twice', async () => {
  show('/knowledge-base/settings');
  fireEvent.click(await screen.findByRole('button', { name: 'Edit Cables' }));
  let dialog = await screen.findByRole('dialog');
  fireEvent.mouseDown(within(dialog).getByRole('combobox', { name: /Part of/ }));
  fireEvent.click(await screen.findByRole('option', { name: 'None (top level)' }));
  fireEvent.click(within(dialog).getByRole('button', { name: 'Save' }));
  await waitFor(() => expect(api.updateKBCategory).toHaveBeenCalledWith('c-2', expect.objectContaining({ parent: null })));
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());

  fireEvent.click(screen.getByRole('button', { name: 'New Category' }));
  dialog = await screen.findByRole('dialog');
  fireEvent.change(within(dialog).getByLabelText(/Name/), { target: { value: 'players' } });
  fireEvent.click(within(dialog).getByRole('button', { name: 'Save' }));
  expect(await within(dialog).findByText('“players” is already in the list.')).toBeInTheDocument();
  expect(api.createKBCategory).not.toHaveBeenCalled();
});
