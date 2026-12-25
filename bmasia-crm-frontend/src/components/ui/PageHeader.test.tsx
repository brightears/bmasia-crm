import React from 'react';
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import PageHeader from './PageHeader';

// jsdom does not lay out; this keeps the rules that let the buttons go below the title instead of squeezing it.
test('many buttons go below a long title instead of squeezing it', () => {
  render(<MemoryRouter><PageHeader title="Contract C-2026-0001" actions={<><button>One</button><button>Two</button></>} /></MemoryRouter>);
  const title = screen.getByRole('heading', { level: 1 });
  const actions = screen.getByText('One').parentElement!;
  const row = actions.parentElement!;
  expect(window.getComputedStyle(row).flexWrap).toBe('wrap');
  const titleBox = Array.from(row.children).find((child) => child.contains(title))!;
  expect(parseInt(window.getComputedStyle(titleBox).flexBasis, 10)).toBeGreaterThanOrEqual(280); // the width a title keeps beside buttons
  expect(window.getComputedStyle(actions).flexWrap).toBe('wrap');
  expect(window.getComputedStyle(actions).flexShrink).not.toBe('0'); // more buttons than fit in one row: two rows
});
