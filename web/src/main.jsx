import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { createRoot } from 'react-dom/client';
import './style.css';
import { api } from './api.js';
import { WorkspaceContext } from './context.js';
import { Icon, ToastProvider, groupIcons, navigate, useHashRoute, useInterval, useTheme, useToast } from './ui.jsx';
import { Dashboard, modules, TuringResults } from './pages/dashboard.jsx';
import { ToolsPage } from './pages/tools.jsx';
import { Library } from './pages/library.jsx';
import { Assistant } from './pages/assistant.jsx';
import { JobsPage } from './pages/jobs.jsx';
import { SystemPage, HelpPage } from './pages/system.jsx';
import { MaterialsExplorer } from './materials.jsx';
import { AccountCard } from './account.jsx';
import { LoginScene } from './loginScene.jsx';

try {
  document.documentElement.dataset.theme = localStorage.getItem('masgent-theme') ||
    (matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light');
} catch { /* storage unavailable */ }

function App() {
  const [connection, setConnection] = useState({ clusters: [] });
  const [authenticated, setAuthenticated] = useState(null);
  const [error, setError] = useState('');
  const [theme, toggleTheme] = useTheme();

  useEffect(() => {
    api('/session').then(data => { setConnection({ clusters: [], ...data }); setAuthenticated(data.authenticated); })
      .catch(() => { setAuthenticated(false); setError('Cannot reach the Masgent server. Check that it is running.'); });
  }, []);

  if (authenticated) {
    return <Workspace theme={theme} toggleTheme={toggleTheme} connection={connection}
      signOut={async () => { await api('/logout', {}).catch(() => {}); setAuthenticated(false); }}
      sessionEnded={() => { setAuthenticated(false); setError('Your session ended. Sign in again to continue.'); }} />;
  }
  return <SignIn checking={authenticated === null} initialError={error} connection={connection}
    onSignedIn={() => { setError(''); setAuthenticated(true); }} theme={theme} toggleTheme={toggleTheme} />;
}

export function Brand({ compact }) {
  return <div className="brand">
    <span className="mark" aria-hidden="true">
      <svg viewBox="0 0 32 32" width="22" height="22"><g fill="none" stroke="currentColor" strokeWidth="2.2">
        <circle cx="16" cy="16" r="3.2" fill="currentColor" /><ellipse cx="16" cy="16" rx="13" ry="5.5" />
        <ellipse cx="16" cy="16" rx="13" ry="5.5" transform="rotate(60 16 16)" /><ellipse cx="16" cy="16" rx="13" ry="5.5" transform="rotate(-60 16 16)" />
      </g></svg>
    </span>
    {!compact && <span className="brand-text">Masgent<small>Materials Simulation Agent</small></span>}
  </div>;
}

/** Institution compute links (e.g. an Open OnDemand portal) configured by the operator. */
function ClusterConnections({ connection, compact }) {
  if (!connection.cluster_name && !connection.clusters?.length) return null;
  return <section className={'cluster-connections' + (compact ? ' compact' : '')} aria-label="Compute connections">
    <h2><Icon name="bolt" size={compact ? 13 : 15} /> Compute connections</h2>
    {connection.cluster_name && <p className="cluster-current"><span className="pulse-dot" /> Running on {connection.cluster_name}</p>}
    {connection.clusters.map(cluster => <a key={cluster.url} className="cluster-link" href={cluster.url} rel="noreferrer">
      <span><b>{cluster.portal_only ? `Open ${cluster.name} portal` : `Sign in with ${cluster.name}`}</b>
        {!compact && <small>{cluster.portal_only ? 'Sign in at the institution. A Masgent workspace must be installed there to run jobs.'
          : 'Continue to the institution’s sign-in and Masgent workspace.'}</small>}</span>
      <Icon name="arrowRight" size={14} />
    </a>)}
  </section>;
}

function SignIn({ checking, initialError, onSignedIn, theme, toggleTheme, connection }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(initialError);
  const [show, setShow] = useState(false);
  const [caps, setCaps] = useState(false);
  const [shake, setShake] = useState(false);
  useEffect(() => setError(initialError), [initialError]);

  async function submit(event) {
    event.preventDefault();
    setBusy(true); setError('');
    try {
      await api('/session', { password: new FormData(event.currentTarget).get('password') });
      onSignedIn();
    } catch (err) { setError(err.message); setShake(true); setTimeout(() => setShake(false), 500); } finally { setBusy(false); }
  }

  const capsCheck = event => setCaps(Boolean(event.getModifierState?.('CapsLock')));

  return <main className="login">
    <LoginScene />
    <div className="login-aurora" aria-hidden="true"><span /><span /><span /></div>
    <div className="login-grid" aria-hidden="true" />
    <button className="icon-button login-theme" onClick={toggleTheme} aria-label="Toggle colour theme">
      <Icon name={theme === 'dark' ? 'sun' : 'moon'} /></button>

    <div className="login-shell">
      <section className="login-hero" aria-labelledby="login-hero-title">
        <Brand />
        <p className="login-eyebrow"><span className="pulse-dot" /> Computational materials workspace</p>
        <h1 id="login-hero-title">From crystal structure<br /><span className="login-gradient-text">to physical insight.</span></h1>
        <p className="login-lead">Build structures, prepare and run DFT workflows, train machine-learning potentials and
          analyse every result in one research workspace.</p>
        <ul className="login-features">
          {LOGIN_FEATURES.map(([icon, title, text], i) => <li key={title} style={{ '--i': i }}>
            <span className="login-feature-icon"><Icon name={icon} size={18} /></span>
            <span><b>{title}</b><small>{text}</small></span>
          </li>)}
        </ul>
      </section>

      <div className={'login-card' + (shake ? ' is-shaking' : '')}>
        <div className="login-card-inner">
          <span className="login-lock" aria-hidden="true">
            <svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round">
              <rect x="4.5" y="10.5" width="15" height="10" rx="2.5" /><path d="M8 10.5V7.5a4 4 0 0 1 8 0v3" /><circle cx="12" cy="15.5" r="1.3" fill="currentColor" /></svg>
          </span>
          <h2>Welcome back</h2>
          <p className="muted">Sign in to continue to your Masgent workspace.</p>
          {checking ? <div className="sign-in-check"><span className="spinner" /> Checking your session…</div> :
            connection.upstream_auth ? <p className="alert alert-info" role="status"><Icon name="info" size={16} /> Sign in through your institution’s portal to open this workspace.</p> :
            <form onSubmit={submit} noValidate={false}>
              <label className="field login-field">
                <span className="login-label">Workspace password</span>
                <span className="input-affix login-input">
                  <svg className="login-input-icon" viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" aria-hidden="true">
                    <circle cx="8" cy="15" r="4" /><path d="M11 12l8-8M16 7l2.5 2.5M14 9l2 2" /></svg>
                  <input name="password" type={show ? 'text' : 'password'} autoComplete="current-password" required autoFocus
                    placeholder="Enter the workspace password" onKeyUp={capsCheck} onKeyDown={capsCheck}
                    aria-invalid={Boolean(error) || undefined} aria-describedby={caps ? 'login-caps' : undefined} />
                  <button type="button" className="affix-button" onClick={() => setShow(!show)} aria-pressed={show}>{show ? 'Hide' : 'Show'}</button>
                </span>
              </label>
              {caps && <p id="login-caps" className="login-caps"><Icon name="alert" size={14} /> Caps Lock is on</p>}
              <button className="btn btn-primary btn-block login-submit" disabled={busy}>
                {busy ? <><span className="spinner spinner-light" /> Signing in…</> : <>Sign in <Icon name="arrowRight" size={16} /></>}
              </button>
            </form>}
          {error && <p className="alert alert-error" role="alert"><Icon name="alert" size={16} /> {error}</p>}
          <ClusterConnections connection={connection} />
          <p className="login-note"><Icon name="info" size={14} /> Access is limited to members of this workspace. Sessions expire automatically.</p>
        </div>
      </div>
    </div>
    <footer className="login-footer">Masgent · Materials Simulation Agent</footer>
  </main>;
}

const LOGIN_FEATURES = [
  ['atom', 'Structures & defects', 'Crystals from five databases, supercells, vacancies, SQS and interfaces.'],
  ['flow', 'DFT workflows', 'Convergence, EOS, elastic, AIMD, NEB, DOS & band on VASP.'],
  ['mlp', 'ML potentials', 'Fast relaxations and molecular dynamics with pretrained models.'],
  ['gauge', 'Analysis you can publish', 'Figures, band gaps and transport, with every run kept.'],
];

function Workspace({ signOut, sessionEnded, theme, toggleTheme, connection }) {
  const toast = useToast();
  const route = useHashRoute();
  const [catalog, setCatalog] = useState(null);
  const [runs, setRuns] = useState([]);
  const [material, setMaterial] = useState('');
  const [navOpen, setNavOpen] = useState(false);
  const [palette, setPalette] = useState(false);
  const [loadError, setLoadError] = useState('');
  const statuses = useRef(null);

  const reportError = useCallback(error => {
    if (error?.status === 401) sessionEnded();
    else toast(error?.message || String(error), { tone: 'error' });
  }, [sessionEnded, toast]);

  const loadCatalog = useCallback(() => {
    setLoadError('');
    api('/catalog').then(setCatalog).catch(error => {
      if (error.status === 401) sessionEnded(); else setLoadError(error.message);
    });
  }, [sessionEnded]);
  useEffect(loadCatalog, [loadCatalog]);

  const refreshRuns = useCallback(async () => {
    try {
      const data = await api('/runs?limit=200');
      const previous = statuses.current;
      const next = Object.fromEntries(data.items.map(run => [run.run_id, run.status]));
      if (previous) {
        for (const run of data.items) {
          const before = previous[run.run_id];
          if (['queued', 'running'].includes(before) && !['queued', 'running'].includes(run.status)) {
            const tone = run.status === 'succeeded' ? 'success' : run.status === 'failed' ? 'error' : 'info';
            toast(`${run.label || run.tool_title} ${run.status}.`, { tone, duration: 7000,
              action: { label: 'View', run: () => navigate('results', run.run_id) } });
          }
        }
      }
      statuses.current = next;
      setRuns(data.items);
    } catch (error) {
      if (error.status === 401) sessionEnded();
    }
  }, [sessionEnded, toast]);
  useEffect(() => { refreshRuns(); }, [refreshRuns]);
  const active = runs.filter(run => ['queued', 'running'].includes(run.status)).length;
  useInterval(refreshRuns, active ? 2000 : 8000);

  useEffect(() => {
    const onKey = event => {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'k') { event.preventDefault(); setPalette(open => !open); }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);
  useEffect(() => setNavOpen(false), [route.join('/')]);

  const groups = useMemo(() => {
    const seen = new Map();
    for (const tool of catalog?.tools || []) {
      if (!seen.has(tool.page)) seen.set(tool.page, { page: tool.page, title: tool.group, tools: [] });
      seen.get(tool.page).tools.push(tool);
    }
    const order = ['build', 'defects', 'surfaces', 'vasp', 'workflows', 'mlp', 'mltoolkit'];
    return [...seen.values()].sort((a, b) => order.indexOf(a.page) - order.indexOf(b.page));
  }, [catalog]);

  const workspace = useMemo(() => ({ catalog, groups, runs, refreshRuns, reportError, material, setMaterial, reloadCatalog: loadCatalog }),
    [catalog, groups, runs, refreshRuns, reportError, material, loadCatalog]);

  const [section = '', first, second] = route;
  let page;
  if (loadError) {
    page = <div className="card center-card"><Icon name="alert" size={28} /><h2>Could not load the workspace</h2>
      <p className="muted">{loadError}</p><button className="btn btn-primary" onClick={loadCatalog}>Try again</button></div>;
  } else if (!catalog) {
    page = <div className="page-loading"><span className="spinner spinner-lg" /><p>Loading workspace…</p></div>;
  } else if (section === 'explorer') {
    page = <MaterialsExplorer api={api} onError={reportError} useMaterial={id => {
      setMaterial(id);
      const mlp = catalog.tools.find(tool => tool.id === 'run_simulation_using_mlps');
      toast('Crystal selected. Choose a tool to use it as input.', { tone: 'success' });
      navigate('tools', mlp && !mlp.unavailable ? 'mlp' : 'build');
    }} />;
  } else if (section === 'turing') {
    page = <TuringResults key={first} moduleId={first} />;
  } else if (section === 'tools') {
    const mod = modules.find(m=>m.id===second);
    page = <div className="stack">
      {mod && <div className="section-head"><strong>{mod.title}</strong><a className="btn btn-ghost" href={'#/turing/'+mod.id}>View Turing results</a></div>}
      <ToolsPage page={first || groups[0]?.page} toolId={second} />
    </div>;
  } else if (section === 'results') {
    page = <Library runId={first} />;
  } else if (section === 'jobs') {
    page = <JobsPage key={first || ''} jobId={first} />;
  } else if (section === 'assistant') {
    page = <Assistant />;
  } else if (section === 'system') {
    page = <SystemPage />;
  } else if (section === 'help') {
    page = <HelpPage />;
  } else {
    page = <Dashboard />;
  }

  const link = (target, label, icon, extra) => {
    const current = target === '' ? section === '' : section === 'tools' ? [section,first,second].filter(Boolean).join('/') === target : section === target;
    return <a href={'#/' + target} className="nav-link" aria-current={current ? 'page' : undefined}>
      <Icon name={icon} className={'nav-icon ni-' + icon} /><span>{label}</span>{extra}
    </a>;
  };

  return <WorkspaceContext.Provider value={workspace}>
    <div className={'shell' + (navOpen ? ' nav-open' : '')}>
      <aside className="sidebar">
        <div className="sidebar-head"><Brand />
          <button className="icon-button only-mobile" aria-label="Close menu" onClick={() => setNavOpen(false)}><Icon name="close" /></button>
        </div>
        <nav aria-label="Workspace">
          {link('', 'Dashboard', 'home')}
          {link('explorer', 'Materials explorer', 'atom')}
          {link('turing','Turing results','folder')}
          <p className="nav-heading">Simulation modules</p>
          {modules.map(m=>{
            const tool=catalog?.tools.find(t=>t.id===m.id);
            return tool && <React.Fragment key={m.id}>{link('tools/'+tool.page+'/'+m.id,m.title,groupIcons[tool.page]||'sparkle')}</React.Fragment>;
          })}
          <details><summary className="nav-heading" style={{cursor:'pointer'}}>Supporting tools</summary>
          {groups.map(group => <React.Fragment key={group.page}>{link('tools/' + group.page, group.title, groupIcons[group.page] || 'sparkle',
            <span className="nav-count">{group.tools.filter(tool => !tool.unavailable).length}</span>)}</React.Fragment>)}
          </details><p className="nav-heading">Workspace</p>
          {link('jobs', 'Job queue', 'clock', active ? <span className="nav-live">{active}</span> : null)}
          {link('results', 'Results library', 'folder')}
          {link('assistant', 'AI assistant', 'chat')}
          {link('system', 'System status', 'gauge')}
          {link('help', 'Help & guide', 'help')}
        </nav>
        <ClusterConnections connection={connection} compact />
        <AccountCard theme={theme} toggleTheme={toggleTheme} />
        {connection.upstream_auth ? <p className="cluster-session">Manage sign-out in your institution’s portal.</p>
          : <button className="nav-link nav-signout" onClick={signOut}><Icon name="logout" className="nav-icon ni-logout" /><span>Sign out</span></button>}
      </aside>
      <div className="scrim" onClick={() => setNavOpen(false)} aria-hidden="true" />
      <div className="main-column">
        <header className="topbar">
          <button className="icon-button only-mobile" aria-label="Open menu" onClick={() => setNavOpen(true)}><Icon name="menu" /></button>
          <button className="search-trigger" onClick={() => setPalette(true)}>
            <Icon name="search" size={16} /><span>Search tools, pages and runs…</span><kbd>Ctrl K</kbd>
          </button>
          <div className="topbar-actions">
            <a className="btn btn-ghost btn-sm queue-button" href="#/jobs" aria-label="Job queue"><Icon name="clock" size={15} /> <span>Job queue</span></a>
            <button className="icon-button" onClick={toggleTheme} aria-label={theme === 'dark' ? 'Switch to light theme' : 'Switch to dark theme'}
              title="Toggle theme"><Icon name={theme === 'dark' ? 'sun' : 'moon'} /></button>
          </div>
        </header>
        <main className="workspace" id="main">
          <div className="page-transition" key={section + '/' + (section === 'tools' ? first : '')}>{page}</div>
        </main>
      </div>
      {palette && <CommandPalette close={() => setPalette(false)} groups={groups} runs={runs} toggleTheme={toggleTheme} />}
    </div>
  </WorkspaceContext.Provider>;
}

function CommandPalette({ close, groups, runs, toggleTheme }) {
  const [query, setQuery] = useState('');
  const [index, setIndex] = useState(0);
  const listRef = useRef(null);
  const items = useMemo(() => {
    const pages = [
      ['Dashboard', 'home', ''], ['Materials explorer', 'atom', 'explorer'], ['Job queue', 'clock', 'jobs'], ['Results library', 'folder', 'results'],
      ['AI assistant', 'chat', 'assistant'], ['System status', 'gauge', 'system'], ['Help & guide', 'help', 'help'],
    ].map(([label, icon, target]) => ({ label, icon, hint: 'Page', run: () => navigate(target) }));
    const tools = groups.flatMap(group => group.tools.map(tool => ({
      label: tool.title, icon: groupIcons[group.page] || 'sparkle', hint: group.title + (tool.unavailable ? ' · unavailable' : ''),
      terms: [tool.description, ...(tool.keywords || [])].join(' '), run: () => navigate('tools', group.page, tool.id),
    })));
    const recent = runs.slice(0, 30).map(run => ({ label: run.label || run.tool_title, icon: 'clock', hint: 'Run · ' + run.status,
      terms: run.run_id, run: () => navigate('results', run.run_id) }));
    return [...pages, ...tools, { label: 'Toggle light / dark theme', icon: 'moon', hint: 'Action', run: toggleTheme }, ...recent];
  }, [groups, runs, toggleTheme]);
  const words = query.toLowerCase().split(/\s+/).filter(Boolean);
  const matches = items.filter(item => words.every(word => (item.label + ' ' + item.hint + ' ' + (item.terms || '')).toLowerCase().includes(word))).slice(0, 40);
  useEffect(() => setIndex(0), [query]);
  useEffect(() => { listRef.current?.children[index]?.scrollIntoView({ block: 'nearest' }); }, [index]);
  const choose = item => { close(); item.run(); };

  return <div className="modal-backdrop palette-backdrop" onMouseDown={event => { if (event.target === event.currentTarget) close(); }}>
    <div className="palette" role="dialog" aria-modal="true" aria-label="Command palette">
      <div className="palette-input"><Icon name="search" />
        <input autoFocus placeholder="Type a tool, page, keyword or run…" value={query} onChange={event => setQuery(event.target.value)}
          role="combobox" aria-expanded="true" aria-controls="palette-list"
          onKeyDown={event => {
            if (event.key === 'ArrowDown') { event.preventDefault(); setIndex(i => Math.min(i + 1, matches.length - 1)); }
            if (event.key === 'ArrowUp') { event.preventDefault(); setIndex(i => Math.max(i - 1, 0)); }
            if (event.key === 'Enter' && matches[index]) choose(matches[index]);
            if (event.key === 'Escape') close();
          }} />
        <kbd>Esc</kbd>
      </div>
      <ul className="palette-list" id="palette-list" role="listbox" ref={listRef}>
        {matches.map((item, i) => <li key={item.label + item.hint + i} role="option" aria-selected={i === index}
          onMouseEnter={() => setIndex(i)} onClick={() => choose(item)}>
          <Icon name={item.icon} size={16} /><span>{item.label}</span><small>{item.hint}</small>
        </li>)}
        {!matches.length && <li className="palette-empty">No matches for “{query}”.</li>}
      </ul>
    </div>
  </div>;
}

function ToolForm({ tool, examples, material, submit }) {
  const [values, setValues] = useState(() => Object.fromEntries(tool.fields.map(field => [
    field.name, field.kind === 'structure' ? (material ? material : examples[0] || '') : field.default ?? '',
  ])));
  const [busy, setBusy] = useState(false);
  const [uploads, setUploads] = useState({});
  const [inputError, setInputError] = useState('');
  const set = (name, value) => setValues(previous => ({ ...previous, [name]: value }));
  const fields = tool.fields.filter(field => {
    if (field.name === 'custom_kppa') return values.accuracy_level === 'Custom';
    if (field.name === 'scale_factors' && 'task_type' in values) return values.task_type === 'eos';
    if (['temperature', 'md_steps', 'md_timestep'].includes(field.name) && 'task_type' in values) return values.task_type === 'md';
    if (['max_steps', 'fmax'].includes(field.name)) return values.task_type !== 'md';
    if (field.name === 'kpoint_levels') return values.test_type !== 'encut';
    if (field.name === 'encut_levels') return values.test_type !== 'kpoints';
    return true;
  });

  async function run(event) {
    event.preventDefault();
    setInputError('');
    setBusy(true);
    try {
      const params = Object.fromEntries(await Promise.all(fields.map(async field => {
      const file = uploads[field.name];
      if (file) return [field.name, { filename: file.name, upload: await encodeFile(file) }];
      let value = values[field.name];
      if (field.kind === 'miller' && !Array.isArray(value)) value = value.trim().split(/\s+/).map(Number);
      if (['list_float', 'list_int'].includes(field.kind) && !Array.isArray(value)) value = value.trim().split(/[\s,]+/).map(Number);
      if (['int', 'float', 'number'].includes(field.type) && value !== '') value = Number(value);
      return [field.name, value];
      })));
      await submit(params);
    } catch (error) { setInputError(error.message); }
    finally { setBusy(false); }
  }

  return <form className="panel tool-form" onSubmit={run}>
    <div className="fields">{fields.map(field => {
      const value = values[field.name];
      const options = field.kind === 'structure' ? (material && !examples.includes(material) ? [material, ...examples] : examples) : field.options;
      let control;
      if (field.kind === 'folder') {
        control = null;
      } else if (options) {
        control = <select value={value} required={!uploads[field.name]} disabled={Boolean(uploads[field.name])} onChange={event => set(field.name, event.target.value)}>
          <option value="" disabled>Choose an option</option>
          {options.map(option => <option key={option} value={option}>{option === material && !examples.includes(option) ? option.slice(option.indexOf(':') + 1) + ' · Imported crystal' : field.labels?.[option] ?? option}</option>)}
        </select>;
      } else if (field.type === 'bool') {
        control = <input type="checkbox" checked={Boolean(value)} onChange={event => set(field.name, event.target.checked)} />;
      } else {
        const numeric = ['int', 'float', 'number'].includes(field.type);
        control = <input type={numeric ? 'number' : 'text'} required min={field.min ?? undefined}
          max={field.max ?? undefined} step={field.type === 'int' ? 1 : 'any'}
          value={Array.isArray(value) ? value.join(' ') : value}
          onChange={event => set(field.name, event.target.value)} />;
      }
      const accept = { structure: '.cif,.vasp,.poscar,.contcar,*', folder: '.zip', csv: '.csv' }[field.kind];
      return <div key={field.name} className="tool-field">
        {control && <label>{field.label}{control}</label>}
        {accept && <label>{field.kind === 'folder' ? field.label + ' (ZIP)' : 'Or upload ' + field.label.toLowerCase()}
          <input type="file" accept={accept} required={field.kind === 'folder'} onChange={event => {
            const file = event.target.files[0];
            setUploads(current => ({ ...current, [field.name]: file }));
          }} />
        </label>}
      </div>;
    })}</div>
    {inputError && <p className="error" role="alert">{inputError}</p>}
    <button className="primary" disabled={busy}>{busy ? 'Submitting…' : 'Run tool'}</button>
  </form>;
}

function encodeFile(file) {
  if (file.size > 10 * 1024 * 1024) throw new Error('Each upload must be 10 MB or smaller.');
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result.split(',')[1]);
    reader.onerror = () => reject(new Error('Could not read ' + file.name + '.'));
    reader.readAsDataURL(file);
  });
}

createRoot(document.getElementById('root')).render(<ToastProvider><App /></ToastProvider>);
