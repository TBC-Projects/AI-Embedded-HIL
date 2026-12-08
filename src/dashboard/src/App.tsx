import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { adoptChat, continueRun, createChat, deleteChat, getChat, getRepo, listChats, listRuns, pushRun, stopTask, streamTask } from './backendWorkflow';
import { mergeConversation } from './chatState';
import { ContinueDialog, DeleteDialog, NewRunDialog, PushDialog } from './Dialogs';
import { Turn } from './Turn';
import {
  Icon, MoreMenu, PUSH_TEXT, PushChip, StatusChip, ThemeSwitch, ToastView, dayGroup, fullTime, shortTime, statusLabel,
  statusTone, useTheme, type MenuItem, type Toast,
} from './ui';
import type { ActiveRun, ChatSummary, Conversation, RepoInfo, RunInfo } from './workflow';

const REFRESH_MS = 4000;   // how often the dashboard re-reads runs/ through the backend
const APP_TITLE = 'Bench / Embedded AI HIL';
const BACKEND_COMMAND = '.venv\\Scripts\\python.exe -m uvicorn src.orchestration.main:app --host 127.0.0.1 --port 8000';
const SUGGESTIONS = [
  { label: 'QEMU example', text: 'Create qemu-demo/src/main.c using hil.h. Print Hello from firmware and return 0. Compile qemu-demo, then use run_qemu for 1 second. Explain the UART output. Do not flash.' },
  { label: 'Explain the workspace', text: 'List the workspace, explore the source folders, and explain what the existing firmware does. Do not change, compile, or run anything.' },
];
const errorMessage = (error: unknown) => error instanceof TypeError
  ? 'Cannot reach the backend. Check that it is running on port 8000.'
  : error instanceof Error ? error.message : 'The request failed.';

type Filter = 'all' | 'local' | 'pulled';
type DialogState =
  | { kind: 'new' }
  | { kind: 'adopt'; chatId: string }
  | { kind: 'continue'; run: { run_id: string; description: string; creator: string } }
  | { kind: 'push'; runId: string; owner?: string }
  | { kind: 'delete'; chatId: string; title: string; runName?: string | null };

function chatStatus(chat: ChatSummary, activeRun: ActiveRun | null): string | null {
  if (activeRun?.chat_id === chat.id) return 'running';
  return chat.run?.status ?? null;
}

