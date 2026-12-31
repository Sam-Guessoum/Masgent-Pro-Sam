import React, { createContext, useCallback, useContext, useEffect, useRef, useState } from 'react';
import { MAX_UPLOAD } from './api.js';

/* ------------------------------------------------------------------ icons */
const paths = {
  home: 'M3 10.5 12 3l9 7.5V20a1 1 0 0 1-1 1h-5v-6H9v6H4a1 1 0 0 1-1-1z',
  atom: 'M12 12m-1.6 0a1.6 1.6 0 1 0 3.2 0a1.6 1.6 0 1 0-3.2 0 M12 3c4.5 0 6 4 6 9s-1.5 9-6 9-6-4-6-9 1.5-9 6-9z M3.6 7.5c2.2-3.9 6.5-3.3 10.8-.8s7 6 4.8 9.8-6.5 3.3-10.8.8-7-6-4.8-9.8z',
  cube: 'M12 2.8 20.5 7.5v9L12 21.2 3.5 16.5v-9z M3.5 7.5 12 12.2l8.5-4.7 M12 12.2v9',
  grain: 'M6 6h.01M12 6h.01M18 6h.01M6 12h.01M18 12h.01M6 18h.01M12 18h.01M18 18h.01 M12 12m-2.5 0a2.5 2.5 0 1 0 5 0a2.5 2.5 0 1 0-5 0',
  layers: 'm12 3 9 5-9 5-9-5z m-9 9 9 5 9-5 M3 16l9 5 9-5',
  file: 'M14 3H6a1 1 0 0 0-1 1v16a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1V8z M14 3v5h5 M9 13h6 M9 17h4',
  flow: 'M5 3h4v4H5z M15 10h4v4h-4z M5 17h4v4H5z M7 7v10 M9 5h4a2 2 0 0 1 2 2v3 M9 19h4a2 2 0 0 0 2-2v-3',
  bolt: 'M13 2 4 14h7l-1 8 9-12h-7z',
  brain: 'M9 4a3 3 0 0 0-3 3 3 3 0 0 0-2 5 3 3 0 0 0 2 5 3 3 0 0 0 6 1V5a3 3 0 0 0-3-1z M15 4a3 3 0 0 1 3 3 3 3 0 0 1 2 5 3 3 0 0 1-2 5 3 3 0 0 1-6 1',
  folder: 'M3 6a1 1 0 0 1 1-1h5l2 2h9a1 1 0 0 1 1 1v10a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1z',
  chat: 'M4 5h16v11H9l-5 4z M8 9.5h8 M8 12.5h5',
  gauge: 'M12 14m-1.5 0a1.5 1.5 0 1 0 3 0a1.5 1.5 0 1 0-3 0 M13 13l4-4 M4 18a9 9 0 1 1 16 0',
  help: 'M12 12m-9 0a9 9 0 1 0 18 0a9 9 0 1 0-18 0 M9.5 9.2a2.6 2.6 0 0 1 5 1c0 1.8-2.5 2.2-2.5 3.8 M12 17.5h.01',
  search: 'M11 11m-7 0a7 7 0 1 0 14 0a7 7 0 1 0-14 0 M16.2 16.2 21 21',
  sun: 'M12 12m-4 0a4 4 0 1 0 8 0a4 4 0 1 0-8 0 M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4',
  moon: 'M20 14.5A8 8 0 0 1 9.5 4 8 8 0 1 0 20 14.5z',
  logout: 'M15 4h4a1 1 0 0 1 1 1v14a1 1 0 0 1-1 1h-4 M10 17l5-5-5-5 M15 12H3',
  menu: 'M4 6h16M4 12h16M4 18h16',
  close: 'M6 6l12 12M18 6 6 18',
  play: 'M7 4.5v15l12-7.5z',
  star: 'm12 3 2.8 5.7 6.2.9-4.5 4.4 1 6.2L12 17.3l-5.5 2.9 1-6.2L3 9.6l6.2-.9z',
  trash: 'M4 7h16 M10 11v6M14 11v6 M6 7l1 13h10l1-13 M9 7V4h6v3',
  download: 'M12 4v11 M7 10l5 5 5-5 M5 20h14',
  refresh: 'M20 11a8 8 0 0 0-14.6-4.5L4 8 M4 4v4h4 M4 13a8 8 0 0 0 14.6 4.5L20 16 M20 20v-4h-4',
  stop: 'M6 6h12v12H6z',
  check: 'M5 12.5 10 17 19 7',
  alert: 'M12 3 2 20h20z M12 10v4 M12 17h.01',
  info: 'M12 12m-9 0a9 9 0 1 0 18 0a9 9 0 1 0-18 0 M12 11v5 M12 8h.01',
  clock: 'M12 12m-9 0a9 9 0 1 0 18 0a9 9 0 1 0-18 0 M12 7v5l3 2',
  upload: 'M12 16V5 M7 9l5-5 5 5 M5 20h14',
  arrowRight: 'M5 12h14 M13 6l6 6-6 6',
  chevron: 'm9 6 6 6-6 6',
  sparkle: 'M12 3l1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8z M19 16l.8 2.2L22 19l-2.2.8L19 22l-.8-2.2L16 19l2.2-.8z',
  restore: 'M4 12a8 8 0 1 0 2.3-5.6L4 8.5 M4 4v4.5h4.5',
  copy: 'M9 9h11v11H9z M5 15H4V4h11v1',
  send: 'M4 12 20 4l-6 16-3-7z M11 13l9-9',
  camera: 'M4 8h3l2-3h6l2 3h3v11H4z M12 13m-3.5 0a3.5 3.5 0 1 0 7 0a3.5 3.5 0 1 0-7 0',
  rotate: 'M21 12a9 9 0 1 1-3-6.7L21 8 M21 3v5h-5',
};

