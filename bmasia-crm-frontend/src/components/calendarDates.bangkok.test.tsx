/**
 * @jest-environment ./scripts/jestTimezoneEnvironment.js
 * @timezone Asia/Bangkok
 */
import { describeCalendarDates } from './calendarDates.suite';

describeCalendarDates('Asia/Bangkok');
