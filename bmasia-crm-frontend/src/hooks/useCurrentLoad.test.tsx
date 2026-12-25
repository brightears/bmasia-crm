import React, { useCallback, useState } from 'react';
import { act, fireEvent, render, screen } from '@testing-library/react';
import { useCurrentLoad } from './useCurrentLoad';

test('an action that finishes after the filter was changed reloads what is chosen now', async () => {
  const asked: string[] = [];
  let finishAction: () => void = () => {};
  const Page: React.FC = () => {
    const [filter, setFilter] = useState('first');
    const reload = useCurrentLoad(useCallback(async () => { asked.push(filter); }, [filter]));
    const act1 = async () => { await new Promise<void>((resolve) => { finishAction = resolve; }); reload(); };
    return <><button onClick={act1}>delete</button><button onClick={() => setFilter('second')}>filter</button></>;
  };
  render(<Page />);
  fireEvent.click(screen.getByText('delete'));
  fireEvent.click(screen.getByText('filter'));
  await act(async () => { finishAction(); });
  expect(asked).toEqual(['first', 'second', 'second']);
});
