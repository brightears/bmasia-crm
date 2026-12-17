/*
 * jsdom test environment that runs one test file in a chosen time zone, whatever the zone of
 * the machine (CI runs in UTC, where time-zone mistakes do not show). In the file's docblock:
 *
 *   @jest-environment ./scripts/jestTimezoneEnvironment.js
 *   @timezone Asia/Bangkok
 *
 * It must happen here: inside a test, process.env is a copy and setting TZ has no effect.
 */
const JSDOMEnvironment = require('jest-environment-jsdom');

module.exports = class TimezoneEnvironment extends JSDOMEnvironment {
  constructor(config, context) {
    const previous = process.env.TZ;
    process.env.TZ = context.docblockPragmas.timezone;
    super(config, context);
    this.previousTimezone = previous;
  }

  async teardown() {
    await super.teardown();
    // The worker process goes on to run other test files.
    if (this.previousTimezone === undefined) delete process.env.TZ;
    else process.env.TZ = this.previousTimezone;
  }
};