export function Icon({ name, size = 18, className = '' }) {
  return <svg className={'icon ' + className} width={size} height={size} viewBox="0 0 24 24" fill="none"
    stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    <path d={paths[name] || paths.info} pathLength="1" />
  </svg>;
}

export const groupIcons = {
  build: 'cube', defects: 'grain', surfaces: 'layers', vasp: 'file', workflows: 'flow',
  mlp: 'bolt', mltoolkit: 'brain', more: 'sparkle',
};

/* ----------------------------------------------------------------- toasts */
const ToastContext = createContext(() => {});
export const useToast = () => useContext(ToastContext);

export function ToastProvider({ children }) {
  const [toasts, setToasts] = useState([]);
  const dismiss = useCallback(id => setToasts(list => list.map(t => t.id === id ? { ...t, leaving: true } : t)), []);
  const push = useCallback((message, { tone = 'info', action, duration = 4500 } = {}) => {
    const id = Math.random().toString(36).slice(2);
    setToasts(list => [...list.slice(-3), { id, message, tone, action }]);
    if (duration) setTimeout(() => dismiss(id), duration);
  }, [dismiss]);
  return <ToastContext.Provider value={push}>
    {children}
    <div className="toasts" role="status" aria-live="polite">
      {toasts.map(t => <div key={t.id} className={`toast toast-${t.tone}${t.leaving ? ' leaving' : ''}`}
        onAnimationEnd={() => t.leaving && setToasts(list => list.filter(x => x.id !== t.id))}>
        <Icon name={{ success: 'check', error: 'alert', warning: 'alert', info: 'info' }[t.tone] || 'info'} />
        <span>{t.message}</span>
        {t.action && <button type="button" className="toast-action" onClick={() => { t.action.run(); dismiss(t.id); }}>{t.action.label}</button>}
        <button type="button" className="icon-button" aria-label="Dismiss" onClick={() => dismiss(t.id)}><Icon name="close" size={14} /></button>
      </div>)}
    </div>
  </ToastContext.Provider>;
}

