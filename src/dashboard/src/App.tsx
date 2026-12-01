import { useCallback, useEffect, useRef, useState } from 'react';
import Markdown from 'react-markdown';
import { adoptChat, continueRun, createChat, deleteChat, getChat, listChats, listRuns, pushRun, stopTask, streamTask } from './backendWorkflow';
import { mergeConversation } from './chatState';
import type { ActiveRun, ChatSummary, Conversation, LogEntry, RunInfo } from './workflow';

const REFRESH_MS = 4000;   // how often the dashboard re-reads runs/ through the backend
const example = 'Create qemu-demo/src/main.c using hil.h. Print Hello from firmware and return 0. Compile qemu-demo, then use run_qemu for 1 second. Explain the UART output. Do not flash.';
const errorMessage = (error: unknown) => error instanceof TypeError
  ? 'Cannot reach the backend. Check that it is running on port 8000.'
  : error instanceof Error ? error.message : 'The request failed.';

function ActivityLog({ entries }: { entries: LogEntry[] }) {
  const window = useRef<HTMLDivElement>(null);
  const follow = useRef(true);
  useEffect(() => {
    if (window.current && follow.current) window.current.scrollTop = window.current.scrollHeight;
  }, [entries]);
  return <div className="event-log" ref={window} onScroll={() => {
    const el = window.current;
    if (el) follow.current = el.scrollHeight - el.scrollTop - el.clientHeight < 60;
  }} role="log" aria-label="Backend activity and QEMU UART output" aria-live="polite" aria-relevant="additions">
    {!entries.length ? <p className="help log-empty">Waiting for backend activity…</p> : <ol>{entries.map((entry, index) =>
      <li key={entry.id ?? `${entry.run_id}-${index}`} className={entry.source === 'QEMU UART' ? 'uart-entry' : entry.source === 'Error' ? 'error-entry' : ''}>
        <div className="entry-meta"><time dateTime={entry.timestamp}>{new Date(entry.timestamp).toLocaleTimeString([], { hour12: false })}</time><span className="source">{entry.source}</span></div>
        <p className="message">{entry.message}</p>
        {entry.details && (entry.source === 'QEMU UART' || entry.source === 'QEMU'
          ? <pre>{entry.details}</pre>
          : <details><summary>Details</summary><pre>{entry.details}</pre></details>)}
      </li>)}</ol>}
  </div>;
}

/** Name and short description are typed every time; nothing is remembered. */
function NewRunForm({ busy, onStart, onCancel, action = 'Start run', busyAction = 'Starting…' }: {
  busy: boolean; onStart: (creator: string, description: string) => void; onCancel: () => void;
  action?: string; busyAction?: string;
}) {
  const [creator, setCreator] = useState('');
  const [description, setDescription] = useState('');
  const ready = creator.trim() && description.trim();
  return <form className="run-form" onSubmit={event => { event.preventDefault(); if (ready) onStart(creator.trim(), description.trim()); }}>
    <label>Your name<input value={creator} onChange={event => setCreator(event.target.value)} placeholder="Name" maxLength={60} autoFocus required /></label>
    <label>Short description<input value={description} onChange={event => setDescription(event.target.value)} placeholder="e.g. uart hello" maxLength={200} required /></label>
    <p className="help">Saved as runs/name_date-time_description/</p>
    <div className="run-form-actions"><button type="button" className="secondary" onClick={onCancel}>Cancel</button><button className="primary" disabled={!ready || busy}>{busy ? busyAction : action}</button></div>
  </form>;
}

