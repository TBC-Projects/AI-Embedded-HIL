import assert from 'node:assert/strict';
import { test } from 'node:test';
import { clockTime, dayGroup, fullTime, longTime, shortTime } from './ui';

// Local times, so the checks hold in any timezone the tests run in.
const now = new Date(2026, 11, 7, 15, 0);
const at = (month: number, day: number, hour: number, minute: number, second = 0, year = 2026) =>
  new Date(year, month, day, hour, minute, second).toISOString();

test('dates use one English 24-hour format regardless of browser language', () => {
  assert.equal(shortTime(at(11, 7, 9, 5), now), '09:05');
  assert.equal(shortTime(at(11, 6, 23, 59), now), 'Yesterday');
  assert.equal(shortTime(at(11, 1, 19, 28), now), 'Dec 1');
  assert.equal(shortTime(at(10, 17, 19, 36, 0, 2025), now), 'Nov 17, 2025');
  assert.equal(longTime(at(11, 1, 19, 28), now), 'Dec 1, 19:28');
  assert.equal(longTime(at(0, 2, 7, 4, 0, 2025), now), 'Jan 2, 2025, 07:04');
  assert.equal(clockTime(at(11, 1, 19, 28, 58)), '19:28:58');
  assert.equal(fullTime(at(11, 1, 0, 5, 9)), 'Dec 1, 2026, 00:05:09');
});

test('sidebar groups and bad timestamps', () => {
  assert.equal(dayGroup(at(11, 7, 1, 0), now), 'Today');
  assert.equal(dayGroup(at(11, 6, 1, 0), now), 'Yesterday');
  assert.equal(dayGroup(at(11, 1, 1, 0), now), 'Earlier');
  assert.equal(shortTime('not a date', now), '');
  assert.equal(clockTime(''), '');
});