function Sidebar({ chats, selected, view, activeRun, repo, open, theme, onSelect, onNew, onRuns, onClose }: {
  chats: ChatSummary[]; selected: string | null; view: 'chat' | 'runs'; activeRun: ActiveRun | null;
  repo: RepoInfo | undefined; open: boolean; theme: ReturnType<typeof useTheme>;
  onSelect: (id: string) => void; onNew: () => void; onRuns: () => void; onClose: () => void;
}) {
  const [filter, setFilter] = useState<Filter>('all');
  const counts = { all: chats.length, local: chats.filter(c => c.origin !== 'pulled').length, pulled: chats.filter(c => c.origin === 'pulled').length };
  const shown = chats.filter(chat => filter === 'all' || (filter === 'pulled') === (chat.origin === 'pulled'));
  const groups: Array<[string, ChatSummary[]]> = [];
  for (const chat of shown) {
    const label = dayGroup(chat.updated_at);
    const group = groups.find(([name]) => name === label);
    if (group) group[1].push(chat); else groups.push([label, [chat]]);
  }
  return <aside className={`sidebar ${open ? 'open' : ''}`} aria-label="Runs">
    <div className="sidebar-top">
      <a className="brand" href="./"><span className="logo" aria-hidden="true">▥</span>bench <small>/ embedded AI</small></a>
      <button type="button" className="icon-button drawer-close" aria-label="Close menu" onClick={onClose}><Icon name="x" /></button>
    </div>
    <ThemeSwitch value={theme.preference} onChange={theme.setPreference} />
    <div className="sidebar-actions">
      <button type="button" className="btn new-run" onClick={onNew}><Icon name="plus" />New run</button>
      <button type="button" className={`nav-item ${view === 'runs' ? 'selected' : ''}`} onClick={onRuns} aria-current={view === 'runs' ? 'page' : undefined}>
        <Icon name="runs" />Shared runs</button>
    </div>
    <div className="tabs" role="tablist" aria-label="Filter runs">
      {(['all', 'local', 'pulled'] as const).map(name => <button key={name} type="button" role="tab" aria-selected={filter === name}
        className={filter === name ? 'on' : ''} onClick={() => setFilter(name)}
        title={name === 'local' ? 'Started on this computer' : name === 'pulled' ? 'Pulled from GitHub (read-only)' : undefined}>
        {name === 'all' ? 'All' : name === 'local' ? 'Local' : 'Pulled'}<span className="count">{counts[name]}</span></button>)}
    </div>
    <nav className="run-list">
      {!shown.length && <p className="empty-list">{filter === 'pulled' ? 'No pulled runs. Teammates’ runs appear after git pull.' : 'No runs yet.'}</p>}
      {groups.map(([label, items]) => <div key={label}>
        <p className="group-label">{label}</p>
        {items.map(chat => {
          const status = chatStatus(chat, activeRun);
          const push = chat.run?.push_state;
          const meta = [chat.run?.creator, status === 'running' ? 'running…' : shortTime(chat.updated_at),
            chat.run ? `${chat.run.turns} turn${chat.run.turns === 1 ? '' : 's'}` : ''].filter(Boolean).join(' · ');
          return <button key={chat.id} type="button" title={chat.run_name ?? 'Conversation from before run folders'}
            className={`run-item ${selected === chat.id && view === 'chat' ? 'selected' : ''}`}
            aria-current={selected === chat.id && view === 'chat' ? 'page' : undefined} onClick={() => onSelect(chat.id)}>
            <span className={`dot ${statusTone(status)}`} role="img" aria-label={statusLabel(status)} />
            <span className="run-item-text"><span className="run-item-title">{chat.title}</span><span className="run-item-meta">{meta}</span></span>
            {chat.origin === 'pulled' ? <span className="badge">pulled</span>
              : !chat.run_name ? <span className="badge">old</span>
              : push && push !== 'pushed' ? <span className="badge unpushed" title={PUSH_TEXT[push].help}>{PUSH_TEXT[push].short}</span>
              : push === 'pushed' ? <span className="pushed-mark" title={PUSH_TEXT.pushed.help}><Icon name="cloud" size={14} /><span className="sr-only">pushed</span></span>
              : null}
          </button>;
        })}
      </div>)}
    </nav>
    <div className="sidebar-footer">
      <div className="branch" title={repo?.remote ? `Push commits run folders to ${repo.remote}` : 'This branch is not on GitHub yet; the first Push creates it.'}>
        <Icon name="branch" />
        <div><span className="branch-label">Pushes go to</span>
          <span className="branch-line"><code className="branch-name">{repo === undefined ? '…' : repo.branch ?? 'no branch (detached)'}</code>
            {repo?.branch && !repo.remote && <span className="badge new-branch">new</span>}</span></div>
      </div>
    </div>
  </aside>;
}

