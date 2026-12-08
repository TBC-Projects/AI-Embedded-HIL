import assert from 'node:assert/strict';
import { test } from 'node:test';
import { entryKind, formatDuration, isFinalAnswer, isNoise, previewCommitMessage, previewRunName, slugCreator, slugDescription, summarizeTurn } from './steps';
import type { LogEntry } from './workflow';

let id = 0;
const log = (source: string, message: string, details?: unknown, second = 0): LogEntry => ({
  type: 'log', id: ++id, run_id: 'turn', source, message,
  timestamp: new Date(Date.UTC(2026, 11, 1, 19, 29, second)).toISOString(),
  details: details === undefined ? null : typeof details === 'string' ? details : JSON.stringify(details),
});

// The shape of a real run: write, compile, QEMU, with housekeeping in between.
const logs = [
  log('Agent', 'Task accepted. Creating agent and runner.', undefined, 0),
  log('Agent', 'Requesting gemini-3.5-flash-lite: model call #1.', undefined, 1),
  log('Agent', 'Received Gemini response for model call #1.', undefined, 2),
  log('Agent', 'Tool call: WriteFile', { path: 'hello-uart/src/main.c', content: 'int main(void){}' }, 2),
  log('Agent', 'Tool result: WriteFile', { status: 'ok', message: 'Wrote hello-uart/src/main.c' }, 3),
  log('Agent', 'Requesting gemini-3.5-flash-lite: model call #2.', undefined, 3),
  log('Agent', 'Tool call: compile_firmware', { project_dir: 'hello-uart' }, 4),
  log('Build', 'Build succeeded: kernel.bin 1032 B', undefined, 5),
  log('Build', 'Tool result: compile_firmware', { status: 'success', summary: 'kernel.bin 1032 B' }, 5),
  log('Agent', 'Tool call: run_qemu', { artifact_id: 'firmware-1', duration_seconds: 2 }, 6),
  log('QEMU', 'QEMU observation returned.', { status: 'success', execution_status: 'observation_complete' }, 8),
  log('QEMU UART', 'Captured UART output', 'HIL:BOOT\nHello\nHIL:DONE\n', 8),
  log('Agent', 'Final answer: I compiled it.', undefined, 9),
  log('Agent', 'Runner closed; waiting updates stopped.', undefined, 10),
];

test('summarizes model calls, tools with their results, UART and duration', () => {
  const summary = summarizeTurn(logs);
  assert.equal(summary.modelCalls, 2);
  assert.deepEqual(summary.tools, [
    { name: 'WriteFile', target: 'hello-uart/src/main.c', status: 'ok', summary: 'Wrote hello-uart/src/main.c' },
    { name: 'compile_firmware', target: 'hello-uart', status: 'ok', summary: 'kernel.bin 1032 B' },
    { name: 'run_qemu', target: '2 s', status: 'ok', summary: 'observation_complete' },
  ]);
  assert.deepEqual(summary.uart, ['HIL:BOOT\nHello\nHIL:DONE\n']);
  assert.equal(summary.durationMs, 10_000);
  assert.equal(summary.errors, 0);
});

test('a failed build and an unfinished tool are reported as such', () => {
  const summary = summarizeTurn([
    log('Agent', 'Tool call: compile_firmware', { project_dir: 'demo' }),
    log('Build', 'Tool result: compile_firmware', { status: 'error', summary: 'main.c:3: error', blame: 'code' }),
    log('Agent', 'Tool call: compile_firmware', { project_dir: 'demo' }),
    log('Error', 'Gemini request failed.'),
  ]);
  assert.deepEqual(summary.tools.map(tool => [tool.status, tool.summary]), [['error', 'main.c:3: error'], ['running', '']]);
  assert.equal(summary.errors, 1);
  assert.equal(summary.durationMs, 0);
});

test('malformed details never break the summary', () => {
  const summary = summarizeTurn([log('Agent', 'Tool call: WriteFile', '{not json'), log('Agent', 'Tool result: WriteFile', 'oops')]);
  assert.deepEqual(summary.tools, [{ name: 'WriteFile', target: '', status: 'ok', summary: '' }]);
  assert.equal(summarizeTurn([]).durationMs, null);
});

test('classifies entries so housekeeping can be dimmed', () => {
  assert.deepEqual(logs.map(entryKind), ['agent', 'model', 'model', 'tool', 'tool', 'model', 'tool', 'build', 'build', 'tool', 'qemu', 'uart', 'agent', 'agent']);
  assert.equal(isNoise(logs[0]), true);
  assert.equal(isNoise(logs[3]), false);
  assert.equal(logs.filter(isFinalAnswer).length, 1);
});

test('run name previews follow the backend naming rules', () => {
  assert.equal(slugCreator('  First Last! '), 'first-last');
  assert.equal(slugDescription('UART  hello, test!'), 'uart-hello-test');
  assert.equal(previewRunName('Avery', 'uart hello test', new Date(2026, 11, 1, 9, 5)), 'avery_20261201-0905_uart-hello-test');
  assert.equal(previewRunName('', '', new Date(2026, 0, 2, 3, 4)), 'name_20260102-0304_description');
});

test('commit message preview matches the fixed format', () => {
  assert.equal(previewCommitMessage('avery_x', ''), 'run: avery_x');
  assert.equal(previewCommitMessage('avery_x', '  verified in QEMU '), 'run: avery_x — verified in QEMU');
});

test('durations read naturally', () => {
  assert.equal(formatDuration(null), '');
  assert.equal(formatDuration(12_400), '12 s');
  assert.equal(formatDuration(125_000), '2 min 5 s');
});
