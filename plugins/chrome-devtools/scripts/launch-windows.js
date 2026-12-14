#!/usr/bin/env node
/**
 * Backward-compatibility shim forwarding to ./launch.js.
 */

'use strict';

const launch = require('./launch.js');

if (require.main === module) {
  launch.main();
}

module.exports = launch;
