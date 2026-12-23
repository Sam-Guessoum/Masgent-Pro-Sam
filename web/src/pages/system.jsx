import React, { useEffect, useState } from 'react';
import { api } from '../api.js';
import { useWorkspace } from '../context.js';
import { AiKeysPanel, ApiKeyForm } from './apikey.jsx';
import { Icon, Skeleton, Stat, formatBytes, groupIcons } from '../ui.jsx';

export function SystemPage() {
  const { reportError, catalog } = useWorkspace();
  const [system, setSystem] = useState(null);
  const [loading, setLoading] = useState(false);
  const load = () => { setLoading(true); api('/system').then(setSystem).catch(reportError).finally(() => setLoading(false)); };
  useEffect(load, []);
  const unavailable = catalog.tools.filter(tool => tool.unavailable);

  return <div className="stack-lg">
    <header className="page-head">
      <span className="page-icon"><Icon name="gauge" size={22} /></span>
      <div><p className="eyebrow">Workspace</p><h1>System status</h1>
        <p className="muted">What this server can run, and what still needs configuring.</p></div>
      <button className="btn btn-ghost btn-sm" onClick={load} disabled={loading}><Icon name="refresh" size={14} className={loading ? 'spin' : ''} /> Refresh</button>
    </header>
    {!system ? <div className="card"><Skeleton lines={6} /></div> : <>
      <section className="stats-grid">
        <Stat icon="sparkle" label="Tools available" value={`${system.tools_available}/${system.tools_total}`} hint="Enabled on this server" />
        <Stat icon="clock" label="Active runs" value={system.active_runs} hint={system.active_runs ? 'Running or queued' : 'Queue idle'} live={system.active_runs > 0} />
        <Stat icon="folder" label="Stored data" value={formatBytes(system.storage_bytes)} hint="Runs, uploads and outputs" />
        <Stat icon="build" label="Python" value={system.python} hint="Server interpreter" />
      </section>
      <section className="card"><h2>Materials Project connection</h2><ApiKeyForm onChange={load} /></section>
      <section className="card"><h2>AI model keys</h2><AiKeysPanel onChange={load} /></section>
      <div className="two-col">
        <section className="card">
          <h2>Capabilities</h2>
          <ul className="capability-list roomy">
            <Row ok={system.engines.length > 0} title="ML potential engines" detail={system.engines.join(', ') || 'Install CPU PyTorch and CHGNet (web/requirements-mlp.txt).'} />
            <Row ok={system.materials_project} title="Materials Project" detail={system.materials_project ? 'MP_API_KEY configured.' : 'Set MP_API_KEY to enable catalog search and formula lookup.'} />
            <Row ok={system.pseudopotentials} title="VASP pseudopotentials" detail={system.pseudopotentials ? 'POTCAR library found.' : 'Set PMG_VASP_PSP_DIR to a licensed POTCAR library to enable full inputs and workflow generators.'} />
            {Object.entries(system.packages).map(([name, ok]) => <Row key={name} ok={ok} title={name} detail={ok ? 'Installed.' : `Install ${name} to unlock the tools that need it.`} />)}
            <Row ok={system.assistant} title="AI assistant" detail={system.assistant ? 'pydantic-ai installed.' : 'Install pydantic-ai.'} />
          </ul>
        </section>
        <section className="card">
          <h2>Run history</h2>
          {Object.keys(system.run_counts).length ? <div className="bars">
            {Object.entries(system.run_counts).sort((a, b) => b[1] - a[1]).map(([status, count]) => {
              const max = Math.max(...Object.values(system.run_counts));
              return <div key={status} className="bar-row"><span>{status}</span>
                <span className="bar-track"><span className={'bar-fill fill-' + status} style={{ width: `${(count / max) * 100}%` }} /></span><strong>{count}</strong></div>;
            })}
          </div> : <p className="muted">No runs recorded yet.</p>}
          <h2 className="mt">Package versions</h2>
          <dl className="kv compact">{Object.entries(system.versions).map(([name, version]) => <div key={name}><dt>{name}</dt>
            <dd className={version === 'not installed' ? 'muted' : ''}>{version}</dd></div>)}</dl>
        </section>
      </div>
      {unavailable.length > 0 && <section className="card">
        <h2>Tools that need setup</h2>
        <ul className="setup-list">{unavailable.map(tool => <li key={tool.id}>
          <Icon name={groupIcons[tool.page] || 'sparkle'} size={16} /><a href={`#/tools/${tool.page}/${encodeURIComponent(tool.id)}`}>{tool.title}</a>
          <span className="muted">{tool.unavailable}</span></li>)}</ul>
      </section>}
    </>}
  </div>;
}

function Row({ ok, title, detail }) {
  return <li className={ok ? 'ok' : 'off'}><span className="cap-dot"><Icon name={ok ? 'check' : 'close'} size={12} /></span>
    <span>{title}<small>{detail}</small></span></li>;
}