function RunsView({ runs, loading, repo, offline, onOpen, onContinue, onPush }: {
  runs: RunInfo[]; loading: boolean; repo: RepoInfo | undefined; offline: boolean;
  onOpen: (chatId: string) => void; onContinue: (run: RunInfo) => void; onPush: (run: RunInfo) => void;
}) {
  const [query, setQuery] = useState('');
  const q = query.trim().toLowerCase();
  const shown = runs.filter(run => !q || [run.run_id, run.description, run.creator].some(value => value.toLowerCase().includes(q)));
  const unpushed = runs.filter(run => run.origin !== 'pulled' && run.push_state && run.push_state !== 'pushed').length;
  return <div className="scroll"><div className="column wide">
    <div className="note"><Icon name="info" />
      <p><strong>Push</strong> commits only that run's folder{repo?.branch ? <> to <code className="branch-name">{repo.branch}</code></> : ''} with the message <code>run: &lt;run&gt;</code> plus your optional note. <strong>Continue</strong> copies any run, yours or a teammate's, into a new run of your own; the original never changes.
        {unpushed > 0 && <> <strong className="unpushed-text">{unpushed} of your runs {unpushed === 1 ? 'is' : 'are'} not fully on GitHub yet.</strong></>}</p></div>
    <input className="search" type="search" value={query} onChange={event => setQuery(event.target.value)} placeholder="Search runs, creators, descriptions…" aria-label="Search runs" />
    {!shown.length ? <p className="empty-list">{loading ? 'Loading runs…' : runs.length ? 'No runs match your search.' : 'No runs yet. Start one with “New run”, or pull from GitHub.'}</p>
      : <table className="runs-table">
        <thead><tr><th>Run</th><th>Creator</th><th>Status</th><th>GitHub</th><th>Turns</th><th>Updated</th><th className="actions-head"><span className="sr-only">Actions</span></th></tr></thead>
        <tbody>{shown.map(run => <tr key={run.run_id}>
          <td data-label="Run"><span className="cell-title">{run.description}</span><code className="cell-id">{run.run_id}</code>
            {run.continued_from && <span className="cell-sub">continued from <code>{run.continued_from}</code></span>}</td>
          <td data-label="Creator">{run.creator}{run.origin === 'pulled' && <span className="badge">pulled</span>}</td>
          <td data-label="Status"><StatusChip status={run.active ? 'running' : run.status} /></td>
          <td data-label="GitHub">{run.origin !== 'pulled' && <PushChip state={run.push_state} branch={repo?.branch} />}</td>
          <td data-label="Turns">{run.turns}</td>
          <td data-label="Updated" title={fullTime(run.updated_at)}>{shortTime(run.updated_at)}</td>
          <td className="row-actions">
            {run.local_chat_id && <button type="button" className="btn small" onClick={() => onOpen(run.local_chat_id!)}>Open</button>}
            <button type="button" className="btn small" disabled={offline} onClick={() => onContinue(run)}>{run.origin === 'pulled' ? 'Continue as mine' : 'Continue'}</button>
            {run.origin !== 'pulled' && <button type="button" className={`btn small ${run.push_state === 'pushed' ? '' : 'primary'}`} disabled={run.active || offline}
              title={run.active ? 'Push after the run finishes' : run.push_state === 'pushed' ? 'Already on GitHub; push again only if you changed it' : undefined}
              onClick={() => onPush(run)}><Icon name="up" size={14} />Push</button>}
          </td>
        </tr>)}</tbody>
      </table>}
  </div></div>;
}

function OfflineBanner() {
  return <div className="offline" role="alert">
    <Icon name="plug" />
    <div><strong>Can't reach the backend</strong> on 127.0.0.1:8000. Start it from the repository root, then this page reconnects by itself:
      <code>{BACKEND_COMMAND}</code></div>
  </div>;
}

