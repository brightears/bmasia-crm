import React from 'react';
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import ResearchLeads from './ResearchLeads';
import ApiService from '../services/api';

jest.mock('../services/api', () => {
  const fns: Record<string, jest.Mock> = {};
  return { __esModule: true, default: new Proxy(fns, { get: (target, name: string) => (target[name] = target[name] || jest.fn()) }) };
});

test('an approved lead opens its opportunity', async () => {
  const lead = { id: 'l-1', venue_name: 'Test Hotel', status: 'approved', opportunity: 'op-1', opportunity_name: 'Test Hotel - Beat Breeze', signals: [], source_urls: [], fit_score: 80 };
  const api = ApiService as any;
  api.getResearchLeads.mockResolvedValue({ count: 1, results: [lead] });
  render(<MemoryRouter><ResearchLeads /></MemoryRouter>);
  expect(await screen.findByRole('link', { name: 'Test Hotel - Beat Breeze' })).toHaveAttribute('href', '/opportunities/op-1');
});
