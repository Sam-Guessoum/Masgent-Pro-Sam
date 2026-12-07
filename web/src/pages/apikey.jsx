import React, { useEffect, useState } from 'react';
import { api } from '../api.js';
import { useWorkspace } from '../context.js';
import { Icon, useToast } from '../ui.jsx';

/** Keys for the AI assistant's model providers: paste, verify with the provider, store on the server. */
export function AiKeysPanel({ onChange }) {
  const { reportError } = useWorkspace();
  const toast = useToast();
  const [keys, setKeys] = useState(null);
  const [editing, setEditing] = useState('');
  const [value, setValue] = useState('');
  const [show, setShow] = useState(false);
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');

  useEffect(() => { api('/assistant/keys').then(data => setKeys(data.keys)).catch(reportError); }, [reportError]);

  async function apply(path, body, entry) {
    setBusy(entry.key); setError('');
    try {
      const next = await api('/assistant/keys' + path, body);
      setKeys(next.keys); setEditing(''); setValue(''); setShow(false);
      if (path) toast(`${entry.provider} key removed.`, { tone: 'success' });
      else toast(next.verified ? `${entry.provider} key verified and saved.`
        : `${entry.provider} key saved. The provider did not confirm it right now (it may be rate-limited or out of credit).`,
        { tone: next.verified ? 'success' : 'warning' });
      onChange?.();
    } catch (err) {
      if (err.status === 401) reportError(err); else setError(err.message);
    } finally { setBusy(''); }
  }
  const open = name => { setEditing(editing === name ? '' : name); setValue(''); setError(''); setShow(false); };

  if (!keys) return <div className="skeleton-group"><div className="skeleton" /><div className="skeleton" /></div>;
  return <div className="ai-keys">
    <ul className="ai-key-list">{keys.map(entry => <li key={entry.key} className={editing === entry.key ? 'open' : ''}>
      <div className="ai-key-row">
        <span className={'cap-dot apikey-dot ' + (entry.configured ? 'ok' : 'off')}><Icon name={entry.configured ? 'check' : 'close'} size={12} /></span>
        <div className="ai-key-name">
          <strong>{entry.provider}</strong>
          <small>{entry.configured ? `${entry.masked} · ${entry.source === 'saved' ? 'saved in this workspace' : 'set by the server environment'}`
            : entry.models.join(', ')}</small>
        </div>
        <div className="ai-key-actions">
          {entry.configured && entry.source === 'saved' && <button type="button" className="btn btn-ghost btn-sm danger-text" disabled={busy === entry.key}
            onClick={() => apply('/remove', { key_name: entry.key }, entry)} aria-label={`Remove ${entry.provider} key`}><Icon name="trash" size={14} /></button>}
          <button type="button" className="btn btn-ghost btn-sm" onClick={() => open(entry.key)} aria-expanded={editing === entry.key}>
            {editing === entry.key ? 'Cancel' : entry.configured ? 'Replace' : 'Add key'}</button>
        </div>
      </div>
      {editing === entry.key && <form className="apikey-form" onSubmit={event => { event.preventDefault(); apply('', { key_name: entry.key, value }, entry); }}>
        <div className="input-affix">
          <input autoFocus type={show ? 'text' : 'password'} value={value} onChange={event => setValue(event.target.value)} required minLength={16} maxLength={256}
            placeholder={`Paste your ${entry.provider} API key`} autoComplete="off" spellCheck={false} aria-label={`${entry.provider} API key`} />
          <button type="button" className="affix-button" onClick={() => setShow(!show)}>{show ? 'Hide' : 'Show'}</button>
        </div>
        <button className="btn btn-primary" disabled={busy === entry.key || value.trim().length < 16}>
          {busy === entry.key ? <><span className="spinner spinner-light" /> Verifying…</> : <>Verify &amp; save</>}
        </button>
        <small className="apikey-note ai-key-help">No key yet? <a href={entry.url} target="_blank" rel="noreferrer">Create one with {entry.provider} ↗</a></small>
      </form>}
    </li>)}</ul>
    {error && <p className="alert alert-error shake" role="alert"><Icon name="alert" size={16} /> {error}</p>}
    <small className="apikey-note">Each key is checked with its provider, stored only on this server, and never sent back to your browser.
      Anyone with the workspace password can use the saved keys.</small>
  </div>;
}