function RunsPanel({ runs, loading, busy, message, onRefresh, onOpen, onContinue, onPush }: {
  runs: RunInfo[]; loading: boolean; busy: boolean; message: string;
  onRefresh: () => void; onOpen: (chatId: string) => void;
  onContinue: (runId: string, creator: string, description: string) => void;
  onPush: (runId: string, creator: string) => void;
}) {
  // Typed for each action, never saved.
  const [creator, setCreator] = useState('');
  const [description, setDescription] = useState('');
  const named = creator.trim().length > 0;
  return <div className="runs-panel">
    <div className="runs-intro">
      <p>Every run in <code>runs/</code> on this computer: yours, and the ones pulled from GitHub with <code>git pull</code>. <strong>Push</strong> commits only that run's folder on your current branch. <strong>Continue</strong> makes a new run of your own with the same files and conversation; the original is never changed.</p>
      <div className="runs-name"><label>Your name<input value={creator} onChange={event => setCreator(event.target.value)} placeholder="Name" maxLength={60} /></label>
        <label>Description for a continued run (optional)<input value={description} onChange={event => setDescription(event.target.value)} placeholder="e.g. uart retry" maxLength={200} /></label>
        <button type="button" className="secondary" onClick={onRefresh} disabled={loading}>{loading ? 'Loading…' : 'Refresh'}</button></div>
      {message && <p className="runs-message" role="status">{message}</p>}
    </div>
    {!runs.length ? <p className="help">{loading ? 'Loading runs…' : 'No runs yet. Start one with “New run”, or pull from GitHub.'}</p>
      : <ol className="runs-list">{runs.map(run => <li key={run.run_id} className="run-card">
        <div><code className="run-id">{run.run_id}</code>
          <p className="run-description">{run.description}</p>
          <p className="help">{run.creator} · {new Date(run.created_at).toLocaleString()} · {run.active ? 'running now' : run.status} · {run.turns} turn{run.turns === 1 ? '' : 's'}
            {run.continued_from && <> · continued from <code>{run.continued_from}</code></>}</p></div>
        <div className="run-actions">
          {run.local_chat_id && <button type="button" className="secondary" onClick={() => onOpen(run.local_chat_id!)}>Open</button>}
          <button type="button" className="secondary" disabled={!named || busy} title={named ? '' : 'Enter your name first'} onClick={() => onContinue(run.run_id, creator.trim(), description.trim())}>Continue</button>
          <button type="button" className="primary" disabled={!named || busy || run.active} title={named ? '' : 'Enter your name first'} onClick={() => onPush(run.run_id, creator.trim())}>Push</button>
        </div>
      </li>)}</ol>}
  </div>;
}

