import type { ActiveRun, ChatSummary, Conversation, PushResult, RepoInfo, RunInfo, StreamEvent } from './workflow';

// HTTP chunks can split a JSON line or even a UTF-8 character anywhere.
export async function readEvents(
  body: ReadableStream<Uint8Array>,
  onEvent: (event: StreamEvent) => void,
): Promise<void> {
  const reader = body.getReader();
  const decoder = new TextDecoder();
  let pending = '';
  try {
    while (true) {
      const { value, done } = await reader.read();
      pending += decoder.decode(value, { stream: !done });
      const lines = pending.split('\n');
      pending = lines.pop() ?? '';
      for (const line of lines) {
        if (line.trim()) onEvent(JSON.parse(line) as StreamEvent);
      }
      if (done) break;
    }
    if (pending.trim()) onEvent(JSON.parse(pending) as StreamEvent);
  } finally {
    reader.releaseLock();
  }
}

async function requireSuccess(response: Response): Promise<void> {
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    throw new Error(typeof body?.detail === 'string'
      ? body.detail : `Backend request failed (HTTP ${response.status}).`);
  }
}

export async function streamTask(
  task: string,
  runId: string,
  onEvent: (event: StreamEvent) => void,
  signal: AbortSignal,
  chatId?: string,
): Promise<void> {
  const response = await fetch(`/api/tasks/stream?run_id=${encodeURIComponent(runId)}`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ task, ...(chatId ? { chat_id: chatId } : {}) }), signal,
  });
  await requireSuccess(response);
  if (!response.body) throw new Error('The backend returned no log stream.');
  await readEvents(response.body, onEvent);
}

export async function stopTask(runId: string): Promise<boolean> {
  const response = await fetch(`/api/tasks/${encodeURIComponent(runId)}/stop`, { method: 'POST' });
  // The run can finish naturally just before Stop reaches the server.
  if (response.status !== 404) await requireSuccess(response);
  return response.status !== 404;
}

export async function listChats(): Promise<{ chats: ChatSummary[]; active_run: ActiveRun | null }> {
  const response = await fetch('/api/chats');
  await requireSuccess(response);
  return response.json();
}

const postJson = (url: string, body: unknown) => fetch(url, {
  method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
});

/** Start a new run: the backend creates runs/<name>_<YYYYMMDD-HHMM>_<description>/. */
export async function createChat(creator: string, description: string): Promise<Conversation> {
  const response = await postJson('/api/chats', { creator, description });
  await requireSuccess(response);
  return response.json();
}

/** Save a conversation from before run folders as a run, credited to `creator`. */
export async function adoptChat(chatId: string, creator: string, description: string): Promise<Conversation> {
  const response = await postJson(`/api/chats/${encodeURIComponent(chatId)}/adopt`, { creator, description });
  await requireSuccess(response);
  return response.json();
}

export async function listRuns(): Promise<RunInfo[]> {
  const response = await fetch('/api/runs');
  await requireSuccess(response);
  return (await response.json()).runs;
}

/** Continue any run as a new run of your own; the original folder is never changed. */
export async function continueRun(runId: string, creator: string, description?: string): Promise<Conversation> {
  const response = await postJson(`/api/runs/${encodeURIComponent(runId)}/continue`,
    { creator, ...(description ? { description } : {}) });
  await requireSuccess(response);
  return response.json();
}

/**
 * Commit only this run's folder on the current branch and push it to GitHub.
 * The commit message is fixed ("run: <run>"); an optional one-line note is appended.
 */
export async function pushRun(runId: string, creator: string, note?: string): Promise<PushResult> {
  const response = await postJson(`/api/runs/${encodeURIComponent(runId)}/push`,
    { creator, ...(note?.trim() ? { note: note.trim() } : {}) });
  await requireSuccess(response);
  return response.json();
}

/** The git branch Push commits to (null when git is not on a branch). */
export async function getRepo(): Promise<RepoInfo> {
  const response = await fetch('/api/repo');
  await requireSuccess(response);
  return response.json();
}

export async function getChat(id: string): Promise<Conversation> {
  const response = await fetch(`/api/chats/${encodeURIComponent(id)}`);
  await requireSuccess(response);
  return response.json();
}

export async function deleteChat(id: string): Promise<void> {
  const response = await fetch(`/api/chats/${encodeURIComponent(id)}`, { method: 'DELETE' });
  await requireSuccess(response);
}
