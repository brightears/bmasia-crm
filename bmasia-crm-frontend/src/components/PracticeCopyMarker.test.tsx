import React from 'react';
import { render, screen } from '@testing-library/react';
import PracticeCopyMarker from './PracticeCopyMarker';

const before = process.env.REACT_APP_PRACTICE_COPY;
afterEach(() => {
  if (before === undefined) delete process.env.REACT_APP_PRACTICE_COPY;
  else process.env.REACT_APP_PRACTICE_COPY = before;
});

test('the live CRM shows no marker', () => {
  delete process.env.REACT_APP_PRACTICE_COPY;
  const { container } = render(<PracticeCopyMarker />);
  expect(container).toBeEmptyDOMElement();
});

test('the practice copy is labelled and the label never blocks a click', () => {
  process.env.REACT_APP_PRACTICE_COPY = 'true';
  render(<PracticeCopyMarker />);
  expect(screen.getByText(/PRACTICE COPY/)).toBeInTheDocument();
  expect(screen.getByRole('note')).toHaveStyle('pointer-events: none');
});