export default function App() {
  const [chats, setChats] = useState<ChatSummary[]>([]);
  const [selected, setSelected] = useState<string | null>(null);
  const [histories, setHistories] = useState<Record<string, Conversation>>({});
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(true);
  const [creating, setCreating] = useState(false);
  const [stopping, setStopping] = useState(false);
  const [activeRun, setActiveRun] = useState<ActiveRun | null>(null);
  const [view, setView] = useState<'chat' | 'runs'>('chat');
  const [showNewRun, setShowNewRun] = useState(false);
  const [adopting, setAdopting] = useState<'closed' | 'open' | 'saving'>('closed');
  const [runs, setRuns] = useState<RunInfo[]>([]);
  const [runsLoading, setRunsLoading] = useState(false);
  const [runsBusy, setRunsBusy] = useState(false);
  const [runsMessage, setRunsMessage] = useState('');
  const localRun = useRef<{ id: string; chatId: string; controller: AbortController } | null>(null);
  const transcript = useRef<HTMLDivElement>(null);
  const follow = useRef(true);
  const current = selected ? histories[selected] : undefined;
  const task = selected ? drafts[selected] ?? '' : '';

  const loadChat = useCallback(async (id: string) => {
    const incoming = await getChat(id);
    setHistories(previous => ({ ...previous, [id]: mergeConversation(previous[id], incoming) }));
  }, []);

  const refreshList = useCallback(async () => {
    const data = await listChats();
    setChats(data.chats);
    if (!localRun.current) setActiveRun(data.active_run);
    // Keep the open conversation in step with runs/: it may have been deleted or updated elsewhere.
    const ids = new Set(data.chats.map(chat => chat.id));
    setHistories(previous => Object.fromEntries(Object.entries(previous).filter(([id]) => ids.has(id))));
    setSelected(current => current && !ids.has(current) ? data.chats[0]?.id ?? null : current);
    return data.chats;
  }, []);

  useEffect(() => {
    let mounted = true;
    listChats().then(data => {
      if (!mounted) return;
      setChats(data.chats); setActiveRun(data.active_run);
      const saved = localStorage.getItem('bench-chat');
      setSelected(data.chats.some(chat => chat.id === saved) ? saved : data.chats[0]?.id ?? null);
    }).catch(error => { if (mounted) setError(errorMessage(error)); })
      .finally(() => { if (mounted) setLoading(false); });
    return () => {
      mounted = false;
      const run = localRun.current;
      localRun.current = null;
      run?.controller.abort();
    };
  }, []);

  useEffect(() => {
    if (!selected) return;
    localStorage.setItem('bench-chat', selected);
    setAdopting('closed');
    follow.current = true;
    loadChat(selected).catch(error => setError(errorMessage(error)));
  }, [selected, loadChat]);

  // Stay in sync with runs/: deletions, git pulls, other tabs and teammates' runs show up
  // without a reload. Faster while a run is active elsewhere, and on returning to the tab.
  const lastSeen = useRef<Record<string, string>>({});
  const viewRef = useRef(view);
  viewRef.current = view;
  useEffect(() => {
    const sync = () => {
      if (document.hidden) return;
      refreshList().then(list => {
        const chat = selected ? list.find(item => item.id === selected) : undefined;
        const changed = chat && lastSeen.current[chat.id] !== chat.updated_at;
        if (chat) lastSeen.current[chat.id] = chat.updated_at;
        if (chat && !localRun.current && (changed || activeRun)) loadChat(chat.id).catch(() => {});
      }).catch(() => {});
      if (viewRef.current === 'runs') listRuns().then(setRuns).catch(() => {});
    };
    const interval = setInterval(sync, activeRun ? 2000 : REFRESH_MS);
    window.addEventListener('focus', sync);
    document.addEventListener('visibilitychange', sync);
    return () => {
      clearInterval(interval);
      window.removeEventListener('focus', sync);
      document.removeEventListener('visibilitychange', sync);
    };
  }, [activeRun, selected, refreshList, loadChat]);

  useEffect(() => {
    const el = transcript.current;
    if (el && follow.current) el.scrollTop = el.scrollHeight;
  }, [current]);

  function showConversation(chat: Conversation) {
    setHistories(previous => ({ ...previous, [chat.id]: chat }));
    setChats(previous => [chat, ...previous.filter(other => other.id !== chat.id)]);
    setSelected(chat.id); setView('chat');
  }

  async function newConversation(creator: string, description: string) {
    if (creating) return;
    setCreating(true); setError('');
    try {
      showConversation(await createChat(creator, description));
      setShowNewRun(false);
    } catch (error) { setError(errorMessage(error)); }
    finally { setCreating(false); }
  }

  const loadRuns = useCallback(async () => {
    setRunsLoading(true);
    try { setRuns(await listRuns()); }
    catch (error) { setRunsMessage(errorMessage(error)); }
    finally { setRunsLoading(false); }
  }, []);

  function openRuns() { setView('runs'); setRunsMessage(''); void loadRuns(); }

  async function continueSharedRun(runId: string, creator: string, description: string) {
    setRunsBusy(true); setRunsMessage('');
    try { showConversation(await continueRun(runId, creator, description || undefined)); }
    catch (error) { setRunsMessage(errorMessage(error)); }
    finally { setRunsBusy(false); }
  }

  async function pushSharedRun(runId: string, creator: string) {
    setRunsBusy(true); setRunsMessage(`Pushing ${runId}…`);
    try {
      const result = await pushRun(runId, creator);
      setRunsMessage(result.committed
        ? `Pushed ${runId} to branch ${result.branch}. Teammates get it with git pull.`
        : `${runId} had no new changes; branch ${result.branch} is up to date on GitHub.`);
    } catch (error) { setRunsMessage(errorMessage(error)); }
    finally { setRunsBusy(false); }
  }

  async function saveAsRun(chatId: string, creator: string, description: string) {
    setAdopting('saving'); setError('');
    try {
      const chat = await adoptChat(chatId, creator, description);
      setHistories(previous => ({ ...previous, [chat.id]: chat }));
      await refreshList();
      setAdopting('closed');
    } catch (error) { setError(errorMessage(error)); setAdopting('open'); }
  }

  async function removeConversation(id: string) {
    if (!window.confirm('Delete this run? Its conversation and its folder in runs/ (files, builds, logs) are deleted on this computer. If it was already pushed, git will show the deletion.')) return;
    try {
      await deleteChat(id);
      setHistories(previous => { const copy = { ...previous }; delete copy[id]; return copy; });
      const remaining = await refreshList();
      if (selected === id) setSelected(remaining[0]?.id ?? null);
      setError('');
    } catch (error) { setError(errorMessage(error)); }
  }

  async function send() {
    if (!selected || localRun.current || activeRun) return;
    if (!task.trim()) { setError('Enter a message first.'); return; }
    const chatId = selected;
    const id = crypto.randomUUID();
    const controller = new AbortController();
    localRun.current = { id, chatId, controller };
    setActiveRun({ run_id: id, chat_id: chatId }); setStopping(false); setError('');
    setDrafts(previous => ({ ...previous, [chatId]: '' }));
    follow.current = true;
    setHistories(previous => ({ ...previous, [chatId]: {
      ...previous[chatId], runs: [...previous[chatId].runs, {
        run_id: id, chat_id: chatId, task: task.trim(), created_at: new Date().toISOString(),
        outcome: 'running', result: null, logs: [],
      }],
    } }));
    try {
      await streamTask(task.trim(), id, event => {
        if (localRun.current?.id !== id || event.run_id !== id) return;
        setHistories(previous => ({ ...previous, [chatId]: {
          ...previous[chatId], runs: previous[chatId].runs.map(run => run.run_id !== id ? run : event.type === 'log'
            ? { ...run, logs: [...run.logs.filter(log => !event.id || log.id !== event.id), event] }
            : { ...run, result: event.result, outcome: 'completed' }),
        } }));
      }, controller.signal, chatId);
    } catch (error) {
      if (localRun.current?.id === id && !controller.signal.aborted) {
        setError(errorMessage(error));
        setDrafts(previous => ({ ...previous, [chatId]: task }));
      }
    } finally {
      if (localRun.current?.id === id) {
        localRun.current = null;
        setActiveRun(null); setStopping(false);
        // Reload the durable record, including errors, Stop, and cleanup messages.
        try {
          const saved = await getChat(chatId);
          setHistories(previous => ({ ...previous, [chatId]: saved }));
          await refreshList();
        } catch (error) { setError(errorMessage(error)); }
      }
    }
  }

  async function stop() {
    if (!activeRun || stopping) return;
    setStopping(true);
    try {
      const stopped = await stopTask(activeRun.run_id);
      if (!stopped && localRun.current?.id === activeRun.run_id) localRun.current.controller.abort();
      if (!localRun.current) {
        setActiveRun(null); setStopping(false);
        if (selected) await loadChat(selected);
        await refreshList();
      }
    } catch (error) { setError(errorMessage(error)); setStopping(false); }
  }

  return <div className="chat-app">
    <aside className="sidebar" aria-label="Conversations">
      <a className="brand" href="./"><span className="brand-icon" aria-hidden="true">▥</span> bench <span>/ embedded AI</span></a>
      {showNewRun
        ? <NewRunForm busy={creating} onStart={newConversation} onCancel={() => setShowNewRun(false)} />
        : <button className="new-chat" onClick={() => { setShowNewRun(true); setError(''); }} disabled={creating}>＋ New run</button>}
      <button className={`runs-button ${view === 'runs' ? 'selected' : ''}`} onClick={openRuns}>⇅ Shared runs</button>
      <p className="eyebrow sidebar-label">CONVERSATIONS</p>
      <nav>{chats.map(chat => <div key={chat.id} className={`chat-row ${selected === chat.id && view === 'chat' ? 'selected' : ''}`}>
        <button className="chat-select" title={chat.run_name ?? undefined} aria-current={selected === chat.id ? 'page' : undefined} onClick={() => { setSelected(chat.id); setView('chat'); setError(''); }}>{chat.title}{chat.run_name && <small className="chat-run-name">{chat.origin === 'pulled' ? 'from GitHub · ' : ''}{chat.run_name}</small>}</button>
        {chat.origin !== 'pulled' && <button className="delete-chat" aria-label={`Delete ${chat.title}`} title="Delete this run and its folder" disabled={activeRun?.chat_id === chat.id} onClick={() => removeConversation(chat.id)}>×</button>}
      </div>)}</nav>
      <div className="sidebar-note"><strong>One folder per run</strong><p>Each run keeps its own files, builds, QEMU logs and chat in runs/. Push a run to share it; continue anyone's run.</p><span>THE BORING CLUB · HIL PROJECT</span></div>
    </aside>
    <main className="chat-main">
      <header className="chat-header"><div><p className="eyebrow">{view === 'runs' ? 'SHARED RUN HISTORY' : current?.run_name ?? 'FIRMWARE WORKSPACE'}</p><h1>{view === 'runs' ? 'Shared runs' : current?.title ?? 'Write. Run. Observe.'}</h1></div><span>Local agent · physical flashing simulated</span></header>
      {view === 'runs' ? <RunsPanel runs={runs} loading={runsLoading} busy={runsBusy} message={runsMessage} onRefresh={() => void loadRuns()}
        onOpen={chatId => { setSelected(chatId); setView('chat'); }} onContinue={continueSharedRun} onPush={pushSharedRun} /> : <>
      <div className="transcript" ref={transcript} onScroll={() => {
        const el = transcript.current;
        if (el) follow.current = el.scrollHeight - el.scrollTop - el.clientHeight < 80;
      }}>
        {(!current || !current.runs.length) && <div className="welcome"><span aria-hidden="true">⌁</span><h2>{loading ? 'Loading conversations…' : selected ? 'What shall we build?' : 'Start a conversation.'}</h2><p>Ask the agent to inspect files, write firmware, compile it, or observe its UART output in QEMU.</p><p>Each run has its own folder in runs/ with its files, builds, QEMU logs and conversation.</p>{!selected && <button className="primary" onClick={() => setShowNewRun(true)} disabled={creating || loading}>＋ New run</button>}</div>}
        {current?.runs.map(run => <article className="turn" key={run.run_id}>
          <div className="user-message"><div className="message-label">YOU <time dateTime={run.created_at}>{new Date(run.created_at).toLocaleString()}</time></div><p>{run.task}</p></div>
          <details className="run-log" open={activeRun?.run_id === run.run_id ? true : undefined}>
            <summary>Activity log <span>{run.logs.length} entries · includes QEMU output</span></summary>
            <ActivityLog entries={run.logs} />
          </details>
          {run.result ? <div className="assistant-message"><div className="message-label">BENCH AGENT <span>{run.result.model}</span></div><div className="answer"><Markdown skipHtml>{run.result.final_response}</Markdown></div></div>
            : activeRun?.run_id !== run.run_id && <p className="help no-answer">No final reply for this turn. See the activity log for details.</p>}
        </article>)}
      </div>
      <div className="composer-area">
        {error && <p className="error" role="alert">{error}</p>}
        {current && !current.run_name && current.origin !== 'pulled' && (adopting === 'closed'
          ? <div className="read-only-note"><p><strong>Not a shared run yet:</strong> this conversation is from before run folders, so it has no folder in runs/ and can't be pushed or continued.</p>
              <button type="button" className="secondary" disabled={!!activeRun} onClick={() => setAdopting('open')}>Save as a run</button></div>
          : <div className="adopt-form"><NewRunForm busy={adopting === 'saving'} action="Save as run" busyAction="Saving…"
              onStart={(creator, description) => void saveAsRun(current.id, creator, description)} onCancel={() => setAdopting('closed')} /></div>)}
        {current?.origin === 'pulled' ? <div className="read-only-note">
          <p><strong>Read-only:</strong> this run came from GitHub ({current.run_name}). To keep working on it, continue it as your own run; the original stays unchanged.</p>
          <button type="button" className="primary" onClick={openRuns}>Continue in Shared runs</button>
        </div> : <form className="composer" onSubmit={event => { event.preventDefault(); void send(); }}>
          <label className="sr-only" htmlFor="message">Message the firmware agent</label>
          <textarea id="message" value={task} disabled={!current || !!activeRun} placeholder={selected ? 'Ask a question or request a firmware change…' : 'Create a conversation to begin…'} onChange={event => { if (selected) setDrafts(previous => ({ ...previous, [selected]: event.target.value })); }} onKeyDown={event => {
            if ((event.ctrlKey || event.metaKey) && event.key === 'Enter') { event.preventDefault(); void send(); }
          }} />
          <div className="composer-actions"><button type="button" className="example-button" disabled={!current || !!activeRun} onClick={() => { if (selected) setDrafts(previous => ({ ...previous, [selected]: example })); }}>Use QEMU example</button><div><button type="button" className="secondary" disabled={!activeRun || stopping} onClick={stop}>{stopping ? 'Stopping…' : 'Stop'}</button><button className="primary" type="submit" disabled={!current || !!activeRun || !task.trim()}>Send ↑</button></div></div>
        </form>}
        <p className="composer-note">Real model calls, files, builds, and QEMU. One run at a time. Saved chat history does not restore earlier file versions.</p>
      </div></>}
    </main>
  </div>;
}
