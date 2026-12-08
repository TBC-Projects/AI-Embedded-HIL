import { useEffect, useRef, useState, type ReactNode } from 'react';
import type { PushState } from './workflow';

const ICONS = {
  plus: 'M12 5v14M5 12h14',
  up: 'M12 19V5M5 12l7-7 7 7',
  copy: 'M9 9h10v10H9zM5 15V5h10',
  trash: 'M4 7h16M10 11v6M14 11v6M6 7l1 13h10l1-13M9 7V4h6v3',
  refresh: 'M20 11a8 8 0 0 0-14.9-3M4 4v4h4M4 13a8 8 0 0 0 14.9 3M20 20v-4h-4',
  branch: 'M6 3v12M18 9a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM6 21a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM18 9a9 9 0 0 1-9 9',
  stop: 'M7 7h10v10H7z',
  chevron: 'M9 6l6 6-6 6',
  continue: 'M5 12h14M13 6l6 6-6 6',
  info: 'M12 16v-5M12 8h.01M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18z',
  check: 'M5 12l5 5 9-10',
  x: 'M6 6l12 12M18 6L6 18',
  runs: 'M4 6h16M4 12h16M4 18h10',
  menu: 'M4 6h16M4 12h16M4 18h16',
  more: 'M5 12h.01M12 12h.01M19 12h.01',
  sun: 'M12 17a5 5 0 1 0 0-10 5 5 0 0 0 0 10zM12 1v2M12 21v2M4.2 4.2l1.4 1.4M18.4 18.4l1.4 1.4M1 12h2M21 12h2M4.2 19.8l1.4-1.4M18.4 5.6l1.4-1.4',
  moon: 'M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z',
  monitor: 'M3 4h18v12H3zM8 20h8M12 16v4',
  cloud: 'M7 18a5 5 0 1 1 .9-9.9A6 6 0 0 1 19 9.5 4.5 4.5 0 0 1 17.5 18z',
  plug: 'M9 2v6M15 2v6M6 8h12v4a6 6 0 0 1-12 0zM12 18v4',
} as const;

export type IconName = keyof typeof ICONS;

export function Icon({ name, size = 16 }: { name: IconName; size?: number }) {
  return <svg className="icon" width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor"
    strokeWidth={2} strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d={ICONS[name]} /></svg>;
}

const STATUS: Record<string, { label: string; tone: string }> = {
  new: { label: 'New', tone: 'neutral' },
  running: { label: 'Running', tone: 'run' },
  completed: { label: 'Completed', tone: 'ok' },
  stopped: { label: 'Stopped', tone: 'warn' },
  failed: { label: 'Failed', tone: 'err' },
  interrupted: { label: 'Interrupted', tone: 'err' },
};

export const statusTone = (status?: string | null) => STATUS[status ?? '']?.tone ?? 'neutral';
export const statusLabel = (status?: string | null) => STATUS[status ?? '']?.label ?? (status || 'Unknown');

export function StatusChip({ status, children }: { status?: string | null; children?: ReactNode }) {
  const info = STATUS[status ?? ''] ?? { label: status || 'Unknown', tone: 'neutral' };
  return <span className={`chip ${info.tone}`}><i aria-hidden="true" />{info.label}{children}</span>;
}

// --- pushed or not -------------------------------------------------------------

export const PUSH_TEXT: Record<PushState, { label: string; short: string; help: string }> = {
  pushed: { label: 'On GitHub', short: 'pushed', help: 'This run folder is on GitHub and matches this computer.' },
  changed: { label: 'Changes not pushed', short: 'changed', help: 'This run is on GitHub, but this computer has newer files (for example new turns). Push again to share them.' },
  not_pushed: { label: 'Not pushed', short: 'not pushed', help: 'This run is only on this computer. Push it to share it with the club.' },
};

export function PushChip({ state, branch }: { state?: PushState | null; branch?: string | null }) {
  if (!state) return null;
  const text = PUSH_TEXT[state];
  const where = branch ? ` (branch ${branch})` : '';
  return <span className={`chip ${state === 'pushed' ? 'pushed' : 'unpushed'}`} title={text.help + where}>
    <Icon name={state === 'pushed' ? 'cloud' : 'up'} size={12} />{text.label}</span>;
}

// --- dates: one format everywhere (English, 24-hour), whatever the browser language ---

