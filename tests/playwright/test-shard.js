// Run with `node tests/playwright/test-shard.js`.
const assert = require("node:assert/strict");
const {parseShard} = require("./shard");

assert.deepEqual(parseShard("1/2"), {current: 1, total: 2});
assert.deepEqual(parseShard("2/2"), {current: 2, total: 2});
assert.deepEqual(parseShard("3/10"), {current: 3, total: 10});

const error = /is not a shard of the form <current>\/<total>/;
for (const value of ["0/2", "3/2", "1-2", "2/0", "1/", "/2", "abc"]) {
    assert.throws(() => parseShard(value), error, value);
}
