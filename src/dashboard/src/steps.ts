import type { LogEntry } from './workflow';

/** What a log entry is about, used for its colour and whether it is dimmed. */
export type EntryKind = 'model' | 'tool' | 'build' | 'qemu' | 'uart' | 'error' | 'agent';

export interface ToolStep {
  name: string;
  /** The most useful argument: a path, a project, or a duration. */
  target: string;
  status: 'running' | 'ok' | 'error';
  /** A short result, e.g. "kernel.bin 1032 B" or "observation_complete". */
  summary: string;
}

export interface TurnSummary {
  modelCalls: number;
  tools: ToolStep[];
  durationMs: number | null;
  /** Each QEMU UART capture, shown as a terminal block. */
  uart: string[];
  errors: number;
}

const parse = (details?: string | null): Record<string, unknown> | null => {
  if (!details) return null;
  try {
    const value = JSON.parse(details);
    return value && typeof value === 'object' ? value as Record<string, unknown> : null;
  } catch { return null; }
};

const text = (value: unknown) => typeof value === 'string' || typeof value === 'number' ? String(value) : '';

export function entryKind(entry: LogEntry): EntryKind {
  if (entry.source === 'QEMU UART') return 'uart';
  if (entry.source === 'Error') return 'error';
  if (entry.source === 'QEMU') return 'qemu';
  if (entry.source === 'Build') return 'build';
  if (/^Tool (call|result):/.test(entry.message)) return 'tool';
  if (/model call #\d+/i.test(entry.message)) return 'model';
  return 'agent';
}

/** Housekeeping lines (session setup, heartbeats, cleanup) are dimmed so real steps stand out. */
export function isNoise(entry: LogEntry): boolean {
  return entryKind(entry) === 'agent' || entryKind(entry) === 'model';
}

/** The final answer is already shown below the log, so its log line is not repeated. */
export function isFinalAnswer(entry: LogEntry): boolean {
  return entry.source === 'Agent' && entry.message.startsWith('Final answer:');
}

function toolTarget(args: Record<string, unknown> | null): string {
  if (!args) return '';
  if (args.path) return text(args.path);
  if (args.project_dir) return text(args.project_dir);
  if (args.duration_seconds !== undefined) return `${text(args.duration_seconds)} s`;
  return '';
}

function resultStatus(result: Record<string, unknown> | null): 'ok' | 'error' {
  const status = text(result?.status).toLowerCase();
  return status === 'error' || status === 'failed' ? 'error' : 'ok';
}

function resultSummary(result: Record<string, unknown> | null): string {
  if (!result) return '';
  return text(result.summary) || text(result.execution_status) || text(result.message);
}

export function summarizeTurn(logs: LogEntry[]): TurnSummary {
  const tools: ToolStep[] = [];
  const uart: string[] = [];
  let modelCalls = 0;
  let errors = 0;
  for (const entry of logs) {
    const call = /^Tool call: (.+)$/.exec(entry.message);
    const result = /^Tool result: (.+)$/.exec(entry.message);
    if (/^Requesting .*model call #\d+/i.test(entry.message)) modelCalls += 1;
    if (entry.source === 'Error') errors += 1;
    if (entry.source === 'QEMU UART' && entry.details) uart.push(entry.details);
    if (call) {
      tools.push({ name: call[1].trim(), target: toolTarget(parse(entry.details)), status: 'running', summary: '' });
      continue;
    }
    // run_qemu reports its result as a QEMU entry rather than "Tool result: run_qemu".
    const finished = result?.[1].trim() ?? (entry.source === 'QEMU' && parse(entry.details) ? 'run_qemu' : null);
    if (finished) {
      const step = [...tools].reverse().find(tool => tool.name === finished && tool.status === 'running');
      if (step) {
        const data = parse(entry.details);
        step.status = resultStatus(data);
        step.summary = resultSummary(data);
      }
    }
  }
  const times = logs.map(entry => Date.parse(entry.timestamp)).filter(Number.isFinite);
  const durationMs = times.length > 1 ? Math.max(...times) - Math.min(...times) : null;
  return { modelCalls, tools, durationMs, uart, errors };
}

export function formatDuration(ms: number | null): string {
  if (ms === null) return '';
  const seconds = Math.round(ms / 1000);
  return seconds < 60 ? `${seconds} s` : `${Math.floor(seconds / 60)} min ${seconds % 60} s`;
}

// --- run names: the same rules as clean_creator / clean_description in runs.py ----------

export function slugCreator(creator: string): string {
  return creator.trim().toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '');
}

export function slugDescription(description: string): string {
  return description.trim().toLowerCase().replace(/[^a-z0-9]+/g, ' ').trim().split(/\s+/).filter(Boolean).join('-');
}

/** The folder a new run will get: name_YYYYMMDD-HHMM_short-description. */
export function previewRunName(creator: string, description: string, when = new Date()): string {
  const pad = (n: number) => String(n).padStart(2, '0');
  const stamp = `${when.getFullYear()}${pad(when.getMonth() + 1)}${pad(when.getDate())}-${pad(when.getHours())}${pad(when.getMinutes())}`;
  return `${slugCreator(creator) || 'name'}_${stamp}_${slugDescription(description) || 'description'}`;
}

/** Mirrors commit_message() in runs.py. */
export function previewCommitMessage(runId: string, note: string): string {
  return note.trim() ? `run: ${runId} — ${note.trim()}` : `run: ${runId}`;
}
