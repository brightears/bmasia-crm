/**
 * @jest-environment ./scripts/jestTimezoneEnvironment.js
 * @timezone America/New_York
 */
import { describeCalendarDates } from './calendarDates.suite';

describeCalendarDates('America/New_York');