const LOCALE = 'en-US';
const format = (options: Intl.DateTimeFormatOptions) => new Intl.DateTimeFormat(LOCALE, { hourCycle: 'h23', ...options });
const CLOCK = format({ hour: '2-digit', minute: '2-digit' });
const CLOCK_SECONDS = format({ hour: '2-digit', minute: '2-digit', second: '2-digit' });
const DAY = format({ month: 'short', day: 'numeric' });
const DAY_YEAR = format({ month: 'short', day: 'numeric', year: 'numeric' });
const FULL = format({ month: 'short', day: 'numeric', year: 'numeric', hour: '2-digit', minute: '2-digit', second: '2-digit' });

const parse = (iso: string) => { const date = new Date(iso); return Number.isNaN(date.getTime()) ? null : date; };
const sameDay = (a: Date, b: Date) => a.toDateString() === b.toDateString();
const isYesterday = (date: Date, now: Date) => { const y = new Date(now); y.setDate(now.getDate() - 1); return sameDay(date, y); };

/** "19:28" today, "Yesterday", "Dec 1" this year, "Dec 1, 2025" before. */
export function shortTime(iso: string, now = new Date()): string {
  const date = parse(iso);
  if (!date) return '';
  if (sameDay(date, now)) return CLOCK.format(date);
  if (isYesterday(date, now)) return 'Yesterday';
  return (date.getFullYear() === now.getFullYear() ? DAY : DAY_YEAR).format(date);
}

/** "Dec 1, 19:28" (with the year when it is not this year). */
export function longTime(iso: string, now = new Date()): string {
  const date = parse(iso);
  if (!date) return '';
  return `${(date.getFullYear() === now.getFullYear() ? DAY : DAY_YEAR).format(date)}, ${CLOCK.format(date)}`;
}

/** "19:28:58", for log lines. */
export const clockTime = (iso: string) => { const date = parse(iso); return date ? CLOCK_SECONDS.format(date) : ''; };
/** "Dec 1, 2026, 19:28:58", for tooltips. */
export const fullTime = (iso: string) => { const date = parse(iso); return date ? FULL.format(date) : ''; };

export function dayGroup(iso: string, now = new Date()): string {
  const date = parse(iso);
  if (!date) return 'Earlier';
  if (sameDay(date, now)) return 'Today';
  if (isYesterday(date, now)) return 'Yesterday';
  return 'Earlier';
}

/** Live "m:ss" since a timestamp, for a running turn. */
export function Elapsed({ since }: { since: string }) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => { const timer = setInterval(() => setNow(Date.now()), 1000); return () => clearInterval(timer); }, []);
  const seconds = Math.max(0, Math.floor((now - Date.parse(since)) / 1000));
  return <>{Math.floor(seconds / 60)}:{String(seconds % 60).padStart(2, '0')}</>;
}

// --- theme: System (follows the device), Light or Dark; remembered by this browser ---

export type ThemePreference = 'system' | 'light' | 'dark';
const THEME_KEY = 'bench-theme';
const THEME_COLOR = { dark: '#0e1013', light: '#f6f7f9' };

function resolveTheme(preference: ThemePreference): 'light' | 'dark' {
  if (preference !== 'system') return preference;
  return window.matchMedia?.('(prefers-color-scheme: light)').matches ? 'light' : 'dark';
}

export function useTheme() {
  const [preference, setPreference] = useState<ThemePreference>(() => {
    const saved = localStorage.getItem(THEME_KEY);
    return saved === 'light' || saved === 'dark' ? saved : 'system';
  });
  useEffect(() => {
    const apply = () => {
      const theme = resolveTheme(preference);
      document.documentElement.dataset.theme = theme;
      document.querySelector('meta[name="theme-color"]')?.setAttribute('content', THEME_COLOR[theme]);
    };
    apply();
    if (preference === 'system') localStorage.removeItem(THEME_KEY); else localStorage.setItem(THEME_KEY, preference);
    const media = window.matchMedia?.('(prefers-color-scheme: light)');
    media?.addEventListener('change', apply);
    return () => media?.removeEventListener('change', apply);
  }, [preference]);
  return { preference, setPreference };
}

const THEME_OPTIONS: Array<{ value: ThemePreference; label: string; icon: IconName; help: string }> = [
  { value: 'system', label: 'System', icon: 'monitor', help: 'Follow this device’s light or dark setting' },
  { value: 'light', label: 'Light', icon: 'sun', help: 'Always light' },
  { value: 'dark', label: 'Dark', icon: 'moon', help: 'Always dark' },
];

