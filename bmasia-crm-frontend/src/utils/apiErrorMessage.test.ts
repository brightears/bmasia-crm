import { apiErrorMessage } from './logApiError';

test('a refused delete is explained without the technical request', () => {
  const error = 'Test follow-up cannot be deleted: 1 prospect enrollment refers to it. Instead, deactivate the sequence: PATCH /api/v1/prospect-sequences/e6d88793/ {"is_active": false}.';
  expect(apiErrorMessage({ response: { status: 409, data: { error } } }, 'x')).toBe('Test follow-up cannot be deleted: 1 prospect enrollment refers to it. Instead, deactivate the sequence.');
});