export default function App() {
  const theme = useTheme();
  const [chats, setChats] = useState<ChatSummary[]>([]);
  const [selected, setSelected] = useState<string | null>(null);
  const [histories, setHistories] = useState<Record<string, Conversation>>({});
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(true);
  const [stopping, setStopping] = useState(false);
  const [activeRun, setActiveRun] = useState<ActiveRun | null>(null);
  const [view, setView] = useState<'chat' | 'runs'>('chat');
  const [runs, setRuns] = useState<RunInfo[]>([]);
  const [runsLoading, setRunsLoading] = useState(false);
  const [repo, setRepo] = useState<RepoInfo | undefined>(undefined);
  const [online, setOnline] = useState(true);
  const [drawer, setDrawer] = useState(false);
  const [finished, setFinished] = useState<string | null>(null);   // tab title after a run ends unseen
  const [dialog, setDialog] = useState<DialogState | null>(null);
  const [dialogBusy, setDialogBusy] = useState(false);
  const [dialogError, setDialogError] = useState('');
  const [toast, setToast] = useState<Toast | null>(null);
  const localRun = useRef<{ id: string; chatId: string; controller: AbortController } | null>(null);
  const transcript = useRef<HTMLDivElement>(null);
  const textarea = useRef<HTMLTextAreaElement>(null);
  const follow = useRef(true);
  const current = selected ? histories[selected] : undefined;
  const summary = useMemo(() => chats.find(chat => chat.id === selected), [chats, selected]);
  const task = selected ? drafts[selected] ?? '' : '';
  const activeChat = activeRun ? chats.find(chat => chat.id === activeRun.chat_id) : undefined;
  const runningHere = !!activeRun && activeRun.chat_id === selected;
  const offline = !online;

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

  const refreshRepo = useCallback(() => { getRepo().then(setRepo).catch(() => {}); }, []);

  /** After a failed request: is the backend down, or did just that request fail? */
  const checkBackend = useCallback(async () => {
    try { setOnline((await fetch('/api/health')).ok); }
    catch { setOnline(false); }
  }, []);

  const wasOffline = useRef(false);
  useEffect(() => {
    if (offline) { wasOffline.current = true; return; }
    if (wasOffline.current) {
      wasOffline.current = false;
      setError('');
      setToast({ tone: 'ok', title: 'Backend reconnected' });
      refreshRepo();
      refreshList().then(list => { setSelected(current => current ?? list[0]?.id ?? null); }).catch(() => {});
    }
  }, [offline, refreshList, refreshRepo]);

  useEffect(() => {
    let mounted = true;
    listChats().then(data => {
      if (!mounted) return;
      setChats(data.chats); setActiveRun(data.active_run);
      const saved = localStorage.getItem('bench-chat');
      setSelected(data.chats.some(chat => chat.id === saved) ? saved : data.chats[0]?.id ?? null);
    }).catch(error => { if (mounted) { setError(errorMessage(error)); void checkBackend(); } })
      .finally(() => { if (mounted) setLoading(false); });
    refreshRepo();
    return () => {
      mounted = false;
      const run = localRun.current;
      localRun.current = null;
      run?.controller.abort();
    };
  }, [refreshRepo, checkBackend]);

  useEffect(() => {
    if (!selected) return;
    localStorage.setItem('bench-chat', selected);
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
        setOnline(true);
        const chat = selected ? list.find(item => item.id === selected) : undefined;
        const changed = chat && lastSeen.current[chat.id] !== chat.updated_at;
        if (chat) lastSeen.current[chat.id] = chat.updated_at;
        if (chat && !localRun.current && (changed || activeRun)) loadChat(chat.id).catch(() => {});
      }).catch(() => void checkBackend());
      if (viewRef.current === 'runs') listRuns().then(setRuns).catch(() => {});
      refreshRepo();   // the branch changes when someone runs git switch in a terminal
    };
    const interval = setInterval(sync, activeRun ? 2000 : REFRESH_MS);
    window.addEventListener('focus', sync);
    document.addEventListener('visibilitychange', sync);
    return () => {
      clearInterval(interval);
      window.removeEventListener('focus', sync);
      document.removeEventListener('visibilitychange', sync);
    };
  }, [activeRun, selected, refreshList, loadChat, refreshRepo, checkBackend]);

  // The tab title shows a running run, and that it finished while you were in another tab.
  useEffect(() => {
    if (activeRun) document.title = `● Running · ${activeChat?.title ?? 'run'} — bench`;
    else if (finished) document.title = `✓ ${finished} — bench`;
    else document.title = APP_TITLE;
  }, [activeRun, activeChat?.title, finished]);
  useEffect(() => {
    const seen = () => { if (!document.hidden) setFinished(null); };
    document.addEventListener('visibilitychange', seen);
    window.addEventListener('focus', seen);
    return () => { document.removeEventListener('visibilitychange', seen); window.removeEventListener('focus', seen); };
  }, []);

  useEffect(() => {
    const el = transcript.current;
    if (el && follow.current) el.scrollTop = el.scrollHeight;
  }, [current]);

  // The composer grows with its text, up to a limit.
  useEffect(() => {
    const el = textarea.current;
    if (!el) return;
    el.style.height = 'auto';
    el.style.height = `${Math.min(el.scrollHeight, 220)}px`;
  }, [task, selected]);

  // Close the slide-out sidebar with Escape, and when the window grows past the phone layout.
  useEffect(() => {
    if (!drawer) return;
    const onKey = (event: KeyboardEvent) => { if (event.key === 'Escape') setDrawer(false); };
    const wide = window.matchMedia('(min-width: 901px)');
    const onWide = () => { if (wide.matches) setDrawer(false); };
    document.addEventListener('keydown', onKey);
    wide.addEventListener('change', onWide);
    return () => { document.removeEventListener('keydown', onKey); wide.removeEventListener('change', onWide); };
  }, [drawer]);

  function openDialog(next: DialogState) { setDrawer(false); setDialog(next); setDialogError(''); setDialogBusy(false); }
  const closeDialog = useCallback(() => { setDialog(null); setDialogError(''); setDialogBusy(false); }, []);
  const closeToast = useCallback(() => setToast(null), []);

  /** Run a dialog's action: errors stay in the dialog so nothing typed is lost. */
  async function fromDialog(action: () => Promise<void>) {
    setDialogBusy(true); setDialogError('');
    try { await action(); closeDialog(); }
    catch (error) { setDialogError(errorMessage(error)); setDialogBusy(false); }
  }

  function showConversation(chat: Conversation) {
    setHistories(previous => ({ ...previous, [chat.id]: chat }));
    setChats(previous => [chat, ...previous.filter(other => other.id !== chat.id)]);
    setSelected(chat.id); setView('chat'); setError(''); setDrawer(false);
  }

  const loadRuns = useCallback(async () => {
    setRunsLoading(true);
    try { setRuns(await listRuns()); }
    catch (error) { void checkBackend(); setToast({ tone: 'err', title: 'Could not load runs', body: errorMessage(error) }); }
    finally { setRunsLoading(false); }
  }, [checkBackend]);

  function openRuns() { setView('runs'); setDrawer(false); void loadRuns(); }

  const newRun = (creator: string, description: string) => fromDialog(async () => {
    showConversation(await createChat(creator, description));
    void refreshList();
  });

  const continueShared = (runId: string, creator: string, description: string) => fromDialog(async () => {
    const chat = await continueRun(runId, creator, description || undefined);
    showConversation(chat);
    setToast({ tone: 'ok', title: 'Continued as a new run', body: chat.run_name ? `runs/${chat.run_name}/` : undefined });
    void refreshList();
  });

  const pushShared = (runId: string, creator: string, note: string) => fromDialog(async () => {
    const result = await pushRun(runId, creator, note);
    setToast(result.committed
      ? { tone: 'ok', title: `Pushed to ${result.branch}`, body: `${result.message ?? runId} · teammates get it with git pull` }
      : { tone: 'info', title: 'Already up to date', body: `${runId} had no new changes; ${result.branch} is up to date on GitHub.` });
    void refreshList();
    refreshRepo();
    if (viewRef.current === 'runs') void loadRuns();
  });

  const saveAsRun = (chatId: string, creator: string, description: string) => fromDialog(async () => {
    const chat = await adoptChat(chatId, creator, description);
    setHistories(previous => ({ ...previous, [chat.id]: chat }));
    await refreshList();
    setToast({ tone: 'ok', title: 'Saved as a run', body: chat.run_name ? `runs/${chat.run_name}/` : undefined });
  });

  const removeConversation = (id: string) => fromDialog(async () => {
    await deleteChat(id);
    setHistories(previous => { const copy = { ...previous }; delete copy[id]; return copy; });
    const remaining = await refreshList();
    if (selected === id) setSelected(remaining[0]?.id ?? null);
    setError('');
  });

  /** Tell the user a long run finished if they switched to another tab or window meanwhile. */
  function announceFinished(title: string, outcome: string) {
    if (!document.hidden) return;
    setFinished(title);
    if ('Notification' in window && Notification.permission === 'granted') {
      const note = new Notification(`Run ${outcome === 'completed' ? 'finished' : statusLabel(outcome).toLowerCase()}: ${title}`, {
        body: outcome === 'completed' ? 'The agent replied. Open bench to read it.' : 'Open bench to see what happened.',
        tag: 'bench-run',
      });
      note.onclick = () => { window.focus(); note.close(); };
    }
  }

  async function send() {
    if (!selected || localRun.current || activeRun || offline) return;
    if (!task.trim()) { setError('Enter a message first.'); return; }
    // Ask once, on a click, so the browser can notify when a long run finishes in the background.
    if ('Notification' in window && Notification.permission === 'default') void Notification.requestPermission().catch(() => {});
    const chatId = selected;
    const title = current?.title ?? 'run';
    const id = crypto.randomUUID();
    const controller = new AbortController();
    localRun.current = { id, chatId, controller };
    setActiveRun({ run_id: id, chat_id: chatId }); setStopping(false); setError(''); setFinished(null);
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
        void checkBackend();
      }
    } finally {
      if (localRun.current?.id === id) {
        localRun.current = null;
        setActiveRun(null); setStopping(false);
        // Reload the durable record, including errors, Stop, and cleanup messages.
        try {
          const saved = await getChat(chatId);
          setHistories(previous => ({ ...previous, [chatId]: saved }));
          announceFinished(title, saved.runs.find(run => run.run_id === id)?.outcome ?? 'completed');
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

  async function copyPath(path: string) {
    try { await navigator.clipboard.writeText(path); setToast({ tone: 'info', title: 'Copied', body: path }); }
    catch { setToast({ tone: 'err', title: 'Could not copy', body: path }); }
  }

  const pulled = current?.origin === 'pulled';
  const legacy = !!current && !current.run_name && !pulled;
  const status = summary ? chatStatus(summary, activeRun) : null;
  const pushState = summary?.run?.push_state;
  const lastModel = current ? [...current.runs].reverse().find(run => run.result)?.result?.model : undefined;
  const sourceOf = (chat: Conversation) => ({ run_id: chat.run_name!, description: chat.title, creator: summary?.run?.creator ?? '' });

  // Header actions: buttons on wider screens, the same actions in a "⋯" menu on phones.
  const actions: Array<MenuItem & { primary?: boolean; key: string }> = [];
  if (current?.run_name) actions.push({ key: 'continue', label: pulled ? 'Continue as mine' : 'Continue', icon: 'continue', primary: pulled,
    disabled: runningHere || offline, onClick: () => openDialog({ kind: 'continue', run: sourceOf(current) }) });
  if (current?.run_name && !pulled) actions.push({ key: 'push', label: 'Push', icon: 'up', primary: pushState !== 'pushed',
    disabled: runningHere || offline,
    title: runningHere ? 'Push after the run finishes' : pushState === 'pushed' ? 'Already on GitHub; push again only if you changed it' : 'Commit this run folder and push it',
    onClick: () => openDialog({ kind: 'push', runId: current.run_name!, owner: summary?.run?.creator }) });
  if (legacy) actions.push({ key: 'adopt', label: 'Save as a run', icon: 'plus', primary: true, disabled: !!activeRun || offline,
    onClick: () => openDialog({ kind: 'adopt', chatId: current!.id }) });
  const menuItems: MenuItem[] = [...actions];
  if (current?.run_name) menuItems.push({ label: 'Copy folder path', icon: 'copy', onClick: () => void copyPath(`runs/${current.run_name}/`) });
  if (current && !pulled) menuItems.push({ label: 'Delete run', icon: 'trash', danger: true, disabled: runningHere || offline,
    onClick: () => openDialog({ kind: 'delete', chatId: current.id, title: current.title, runName: current.run_name }) });

  const menuButton = <button type="button" className="icon-button menu-button" aria-label="Open runs menu" aria-expanded={drawer} onClick={() => setDrawer(true)}>
    <Icon name="menu" size={20} /></button>;
  const stopButton = runningHere && <button type="button" className="btn danger" onClick={stop} disabled={stopping}>
    <Icon name="stop" size={14} />{stopping ? 'Stopping…' : 'Stop'}</button>;

  return <div className={`app ${drawer ? 'drawer-open' : ''}`}>
    <Sidebar chats={chats} selected={selected} view={view} activeRun={activeRun} repo={repo} open={drawer} theme={theme}
      onSelect={id => { setSelected(id); setView('chat'); setError(''); setDrawer(false); }}
      onNew={() => openDialog({ kind: 'new' })} onRuns={openRuns} onClose={() => setDrawer(false)} />
    {drawer && <div className="drawer-scrim" onClick={() => setDrawer(false)} aria-hidden="true" />}

    <main className="main">
      {view === 'runs' ? <>
        <header className="header">
          {menuButton}
          <div className="header-text"><h1>Shared runs</h1><p className="header-sub plain">Every folder in <code>runs/</code> on this computer: yours, and ones pulled with <code>git pull</code></p></div>
          <button type="button" className="btn" onClick={() => void loadRuns()} disabled={runsLoading}><Icon name="refresh" /><span className="label">{runsLoading ? 'Loading…' : 'Refresh'}</span></button>
        </header>
        {offline && <OfflineBanner />}
        <RunsView runs={runs} loading={runsLoading} repo={repo} offline={offline}
          onOpen={chatId => { setSelected(chatId); setView('chat'); }}
          onContinue={run => openDialog({ kind: 'continue', run: { run_id: run.run_id, description: run.description, creator: run.creator } })}
          onPush={run => openDialog({ kind: 'push', runId: run.run_id, owner: run.creator })} />
      </> : <>
        <header className="header">
          {menuButton}
          <div className="header-text">
            <h1 title={current?.title}>{current?.title ?? (loading ? 'Loading…' : 'bench')}</h1>
            {current && <div className="header-sub">
              {status && <StatusChip status={status} />}
              {!pulled && <PushChip state={pushState} branch={repo?.branch} />}
              {current.run_name
                ? <button type="button" className="path" onClick={() => void copyPath(`runs/${current.run_name}/`)} title="Copy folder path">
                    <code>runs/{current.run_name}/</code><Icon name="copy" size={13} /></button>
                : <span className="detail">Conversation from before run folders</span>}
              {summary?.run?.creator && <span className="detail">by {summary.run.creator}</span>}
              {lastModel && <span className="detail mono">{lastModel}</span>}
            </div>}
          </div>
          {current && <div className="header-actions">
            <span className="chip neutral flash-chip" title="Gemini, file writes, compilation and QEMU are real. Only flashing the Raspberry Pi is simulated.">Flash simulated</span>
            {stopButton}
            <span className="wide-actions">
              {actions.map(action => <button key={action.key} type="button" className={`btn ${action.primary ? 'primary' : ''}`}
                disabled={action.disabled} title={action.title} onClick={action.onClick}><Icon name={action.icon} />{action.label}</button>)}
              {!pulled && <button type="button" className="icon-button" aria-label="Delete this run" title={runningHere ? 'Stop the run before deleting it' : 'Delete this run'}
                disabled={runningHere || offline} onClick={() => openDialog({ kind: 'delete', chatId: current.id, title: current.title, runName: current.run_name })}><Icon name="trash" /></button>}
            </span>
            <span className="narrow-actions"><MoreMenu items={menuItems} label="Run actions" /></span>
          </div>}
        </header>
        {offline && <OfflineBanner />}

        <div className="scroll" ref={transcript} onScroll={() => {
          const el = transcript.current;
          if (el) follow.current = el.scrollHeight - el.scrollTop - el.clientHeight < 80;
        }}>
          <div className="column">
            {(!current || !current.runs.length) && <div className="welcome">
              <span className="logo large" aria-hidden="true">▥</span>
              <h2>{loading ? 'Loading runs…' : selected ? 'What shall we build?' : 'Start a run'}</h2>
              <p>Ask the agent to inspect files, write firmware, compile it, or observe its UART output in QEMU. Each run keeps its files, builds, logs and conversation in its own folder in <code>runs/</code>.</p>
              {!selected && !loading && <button type="button" className="btn primary" disabled={offline} onClick={() => openDialog({ kind: 'new' })}><Icon name="plus" />New run</button>}
              {selected && !pulled && <div className="suggestions">{SUGGESTIONS.map(item => <button key={item.label} type="button" className="suggestion"
                onClick={() => { setDrafts(previous => ({ ...previous, [selected]: item.text })); textarea.current?.focus(); }}>
                <strong>{item.label}</strong><span>{item.text}</span></button>)}</div>}
            </div>}
            {current?.runs.map(run => <Turn key={run.run_id} run={run} live={activeRun?.run_id === run.run_id} />)}
          </div>
        </div>

        <div className="composer-area">
          <div className="column">
            {error && !offline && <p className="error-banner" role="alert"><Icon name="x" size={14} />{error}</p>}
            {pulled ? <div className="banner">
              <p><strong>Read-only.</strong> This run came from GitHub. To keep working on it, continue it as your own run; the original stays unchanged.</p>
              <button type="button" className="btn primary" disabled={offline} onClick={() => openDialog({ kind: 'continue', run: sourceOf(current!) })}><Icon name="continue" />Continue as mine</button>
            </div> : legacy ? <div className="banner">
              <p><strong>Not a shared run yet.</strong> This conversation is from before run folders, so it can't be pushed or continued until you save it as a run.</p>
              <button type="button" className="btn" disabled={!!activeRun || offline} onClick={() => openDialog({ kind: 'adopt', chatId: current!.id })}>Save as a run</button>
            </div> : null}
            {!pulled && <form className="composer" onSubmit={event => { event.preventDefault(); void send(); }}>
              <label className="sr-only" htmlFor="message">Message the firmware agent</label>
              <textarea id="message" ref={textarea} rows={1} value={task} disabled={!current || !!activeRun || offline}
                placeholder={offline ? 'Waiting for the backend…' : !selected ? 'Start a run to begin…' : activeRun && !runningHere ? 'Another run is working…' : current?.runs.length ? 'Ask a follow-up or request a firmware change…' : 'Ask a question or request a firmware change…'}
                onChange={event => { if (selected) setDrafts(previous => ({ ...previous, [selected]: event.target.value })); }}
                onKeyDown={event => { if ((event.ctrlKey || event.metaKey) && event.key === 'Enter') { event.preventDefault(); void send(); } }} />
              <div className="composer-row">
                {activeRun && !runningHere
                  ? <button type="button" className="link" onClick={() => { setSelected(activeRun.chat_id); setView('chat'); }}>
                      <span className="pulse" aria-hidden="true" />Running in “{activeChat?.title ?? 'another run'}”. One run at a time.</button>
                  : null}
                <span className="spacer" />
                <span className="hint keys">Ctrl + Enter</span>
                {runningHere
                  ? <button type="button" className="btn danger" onClick={stop} disabled={stopping}><Icon name="stop" size={14} />{stopping ? 'Stopping…' : 'Stop'}</button>
                  : <button className="btn primary send" type="submit" disabled={!current || !!activeRun || !task.trim() || offline} aria-label="Send"><Icon name="up" /></button>}
              </div>
            </form>}
          </div>
        </div>
      </>}
    </main>

    {dialog?.kind === 'new' && <NewRunDialog busy={dialogBusy} error={dialogError} onClose={closeDialog} onSubmit={newRun} />}
    {dialog?.kind === 'adopt' && <NewRunDialog busy={dialogBusy} error={dialogError} onClose={closeDialog} title="Save as a run" action="Save as run"
      when={current ? new Date(current.created_at) : undefined} onSubmit={(creator, description) => saveAsRun(dialog.chatId, creator, description)} />}
    {dialog?.kind === 'continue' && <ContinueDialog source={dialog.run} busy={dialogBusy} error={dialogError} onClose={closeDialog}
      onSubmit={(creator, description) => continueShared(dialog.run.run_id, creator, description)} />}
    {dialog?.kind === 'push' && <PushDialog runId={dialog.runId} owner={dialog.owner} branch={repo?.branch ?? null} busy={dialogBusy} error={dialogError}
      onClose={closeDialog} onSubmit={(creator, note) => pushShared(dialog.runId, creator, note)} />}
    {dialog?.kind === 'delete' && <DeleteDialog title={dialog.title} runName={dialog.runName} busy={dialogBusy} error={dialogError}
      onClose={closeDialog} onConfirm={() => removeConversation(dialog.chatId)} />}
    <ToastView toast={toast} onClose={closeToast} />
  </div>;
}
