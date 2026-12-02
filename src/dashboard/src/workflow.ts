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
}

export interface PushResult {
  run_id: string;
  branch: string;
  committed: boolean;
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
