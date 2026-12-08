import { useEffect, useMemo, useRef } from 'react';
import Markdown from 'react-markdown';
import { entryKind, formatDuration, isFinalAnswer, isNoise, summarizeTurn, type EntryKind, type ToolStep } from './steps';
import { Elapsed, Icon, StatusChip, clockTime, fullTime, longTime } from './ui';
import type { ChatRun, LogEntry } from './workflow';

const KIND_LABEL: Record<EntryKind, string> = {
  model: 'model', tool: 'tool', build: 'build', qemu: 'qemu', uart: 'uart', error: 'error', agent: 'agent',
};

const TOOL_ICON: Record<string, string> = { WriteFile: '✎', EditFile: '✎', ReadFile: '◱', list_directory: '▤', compile_firmware: '⚙', run_qemu: '▶', flash_firmware: '⚡' };
const toolTone = (name: string) => name === 'compile_firmware' ? 'build' : name === 'run_qemu' ? 'uart' : name === 'flash_firmware' ? 'warn' : 'tool';

function ToolPill({ step }: { step: ToolStep }) {
  return <span className={`pill ${toolTone(step.name)}`} title={step.summary || undefined}>
    <span aria-hidden="true">{TOOL_ICON[step.name] ?? '•'}</span>{step.name}
    {step.target && <span className="pill-dim">{step.target}</span>}
    {step.status === 'ok' && <span className="pill-ok" aria-label="succeeded"><Icon name="check" size={12} /></span>}
    {step.status === 'error' && <span className="pill-err" aria-label="failed"><Icon name="x" size={12} /></span>}
    {step.status === 'running' && <span className="pulse" aria-label="running" />}
    {step.summary && step.name === 'compile_firmware' && <span className="pill-dim">{step.summary}</span>}
  </span>;
}

function Timeline({ entries, live }: { entries: LogEntry[]; live: boolean }) {
  const list = useRef<HTMLOListElement>(null);
  const follow = useRef(true);
  useEffect(() => {
    if (live && list.current && follow.current) list.current.scrollTop = list.current.scrollHeight;
  }, [entries, live]);
  const shown = entries.filter(entry => !isFinalAnswer(entry));
  if (!shown.length) return <p className="timeline-empty">Waiting for backend activity…</p>;
  return <ol className="timeline" ref={list} role="log" aria-label="Backend activity" aria-live={live ? 'polite' : 'off'}
    onScroll={() => { const el = list.current; if (el) follow.current = el.scrollHeight - el.scrollTop - el.clientHeight < 40; }}>
    {shown.map((entry, index) => {
      const kind = entryKind(entry);
      const row = <>
        <time dateTime={entry.timestamp} title={fullTime(entry.timestamp)}>{clockTime(entry.timestamp)}</time>
        <span className={`kind ${kind}`}>{KIND_LABEL[kind]}</span>
        <span className="line" title={entry.message}>{entry.message}</span>
      </>;
      const className = `${isNoise(entry) ? 'noise' : ''} ${kind === 'error' ? 'is-error' : ''}`;
      // UART text is shown in its own terminal block below, so it is not repeated here.
      return <li key={entry.id ?? `${entry.run_id}-${index}`} className={className}>
        {entry.details && kind !== 'uart'
          ? <details><summary>{row}<span className="more">details<Icon name="chevron" size={12} /></span></summary><pre>{entry.details}</pre></details>
          : <div className="row">{row}</div>}
      </li>;
    })}
  </ol>;
}

export function Terminal({ text, index, count }: { text: string; index: number; count: number }) {
  const lines = text.replace(/\n$/, '').split('\n');
  return <figure className="terminal">
    <figcaption><span className="terminal-dot" aria-hidden="true" />QEMU UART{count > 1 && <span> · capture {index + 1} of {count}</span>}</figcaption>
    <pre>{lines.map((line, i) => <span key={i} className={/^HIL:/.test(line) ? 'hil' : undefined}>{line}{'\n'}</span>)}</pre>
  </figure>;
}

export function Turn({ run, live }: { run: ChatRun; live: boolean }) {
  const summary = useMemo(() => summarizeTurn(run.logs), [run.logs]);
  const outcome = live ? 'running' : run.outcome;
  const failedTools = summary.tools.filter(tool => tool.status === 'error').length;
  const facts = [
    summary.modelCalls ? `${summary.modelCalls} model call${summary.modelCalls === 1 ? '' : 's'}` : '',
    summary.tools.length ? `${summary.tools.length} tool${summary.tools.length === 1 ? '' : 's'}` : '',
    !live ? formatDuration(summary.durationMs) : '',
  ].filter(Boolean).join(' · ');
  return <article className="turn">
    <div className="prompt">
      <div className="prompt-meta">You · <time dateTime={run.created_at} title={fullTime(run.created_at)}>{longTime(run.created_at)}</time>
        {(run as ChatRun & { imported_from?: string }).imported_from && <span className="badge">copied</span>}</div>
      <p>{run.task}</p>
    </div>

    <details className="steps" open={live ? true : undefined}>
      <summary>
        <span className="steps-title"><Icon name="chevron" size={14} />Steps</span>
        <span className="steps-facts">{facts || `${run.logs.length} log entries`}</span>
        <span className="spacer" />
        {live ? <StatusChip status="running"><span className="mono"> · <Elapsed since={run.created_at} /></span></StatusChip>
          : failedTools ? <span className="chip err"><i aria-hidden="true" />{failedTools} tool error{failedTools === 1 ? '' : 's'}</span>
          : outcome === 'completed' && summary.tools.length ? <span className="chip ok"><i aria-hidden="true" />All tools succeeded</span>
          : outcome !== 'completed' ? <StatusChip status={outcome} /> : null}
      </summary>
      {summary.tools.length > 0 && <div className="pills">{summary.tools.map((step, i) => <ToolPill key={i} step={step} />)}</div>}
      <Timeline entries={run.logs} live={live} />
    </details>

    {summary.uart.map((text, i) => <Terminal key={i} text={text} index={i} count={summary.uart.length} />)}

    {run.result
      ? <div className="answer">
          <div className="answer-meta"><span className="logo small" aria-hidden="true">▥</span><strong>Bench agent</strong><span>{run.result.model}</span></div>
          <div className="markdown"><Markdown skipHtml>{run.result.final_response}</Markdown></div>
        </div>
      : live
        ? <p className="working"><span className="pulse" aria-hidden="true" />Working… watch the steps above.</p>
        : <p className="no-answer"><StatusChip status={run.outcome} /> No final reply for this turn. Open the steps above to see what happened.</p>}
  </article>;
}