/* ---------------------------------------------------------------- routing */
export function useHashRoute() {
  const read = () => (window.location.hash.replace(/^#\/?/, '') || '').split('/').map(decodeURIComponent);
  const [route, setRoute] = useState(read);
  useEffect(() => {
    const onChange = () => { setRoute(read()); window.scrollTo({ top: 0 }); };
    window.addEventListener('hashchange', onChange);
    return () => window.removeEventListener('hashchange', onChange);
  }, []);
  return route;
}

export const navigate = (...parts) => {
  window.location.hash = '#/' + parts.filter(part => part !== undefined && part !== '').map(encodeURIComponent).join('/');
};

/* ------------------------------------------------------------------ theme */
export function useTheme() {
  const [theme, setTheme] = useState(() => {
    const saved = localStorage.getItem('masgent-theme');
    if (saved === 'light' || saved === 'dark') return saved;
    return window.matchMedia?.('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
  });
  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    localStorage.setItem('masgent-theme', theme);
  }, [theme]);
  return [theme, () => setTheme(current => current === 'dark' ? 'light' : 'dark')];
}

/* --------------------------------------------------------------- markdown */
/** Tiny renderer for the catalog's help text: paragraphs, **bold**, *italic*, `code`. No raw HTML. */
export function Markdown({ text }) {
  if (!text) return null;
  return text.split(/\n{2,}/).map((block, i) => <p key={i}>{inline(block)}</p>);
}

function inline(text) {
  const parts = [];
  const pattern = /(\*\*[^*]+\*\*|`[^`]+`|\*[^*]+\*)/g;
  let last = 0, match, key = 0;
  while ((match = pattern.exec(text))) {
    if (match.index > last) parts.push(text.slice(last, match.index));
    const token = match[0];
    if (token.startsWith('**')) parts.push(<strong key={key++}>{token.slice(2, -2)}</strong>);
    else if (token.startsWith('`')) parts.push(<code key={key++}>{token.slice(1, -1)}</code>);
    else parts.push(<em key={key++}>{token.slice(1, -1)}</em>);
    last = match.index + token.length;
  }
  if (last < text.length) parts.push(text.slice(last));
  return parts;
}

/* -------------------------------------------------------------- small bits */
const statusTone = { succeeded: 'success', failed: 'danger', cancelled: 'muted', running: 'info', queued: 'warning' };
export function StatusBadge({ status }) {
  return <span className={'badge badge-' + (statusTone[status] || 'muted')}>
    {['running', 'queued'].includes(status) && <span className="pulse-dot" aria-hidden="true" />}
    {status}
  </span>;
}

/** Expected finish of a run on this server, from how long earlier runs of the same tool took. */
export function runEstimate(run, runs) {
  const times = runs.filter(item => item.tool === run.tool && item.status === 'succeeded' && item.duration_s != null)
    .map(item => item.duration_s).sort((a, b) => a - b);
  if (!times.length) return 'No completion estimate yet: this tool has not finished a run here before.';
  const usual = times[Math.floor(times.length / 2)];
  const basis = `${times.length} earlier ${times.length === 1 ? 'run' : 'runs'} of this tool`;
  if (run.status === 'queued' || !run.started) return `Should take about ${formatDuration(usual)} once it starts, going by ${basis}.`;
  const left = usual - (Date.now() - new Date(run.started)) / 1000;
  if (left <= 0) return `Taking longer than usual (about ${formatDuration(usual)}, going by ${basis}).`;
  const finish = new Date(Date.now() + left * 1000).toLocaleTimeString(undefined, { timeStyle: 'short' });
  return `Expected to finish around ${finish} (${formatDuration(left)} left), going by ${basis}.`;
}

export const runtimeLabels = { instant: 'Instant', seconds: 'Seconds', minutes: 'Minutes', long: 'Hours' };

export function Skeleton({ lines = 3 }) {
  return <div className="skeleton-group" aria-hidden="true">
    {Array.from({ length: lines }, (_, i) => <div key={i} className="skeleton" style={{ width: `${92 - i * 14}%` }} />)}
  </div>;
}

export function Spinner({ label }) {
  return <span className="spinner-wrap" role="status"><span className="spinner" aria-hidden="true" />{label && <span>{label}</span>}</span>;
}

export function EmptyState({ icon = 'info', title, children }) {
  return <div className="empty-state">
    <div className="empty-icon"><Icon name={icon} size={26} /></div>
    <h3>{title}</h3>
    {children}
  </div>;
}

export function formatDate(value) {
  if (!value) return '—';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  const diff = (Date.now() - date.getTime()) / 1000;
  if (diff < 60) return 'just now';
  if (diff < 3600) return `${Math.floor(diff / 60)} min ago`;
  if (diff < 86400) return `${Math.floor(diff / 3600)} h ago`;
  return date.toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' });
}