const FAQ = [
  ['Which structure formats can I upload?', 'POSCAR/CONTCAR (any file name) and CIF, up to 1 MB and 128 ordered sites. Analysis tools take a ZIP of VASP outputs (vasprun.xml, OUTCAR, OSZICAR, XDATCAR…) up to 10 MB.'],
  ['Why is a tool marked “Needs setup”?', 'Some tools rely on optional software: PyTorch for ML models, CHGNet or other engines for ML potentials, icet for SQS, a licensed POTCAR library for VASP input sets, or a Materials Project API key. System status lists exactly what is missing.'],
  ['Can I try the workflow analysers without my own data?', 'Yes. Each analyser offers “Masgent example outputs”, a bundled VASP dataset, so you can see the plots and tables it produces.'],
  ['How do I repeat a run with different settings?', 'Open the run in the Results library and choose Run again. The tool opens with the same parameters for you to adjust. Uploaded files are not stored for re-use, so upload them again.'],
  ['Does the AI assistant run tools on its own?', 'No. It explains and plans freely, but any tool that writes files waits until you approve the plan. Each tool call it makes is saved as a normal run in the library.'],
  ['Who can see my runs?', 'Everyone who signs in with the workspace password shares the same library and run history.'],
];

export function HelpPage() {
  const { groups } = useWorkspace();
  const [open, setOpen] = useState(0);
  return <div className="stack-lg">
    <header className="page-head">
      <span className="page-icon"><Icon name="help" size={22} /></span>
      <div><p className="eyebrow">Documentation</p><h1>Help & guide</h1>
        <p className="muted">Everything Masgent can do, how runs work, and shortcuts that speed you up.</p></div>
    </header>
    <section className="card">
      <h2>How a simulation flows</h2>
      <ol className="flow-diagram">
        {[['atom', 'Choose a crystal', 'Explorer, examples or upload'], ['sparkle', 'Configure a tool', 'Presets and guided fields'],
          ['clock', 'Run in the queue', 'Isolated worker process'], ['folder', 'Inspect results', 'Plots, 3D, data, files']].map(([icon, title, text], i) =>
          <li key={title} style={{ '--delay': `${i * 90}ms` }}><span className="flow-icon"><Icon name={icon} size={20} /></span><strong>{title}</strong><small>{text}</small></li>)}
      </ol>
    </section>
    <div className="two-col">
      <section className="card">
        <h2>Toolkits</h2>
        <ul className="help-groups">{groups.map(group => <li key={group.page}>
          <a href={'#/tools/' + group.page}><Icon name={groupIcons[group.page] || 'sparkle'} size={16} /> <strong>{group.title}</strong></a>
          <span className="muted">{group.tools.map(tool => tool.title).join(' · ')}</span></li>)}</ul>
      </section>
      <section className="card">
        <h2>Keyboard shortcuts</h2>
        <dl className="kv shortcuts">
          <div><dt><kbd>Ctrl</kbd> + <kbd>K</kbd></dt><dd>Open the command palette to jump to any tool, page or run</dd></div>
          <div><dt><kbd>↑</kbd> <kbd>↓</kbd> <kbd>Enter</kbd></dt><dd>Move through and open palette results</dd></div>
          <div><dt><kbd>Esc</kbd></dt><dd>Close dialogs and the palette</dd></div>
          <div><dt>Arrow keys</dt><dd>Rotate the focused 3D crystal viewer</dd></div>
          <div><dt>Mouse wheel</dt><dd>Zoom the 3D crystal viewer</dd></div>
          <div><dt><kbd>Enter</kbd> / <kbd>Shift</kbd>+<kbd>Enter</kbd></dt><dd>Send a message / new line in the assistant</dd></div>
        </dl>
        <h2 className="mt">Run statuses</h2>
        <dl className="kv compact">
          <div><dt>queued</dt><dd>Waiting for a free worker (one run at a time, up to five queued)</dd></div>
          <div><dt>running</dt><dd>Executing; logs update live</dd></div>
          <div><dt>succeeded</dt><dd>Finished; outputs are ready</dd></div>
          <div><dt>failed</dt><dd>Stopped with an error; see the message and log</dd></div>
          <div><dt>cancelled</dt><dd>Stopped by a user</dd></div>
        </dl>
      </section>
    </div>
    <section className="card">
      <h2>Frequently asked questions</h2>
      <div className="faq">{FAQ.map(([question, answer], i) => <div key={question} className={'faq-item' + (open === i ? ' open' : '')}>
        <button aria-expanded={open === i} onClick={() => setOpen(open === i ? -1 : i)}>{question}<Icon name="chevron" size={16} className="chev" /></button>
        <div className="faq-body"><div><p>{answer}</p></div></div>
      </div>)}</div>
    </section>
    <section className="card citation">
      <h2>Cite Masgent</h2>
      <p>Liu, G. et al. Masgent: Materials Simulation Agent. DOI <a href="https://doi.org/10.1039/D6DD00043F" target="_blank" rel="noreferrer">10.1039/D6DD00043F</a> · arXiv <a href="https://doi.org/10.48550/arXiv.2512.23010" target="_blank" rel="noreferrer">2512.23010</a></p>
    </section>
  </div>;
}