/** Paste-and-verify form for the Materials Project API key. The key is never shown again after saving. */
export function ApiKeyForm({ onChange, compact }) {
  const { reloadCatalog, reportError } = useWorkspace();
  const toast = useToast();
  const [state, setState] = useState(null);
  const [value, setValue] = useState('');
  const [show, setShow] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [replacing, setReplacing] = useState(false);

  useEffect(() => { api('/materials-project/status').then(setState).catch(reportError); }, [reportError]);

  async function apply(path, body, message) {
    setBusy(true); setError('');
    try {
      const next = await api('/materials-project/' + path, body);
      setState(next); setValue(''); setReplacing(false); setShow(false);
      toast(message(next), { tone: 'success' });
      reloadCatalog?.();
      onChange?.(next);
    } catch (err) {
      if (err.status === 401) reportError(err); else setError(err.message);
    } finally { setBusy(false); }
  }

  if (!state) return <div className="skeleton-group"><div className="skeleton" /><div className="skeleton" /></div>;
  const editing = !state.configured || replacing;

  return <div className={'apikey' + (compact ? ' compact' : '')}>
    <div className="apikey-head">
      <span className={'cap-dot apikey-dot ' + (state.configured ? 'ok' : 'off')}><Icon name={state.configured ? 'check' : 'close'} size={12} /></span>
      <div>
        <strong>Materials Project API key</strong>
        <small>{state.configured
          ? `Connected · ${state.masked} · ${state.source === 'saved' ? 'saved in this workspace' : 'set by the server environment'}`
          : 'Not connected. Paste your key to search the catalog and fetch structures by formula.'}</small>
      </div>
    </div>
    {editing ? <form className="apikey-form" onSubmit={event => { event.preventDefault(); apply('key', { key: value }, next => `Connected to Materials Project (${next.masked}).`); }}>
      <div className="input-affix">
        <input type={show ? 'text' : 'password'} value={value} onChange={event => setValue(event.target.value)} required minLength={16} maxLength={64}
          placeholder="Paste your API key" autoComplete="off" spellCheck={false} aria-label="Materials Project API key" />
        <button type="button" className="affix-button" onClick={() => setShow(!show)}>{show ? 'Hide' : 'Show'}</button>
      </div>
      <button className="btn btn-primary" disabled={busy || value.trim().length < 16}>
        {busy ? <><span className="spinner spinner-light" /> Verifying…</> : <>Verify &amp; save</>}
      </button>
      {replacing && <button type="button" className="btn btn-ghost" onClick={() => { setReplacing(false); setValue(''); setError(''); }}>Cancel</button>}
    </form> : <div className="apikey-actions">
      <button className="btn btn-ghost btn-sm" onClick={() => setReplacing(true)}><Icon name="refresh" size={14} /> Replace key</button>
      {state.source === 'saved' && <button className="btn btn-ghost btn-sm danger-text" disabled={busy}
        onClick={() => apply('key/remove', {}, () => 'Saved key removed.')}><Icon name="trash" size={14} /> Remove saved key</button>}
    </div>}
    {error && <p className="alert alert-error shake" role="alert"><Icon name="alert" size={16} /> {error}</p>}
    <small className="apikey-note">Get a free key at <a href="https://next-gen.materialsproject.org/api" target="_blank" rel="noreferrer">materialsproject.org/api</a>.
      The key is checked with Materials Project, stored only on this server, and never sent back to your browser.</small>
  </div>;
}
