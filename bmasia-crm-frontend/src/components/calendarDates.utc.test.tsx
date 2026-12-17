/**
 * @jest-environment ./scripts/jestTimezoneEnvironment.js
 * @timezone UTC
 */
import { describeCalendarDates } from './calendarDates.suite';

describeCalendarDates('UTC');
