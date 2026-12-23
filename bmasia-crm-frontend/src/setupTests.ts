// Jest setup (loaded automatically by react-scripts before each test file).
// React Router 7 needs TextEncoder/TextDecoder, which the Jest 27 jsdom environment lacks.
import { TextDecoder, TextEncoder } from 'util';

Object.assign(globalThis, { TextEncoder, TextDecoder });
import '@testing-library/jest-dom';

// The invoice, quote and contract form tests render whole MUI dialogs and step through them like a person.
// On shared CI runners some take longer than Jest's 5-second default (21 Dec 2026), so each test gets 20 seconds.
jest.setTimeout(20000);
