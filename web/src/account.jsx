import React, { useEffect, useState } from 'react';
import { api } from './api.js';
import { useWorkspace } from './context.js';
import { Icon, navigate } from './ui.jsx';

const NAME_KEY = 'masgent-display-name';
const initials = name => name.trim().split(/\s+/).slice(0, 2).map(part => part[0]?.toUpperCase() || '').join('') || 'M';
const clock = seconds => new Date(seconds * 1000).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' });
function remaining(expires) {
  const left = Math.max(0, expires - Date.now() / 1000);
  const h = Math.floor(left / 3600), m = Math.floor(left % 3600 / 60);
  return left <= 0 ? 'expired' : h ? `${h} h ${m} min` : `${m} min`;
}

/**
 * Sidebar account card. The workspace uses one shared password, so there is no per-user profile on the
 * server: the display name only labels this browser, and the rest is real session and workspace state.
 */
export function AccountCard({ theme, toggleTheme }) {
  const { runs } = useWorkspace();
  const [open, setOpen] = useState(false);
  const [info, setInfo] = useState(null);
  const [keys, setKeys] = useState(null);
  const [name, setName] = useState(() => localStorage.getItem(NAME_KEY) || '');
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState('');
  const [, tick] = useState(0);

  useEffect(() => { api('/session').then(setInfo).catch(() => {}); }, []);
  useEffect(() => { const id = setInterval(() => tick(n => n + 1), 30000); return () => clearInterval(id); }, []);
  useEffect(() => {
    if (!open || keys) return;
    Promise.all([api('/materials-project/status').catch(() => null), api('/assistant/keys').catch(() => null)]).then(([mp, ai]) =>
      setKeys({ mp: Boolean(mp?.configured), ai: (ai?.keys || []).filter(key => key.configured).map(key => key.provider) }));
  }, [open, keys]);

  const label = name || 'Workspace member';
  const saveName = event => {
    event.preventDefault();
    const value = draft.trim().slice(0, 40);
    setName(value);
    if (value) localStorage.setItem(NAME_KEY, value); else localStorage.removeItem(NAME_KEY);
    setEditing(false);
  };
  const done = runs.filter(run => run.status === 'succeeded').length;
  const active = runs.filter(run => ['queued', 'running'].includes(run.status)).length;
  const go = (...route) => { setOpen(false); navigate(...route); };

  return <div className={'account' + (open ? ' open' : '')}>
    {open && <div className="account-panel" id="account-panel">
      {editing ? <form className="account-name-form" onSubmit={saveName}>
        <input autoFocus value={draft} maxLength={40} placeholder="Your name" aria-label="Display name" onChange={event => setDraft(event.target.value)}
          onKeyDown={event => { if (event.key === 'Escape') setEditing(false); }} />
        <button className="account-mini" aria-label="Save name"><Icon name="check" size={14} /></button>
      </form> : <button type="button" className="account-rename" onClick={() => { setDraft(name); setEditing(true); }}>
        <Icon name="file" size={13} /> {name ? 'Change display name' : 'Set a display name'}</button>}
      <p className="account-hint">Shown only in this browser. {info?.upstream_auth ? 'This workspace is private to your institution account.' : 'Everyone with the password shares one workspace.'}</p>

      <dl className="account-facts">
        <div><dt>Access</dt><dd>{info?.access || 'Shared password'}</dd></div>
        <div><dt>Signed in</dt><dd>{info?.signed_in_at ? clock(info.signed_in_at) : '—'}</dd></div>
        <div><dt>Session ends</dt><dd>{info?.expires_at ? `in ${remaining(info.expires_at)}` : '—'}</dd></div>
        {info?.cluster_name && <div><dt>Compute</dt><dd>{info.cluster_name}</dd></div>}
        <div><dt>Workspace</dt><dd>{info?.workspace || '—'} · {location.host}</dd></div>
        <div><dt>Runs</dt><dd>{runs.length} total · {done} completed{active ? ` · ${active} active` : ''}</dd></div>
        <div><dt>Materials Project</dt><dd>{keys ? (keys.mp ? 'Connected' : 'Not connected') : '…'}</dd></div>
        <div><dt>AI models</dt><dd>{keys ? (keys.ai.length ? keys.ai.join(', ') : 'Hosted model only') : '…'}</dd></div>
        <div><dt>Version</dt><dd>Masgent {info?.version || '—'}</dd></div>
      </dl>

      <div className="account-links">
        <button type="button" onClick={() => go('system')}><Icon name="gauge" size={14} /> Keys &amp; system</button>
        <button type="button" onClick={() => go('results')}><Icon name="folder" size={14} /> My runs</button>
        <button type="button" onClick={toggleTheme}><Icon name={theme === 'dark' ? 'sun' : 'moon'} size={14} /> {theme === 'dark' ? 'Light' : 'Dark'} theme</button>
        <button type="button" onClick={() => go('help')}><Icon name="help" size={14} /> Help</button>
      </div>
    </div>}
    <button type="button" className="account-card" onClick={() => setOpen(!open)} aria-expanded={open} aria-controls="account-panel">
      <span className="account-avatar">{initials(label)}<i className="account-online" /></span>
      <span className="account-text"><b>{label}</b>
        <small>{info?.expires_at ? `Session ends in ${remaining(info.expires_at)}` : 'Signed in'}</small></span>
      <Icon name="chevron" size={14} className="account-chevron" />
    </button>
  </div>;
}
