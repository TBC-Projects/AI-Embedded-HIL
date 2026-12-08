export interface LogEntry {
  type: 'log';
  id?: number;
  run_id: string;
  chat_id?: string;
  timestamp: string;
  source: string;
  message: string;
  details?: string | null;
}

export interface AgentResult {
  session_id: string;
  chat_id?: string;
  run_id?: string;
  model: string;
  workspace: string;
  final_response: string;
}

export interface ChatSummary {
  id: string;
  title: string;
  created_at: string;
  updated_at: string;
  /** The shared run folder, runs/<run_name>/ (null for chats made before run folders). */
  run_name?: string | null;
  /** 'local' = started on this computer; 'pulled' = came from GitHub, read-only. */
  origin?: 'local' | 'pulled';
  /** Fields from the run's run.json, for the sidebar (null for chats made before run folders). */
  run?: RunSummary | null;
}

/** new | running | completed | stopped | failed | interrupted */
export type RunStatus = string;

export interface RunSummary {
  creator: string;
  status: RunStatus;
  turns: number;
  created_at: string;
  updated_at: string;
  continued_from: string | null;
  push_state?: PushState | null;
}

/**
 * Whether a run folder is on GitHub, on the branch Push goes to:
 * 'pushed' = identical there; 'changed' = there, but this computer has newer files;
 * 'not_pushed' = not there at all. Missing when git could not answer.
 */
export type PushState = 'pushed' | 'changed' | 'not_pushed';

export interface RepoInfo {
  /** The branch Push commits to; null when git is not on a branch. */
  branch: string | null;
  /** "origin/<branch>" when that branch exists on GitHub; null before its first push. */
  remote?: string | null;
}

/** One run folder in runs/, from its run.json. Yours or pulled from GitHub. */
export interface RunInfo {
  run_id: string;
  creator: string;
  description: string;
  created_at: string;
  updated_at: string;
  status: string;
  turns: number;
  model: string;
  code_version: string;
  continued_from: string | null;
  /** This computer's conversation for the run, if it has one. */
  local_chat_id: string | null;
  origin: 'local' | 'pulled' | null;
  active: boolean;
  push_state?: PushState | null;
}

export interface PushResult {
  run_id: string;
  branch: string;
  committed: boolean;
  /** The commit message used, e.g. "run: <run> — <note>" (null when nothing changed). */
  message?: string | null;
}

export interface ChatRun {
  run_id: string;
  chat_id: string;
  task: string;
  created_at: string;
  outcome: string;
  result: AgentResult | null;
  logs: LogEntry[];
}

export interface Conversation extends ChatSummary {
  runs: ChatRun[];
}

export interface ActiveRun {
  run_id: string;
  chat_id: string;
}

export type StreamEvent = LogEntry | {
  type: 'final';
  run_id: string;
  result: AgentResult;
};
