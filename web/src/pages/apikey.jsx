import React, { useEffect, useState } from 'react';
import { api } from '../api.js';
import { useWorkspace } from '../context.js';
import { Icon, useToast } from '../ui.jsx';

/** Keys for the AI assistant: paste any key (its provider is detected), add any OpenAI-compatible service, or use a row. */
export function AiKeysPanel({ onChange }) {
  const { reportError } = useWorkspace();
  const toast = useToast();
  const [keys, setKeys] = useState(null);
  const [custom, setCustom] = useState([]);
  const [editing, setEditing] = useState('');
  const [value, setValue] = useState('');
  const [show, setShow] = useState(false);
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  const [anyKey, setAnyKey] = useState('');
  const [anyShow, setAnyShow] = useState(false);
  const [customOpen, setCustomOpen] = useState(false);
  const [customSeed, setCustomSeed] = useState('');

  const take = data => { setKeys(data.keys); setCustom(data.custom || []); };
  useEffect(() => { api('/assistant/keys').then(take).catch(reportError); }, [reportError]);

  const fail = err => { if (err.status === 401) reportError(err); else setError(err.message); };
  const savedToast = saved => toast(saved.verified ? `${saved.provider === UNNAMED ? 'API key activated' : `${saved.provider} key verified and saved`}.`
    : `${saved.provider} key saved. The provider did not confirm it right now (it may be rate-limited or out of credit).`,
    { tone: saved.verified ? 'success' : 'warning' });

  async function apply(path, body, entry) {
    setBusy(entry.key); setError('');
    try {
      const next = await api('/assistant/keys' + path, body);
      take(next); setEditing(''); setValue(''); setShow(false);
      if (path) toast(`${entry.provider} key removed.`, { tone: 'success' });
      else savedToast({ provider: entry.provider, verified: next.verified });
      onChange?.();
    } catch (err) { fail(err); } finally { setBusy(''); }
  }

  async function detect(event) {
    event.preventDefault();
    setBusy('auto'); setError('');
    try {
      const next = await api('/assistant/keys/auto', { value: anyKey });
      take(next); setAnyKey(''); setAnyShow(false);
      savedToast(next.saved);
      onChange?.();
    } catch (err) {
      if (err.status === 422) { setCustomSeed(anyKey); setCustomOpen(true); setAnyKey(''); setError(''); toast('Key not recognised. Add the provider’s address to check it.', { tone: 'info' }); }
      else fail(err);
    } finally { setBusy(''); }
  }

  async function customCall(path, body) {
    setBusy(body.id || path); setError('');
    try { const next = await api('/assistant/custom' + path, body); take(next); onChange?.(); return next; }
    catch (err) { fail(err); return null; } finally { setBusy(''); }
  }

  const open = name => { setEditing(editing === name ? '' : name); setValue(''); setError(''); setShow(false); };

  if (!keys) return <div className="skeleton-group"><div className="skeleton" /><div className="skeleton" /></div>;
  return <div className="ai-keys">
    <form className="any-key" onSubmit={detect}>
      <div className="any-key-head"><span className="any-key-icon"><Icon name="sparkle" size={16} /></span>
        <div><strong>Paste any API key</strong><small>The provider is recognised from the key, and the key is checked with that provider before it is saved.</small></div></div>
      <div className="any-key-row">
        <div className="input-affix">
          <input type={anyShow ? 'text' : 'password'} value={anyKey} onChange={event => setAnyKey(event.target.value)} minLength={16} maxLength={256}
            placeholder="Paste an API key from any AI provider" autoComplete="off" spellCheck={false} aria-label="Any AI provider API key" />
          <button type="button" className="affix-button" onClick={() => setAnyShow(!anyShow)}>{anyShow ? 'Hide' : 'Show'}</button>
        </div>
        <button className="btn btn-primary" disabled={busy === 'auto' || anyKey.trim().length < 16}>
          {busy === 'auto' ? <><span className="spinner spinner-light" /> Checking…</> : <>Detect &amp; activate</>}</button>
      </div>
    </form>

    {custom.length > 0 && <ul className="ai-key-list custom-list">{custom.map(entry => <CustomRow key={entry.id} entry={entry} busy={busy === entry.id}
      onModel={model => customCall('/model', { id: entry.id, model }).then(next => next && toast('Model updated.', { tone: 'success' }))}
      onRemove={() => customCall('/remove', { id: entry.id }).then(next => next && toast(`${entry.named ? entry.name : 'API key'} removed.`, { tone: 'success' }))} />)}</ul>}

    <details className="custom-provider" open={customOpen} onToggle={event => setCustomOpen(event.currentTarget.open)}>
      <summary><Icon name="bolt" size={14} /> Add another provider by its address <span className="muted">(any OpenAI-compatible API, or a local model)</span></summary>
      {customOpen && <CustomForm seed={customSeed} busy={busy === '' ? false : busy === 'form'}
        onSaved={next => { setCustomSeed(''); setCustomOpen(false); savedToast(next.saved); }}
        onError={setError} call={async (path, body) => {
          setBusy('form'); setError('');
          try { const next = await api('/assistant/custom' + path, body); if (next.keys) { take(next); onChange?.(); } return next; }
          catch (err) { fail(err); return null; } finally { setBusy(''); }
        }} />}
    </details>

    <p className="ai-key-section">Or add a key for one of these providers</p>
    <ul className="ai-key-list">{keys.map(entry => <li key={entry.key} className={editing === entry.key ? 'open' : ''}>
      <div className="ai-key-row">
        <span className={'cap-dot apikey-dot ' + (entry.configured ? 'ok' : 'off')}><Icon name={entry.configured ? 'check' : 'close'} size={12} /></span>
        <div className="ai-key-name">
          <strong>{entry.provider}</strong>
          <small>{entry.configured ? `${entry.masked} · ${entry.source === 'saved' ? 'saved in this workspace' : 'set by the server environment'}`
            : 'No key added'}</small>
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
      Anyone with the workspace password can use the saved keys. The model must support tool calling for the assistant to run Masgent tools.</small>
  </div>;
}

const UNNAMED = 'API key activated';

function CustomRow({ entry, busy, onModel, onRemove }) {
  const [models, setModels] = useState(null);
  const [changing, setChanging] = useState(false);
  const [model, setModel] = useState(entry.model);
  useEffect(() => setModel(entry.model), [entry.model]);
  const startChange = () => {
    setChanging(true);
    if (!models) api(`/assistant/custom/${encodeURIComponent(entry.id)}/models`).then(data => setModels(data.models)).catch(() => setModels([]));
  };
  return <li className={changing ? 'open' : ''}>
    <div className="ai-key-row">
      <span className="cap-dot apikey-dot ok"><Icon name="check" size={12} /></span>
      <div className="ai-key-name">
        <strong>{entry.named ? entry.name : UNNAMED}</strong>
        <small>{entry.host}{entry.masked ? ` · ${entry.masked}` : entry.local ? ' · on this computer' : ''}</small>
      </div>
      <div className="ai-key-actions">
        <button type="button" className="btn btn-ghost btn-sm danger-text" disabled={busy} onClick={onRemove}
          aria-label={`Remove ${entry.named ? entry.name : 'this'} key`}><Icon name="trash" size={14} /></button>
        <button type="button" className="btn btn-ghost btn-sm" onClick={() => changing ? setChanging(false) : startChange()} aria-expanded={changing}>
          {changing ? 'Close' : 'Model'}</button>
      </div>
    </div>
    {changing && <form className="apikey-form" onSubmit={event => { event.preventDefault(); onModel(model); setChanging(false); }}>
      <ModelPicker models={models} value={model} onChange={setModel} />
      <button className="btn btn-primary" disabled={busy || !model.trim() || model === entry.model}>Use this model</button>
    </form>}
  </li>;
}

function ModelPicker({ models, value, onChange }) {
  if (models === null) return <div className="model-picker"><span className="spinner" /> Loading models…</div>;
  if (!models.length) return <input className="model-picker" value={value} onChange={event => onChange(event.target.value)} required
    placeholder="Model name from the provider's documentation" aria-label="Model" spellCheck={false} />;
  return <select className="model-picker" value={models.includes(value) ? value : ''} onChange={event => onChange(event.target.value)} aria-label="Model">
    {!models.includes(value) && <option value="" disabled>Choose a model</option>}
    {models.map(id => <option key={id} value={id}>{id}</option>)}
  </select>;
}

function CustomForm({ seed, busy, call, onSaved }) {
  const [form, setForm] = useState({ base_url: '', value: seed || '', name: '', model: '' });
  const [models, setModels] = useState(undefined);  // undefined: not checked yet
  const [note, setNote] = useState('');
  const set = (key, val) => { setForm(prev => ({ ...prev, [key]: val })); if (key === 'base_url' || key === 'value') setModels(undefined); };
  const local = /^http:\/\/(localhost|127\.0\.0\.1)(:|\/|$)/i.test(form.base_url.trim());

  async function check() {
    const next = await call('/check', { base_url: form.base_url, value: form.value });
    if (!next) return;
    setModels(next.models); setNote(next.note || '');
    setForm(prev => ({ ...prev, model: next.model || (next.models.includes(prev.model) ? prev.model : '') }));
  }
  async function save(event) {
    event.preventDefault();
    if (models === undefined) return check();
    const next = await call('', form);
    if (next?.saved) onSaved(next);
  }
  return <form className="custom-form" onSubmit={save}>
    <label className="field">API address
      <input value={form.base_url} onChange={event => set('base_url', event.target.value)} required placeholder="https://api.example.com/v1"
        spellCheck={false} autoComplete="off" /></label>
    <label className="field"><span className="field-label">API key {local && <span className="optional">optional for a local model</span>}</span>
      <input type="password" value={form.value} onChange={event => set('value', event.target.value)} required={!local} minLength={local ? 0 : 16}
        placeholder="Paste the key" spellCheck={false} autoComplete="off" /></label>
    <label className="field"><span className="field-label">Name <span className="optional">optional</span></span>
      <input value={form.name} onChange={event => set('name', event.target.value)} maxLength={40} placeholder={`Shown as “${UNNAMED}” if left empty`} /></label>
    {models !== undefined && <label className="field">Model
      <ModelPicker models={models} value={form.model} onChange={model => setForm(prev => ({ ...prev, model }))} />
      {note && <small className="muted">{note}</small>}</label>}
    <div className="custom-form-actions">
      <button className="btn btn-primary" disabled={busy || !form.base_url.trim() || (!local && form.value.trim().length < 16) || (models !== undefined && !form.model.trim())}>
        {busy ? <><span className="spinner spinner-light" /> Checking…</> : models === undefined ? 'Check key' : 'Activate'}</button>
      <small className="muted">Works with services that follow OpenAI’s API format, and with models on this computer such as Ollama (<code>http://localhost:11434/v1</code>).</small>
    </div>
  </form>;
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