/** Three-way slider: pick System, Light or Dark directly. Arrow keys move between them. */
export function ThemeSwitch({ value, onChange }: { value: ThemePreference; onChange: (value: ThemePreference) => void }) {
  const index = THEME_OPTIONS.findIndex(option => option.value === value);
  const buttons = useRef<Array<HTMLButtonElement | null>>([]);
  const move = (step: number) => {
    const next = THEME_OPTIONS[(index + step + THEME_OPTIONS.length) % THEME_OPTIONS.length];
    onChange(next.value);
    buttons.current[THEME_OPTIONS.indexOf(next)]?.focus();
  };
  return <div className="theme-switch" role="radiogroup" aria-label="Colour theme" style={{ '--thumb': index } as React.CSSProperties}
    onKeyDown={event => {
      if (event.key === 'ArrowRight' || event.key === 'ArrowDown') { event.preventDefault(); move(1); }
      if (event.key === 'ArrowLeft' || event.key === 'ArrowUp') { event.preventDefault(); move(-1); }
    }}>
    <span className="theme-thumb" aria-hidden="true" />
    {THEME_OPTIONS.map((option, i) => <button key={option.value} ref={el => { buttons.current[i] = el; }} type="button" role="radio"
      aria-checked={value === option.value} tabIndex={value === option.value ? 0 : -1} title={option.help}
      className={value === option.value ? 'on' : ''} onClick={() => onChange(option.value)}>
      <Icon name={option.icon} size={14} />{option.label}</button>)}
  </div>;
}

// --- dialogs, menus, toasts ------------------------------------------------------

export function Dialog({ title, description, onClose, busy, children }: {
  title: string; description?: ReactNode; onClose: () => void; busy?: boolean; children: ReactNode;
}) {
  useEffect(() => {
    const previous = document.activeElement as HTMLElement | null;
    const onKey = (event: KeyboardEvent) => { if (event.key === 'Escape' && !busy) onClose(); };
    document.addEventListener('keydown', onKey);
    return () => { document.removeEventListener('keydown', onKey); previous?.focus?.(); };
  }, [busy, onClose]);
  return <div className="scrim" onMouseDown={event => { if (event.target === event.currentTarget && !busy) onClose(); }}>
    <div className="modal" role="dialog" aria-modal="true" aria-labelledby="dialog-title">
      <h2 id="dialog-title">{title}</h2>
      {description && <p className="modal-description">{description}</p>}
      {children}
    </div>
  </div>;
}

export interface MenuItem { label: string; icon: IconName; onClick: () => void; disabled?: boolean; danger?: boolean; title?: string }

/** The "⋯" menu: holds header actions on phones, where there is no room for buttons. */
export function MoreMenu({ items, label = 'More actions' }: { items: MenuItem[]; label?: string }) {
  const [open, setOpen] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const close = (event: Event) => { if (!root.current?.contains(event.target as Node)) setOpen(false); };
    const onKey = (event: KeyboardEvent) => { if (event.key === 'Escape') setOpen(false); };
    document.addEventListener('pointerdown', close);
    document.addEventListener('keydown', onKey);
    return () => { document.removeEventListener('pointerdown', close); document.removeEventListener('keydown', onKey); };
  }, [open]);
  if (!items.length) return null;
  return <div className="more-menu" ref={root}>
    <button type="button" className="icon-button" aria-label={label} aria-haspopup="menu" aria-expanded={open} onClick={() => setOpen(value => !value)}>
      <Icon name="more" size={20} /></button>
    {open && <div className="menu" role="menu">
      {items.map(item => <button key={item.label} type="button" role="menuitem" className={item.danger ? 'danger' : ''}
        disabled={item.disabled} title={item.title} onClick={() => { setOpen(false); item.onClick(); }}>
        <Icon name={item.icon} />{item.label}</button>)}
    </div>}
  </div>;
}

export interface Toast { tone: 'ok' | 'err' | 'info'; title: string; body?: string }

export function ToastView({ toast, onClose }: { toast: Toast | null; onClose: () => void }) {
  useEffect(() => {
    if (!toast || toast.tone === 'err') return;
    const timer = setTimeout(onClose, 6000);
    return () => clearTimeout(timer);
  }, [toast, onClose]);
  if (!toast) return null;
  return <div className={`toast ${toast.tone}`} role={toast.tone === 'err' ? 'alert' : 'status'}>
    <Icon name={toast.tone === 'err' ? 'x' : toast.tone === 'ok' ? 'check' : 'info'} />
    <div><strong>{toast.title}</strong>{toast.body && <small>{toast.body}</small>}</div>
    <button type="button" className="icon-button" aria-label="Dismiss" onClick={onClose}><Icon name="x" size={14} /></button>
  </div>;
}