export function formatDuration(seconds) {
  if (seconds == null || !Number.isFinite(seconds)) return '—';
  if (seconds < 1) return '< 1 s';
  if (seconds < 60) return `${Math.round(seconds)} s`;
  if (seconds < 3600) return `${Math.floor(seconds / 60)} min ${Math.round(seconds % 60)} s`;
  return `${Math.floor(seconds / 3600)} h ${Math.round((seconds % 3600) / 60)} min`;
}

export function formatBytes(bytes) {
  if (bytes == null) return '—';
  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  let value = bytes, unit = 0;
  while (value >= 1024 && unit < units.length - 1) { value /= 1024; unit++; }
  return `${value.toFixed(value < 10 && unit ? 1 : 0)} ${units[unit]}`;
}

export function Modal({ title, onClose, children, wide }) {
  const ref = useRef(null);
  useEffect(() => {
    const previous = document.activeElement;
    ref.current?.focus();
    const onKey = event => { if (event.key === 'Escape') onClose(); };
    window.addEventListener('keydown', onKey);
    return () => { window.removeEventListener('keydown', onKey); previous?.focus?.(); };
  }, [onClose]);
  return <div className="modal-backdrop" onMouseDown={event => { if (event.target === event.currentTarget) onClose(); }}>
    <div className={'modal' + (wide ? ' modal-wide' : '')} role="dialog" aria-modal="true" aria-label={title} tabIndex={-1} ref={ref}>
      <div className="modal-head"><h2>{title}</h2>
        <button type="button" className="icon-button" aria-label="Close" onClick={onClose}><Icon name="close" /></button></div>
      {children}
    </div>
  </div>;
}

export function useInterval(callback, delay) {
  const saved = useRef(callback);
  useEffect(() => { saved.current = callback; }, [callback]);
  useEffect(() => {
    if (delay == null) return undefined;
    const id = setInterval(() => saved.current(), delay);
    return () => clearInterval(id);
  }, [delay]);
}

export function DropZone({ accept, file, onFile, label, required }) {
  const input = useRef(null);
  const [drag, setDrag] = useState(false);
  const [error, setError] = useState('');
  const take = files => {
    const chosen = files?.[0];
    if (!chosen) return;
    if (chosen.size > MAX_UPLOAD) { setError('Files must be 10 MB or smaller.'); return; }
    setError('');
    onFile(chosen);
  };
  if (file) return <div className="file-chip"><Icon name="file" size={16} /><span>{file.name}</span>
    <small>{(file.size / 1024).toFixed(1)} KB</small>
    <button type="button" className="icon-button" aria-label={'Remove ' + file.name}
      onClick={() => { onFile(null); if (input.current) input.current.value = ''; }}><Icon name="close" size={14} /></button></div>;
  return <>
    <div className={'dropzone' + (drag ? ' dragging' : '')} role="button" tabIndex={0}
      onClick={() => input.current?.click()} onKeyDown={event => { if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); input.current?.click(); } }}
      onDragOver={event => { event.preventDefault(); setDrag(true); }} onDragLeave={() => setDrag(false)}
      onDrop={event => { event.preventDefault(); setDrag(false); take(event.dataTransfer.files); }}>
      <Icon name="upload" size={18} /><span><strong>{label}</strong> — drop here or click to browse</span>
      <input ref={input} type="file" accept={accept} hidden required={required} onChange={event => take(event.target.files)} />
    </div>
    {error && <small className="field-error">{error}</small>}
  </>;
}
/** Summary tile used on the dashboard and the system page: icon, label, value and a short hint. */
export function Stat({ icon, label, value, hint, onClick, live }) {
  const Tag = onClick ? 'button' : 'div';
  return <Tag className={'stat card' + (onClick ? ' interactive' : '')} onClick={onClick} type={onClick ? 'button' : undefined}>
    {icon && <span className="stat-icon"><Icon name={icon} /></span>}
    <span className="stat-label">{label}{live && <span className="pulse-dot" />}</span>
    <strong className="stat-value">{value}</strong>
    {hint && <span className="stat-hint">{hint}</span>}
  </Tag>;
}
