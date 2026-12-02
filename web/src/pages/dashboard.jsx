import React, { useEffect, useState } from 'react';
import { api } from '../api.js';
import { useWorkspace } from '../context.js';
import { EmptyState, Icon, StatusBadge, formatDate, groupIcons, navigate } from '../ui.jsx';

const groupBlurbs = {
  build: 'Convert formats, switch coordinates and build supercells.',
  defects: 'Vacancies, substitutions, interstitials and SQS alloys.',
  surfaces: 'Cleave surface slabs and match interfaces.',
  vasp: 'INCAR, KPOINTS, full input sets and Slurm scripts.',
  workflows: 'Convergence, EOS, elastic, AIMD and NEB — generate and analyse.',
  mlp: 'CHGNet, SevenNet, Orb-v3 and MatterSim relaxations, EOS and MD.',
  mltoolkit: 'Feature analysis, PCA, CVAE augmentation and neural networks.',
};

export function Dashboard() {
  const { groups, runs, catalog } = useWorkspace();
  const [system, setSystem] = useState(null);
  useEffect(() => { api('/system').then(setSystem).catch(() => setSystem(false)); }, []);

  const available = catalog.tools.filter(tool => !tool.unavailable).length;
  const succeeded = runs.filter(run => run.status === 'succeeded').length;
  const active = runs.filter(run => ['queued', 'running'].includes(run.status)).length;
  const hour = new Date().getHours();
  const greeting = hour < 12 ? 'Good morning' : hour < 18 ? 'Good afternoon' : 'Good evening';

  return <div className="stack-lg">
    <section className="hero card">
      <div className="hero-text">
        <p className="eyebrow"><Icon name="sparkle" size={14} /> Materials Simulation Agent</p>
        <h1>{greeting}. What will you simulate today?</h1>
        <p className="muted">Masgent streamlines DFT workflows, fast machine-learning-potential simulations and lightweight ML modelling, all from one workspace.</p>
        <div className="hero-actions">
          <a className="btn btn-primary" href="#/explorer"><Icon name="atom" size={16} /> Explore materials</a>
          <a className="btn btn-ghost" href="#/assistant"><Icon name="chat" size={16} /> Ask the AI assistant</a>
        </div>
      </div>
      <div className="hero-art" aria-hidden="true">
        <div className="lattice">{Array.from({ length: 27 }, (_, i) => {
          const [x, y, z] = [i % 3, Math.floor(i / 3) % 3, Math.floor(i / 9)].map(n => (n - 1) * 46);
          return <span key={i} style={{ left: '50%', top: '50%', marginLeft: -8, marginTop: -8, transform: `translate3d(${x}px, ${y}px, ${z}px)` }} />;
        })}</div>
      </div>
    </section>

    <section className="stats-grid" aria-label="Workspace summary">
      <Stat icon="sparkle" label="Tools ready" value={`${available}/${catalog.tools.length}`} hint="Available on this server" />
      <Stat icon="folder" label="Runs" value={runs.length} hint="In the results library" onClick={() => navigate('results')} />
      <Stat icon="check" label="Succeeded" value={succeeded} hint={runs.length ? `${Math.round(succeeded / runs.length * 100)}% success rate` : 'No runs yet'} />
      <Stat icon="clock" label="Active" value={active} hint={active ? 'Running or queued' : 'Queue is idle'} live={active > 0} onClick={() => navigate('results')} />
    </section>

    <div className="dashboard-columns">
      <section>
        <div className="section-head"><h2>Simulation toolkits</h2><a href="#/help" className="link-quiet">How it works <Icon name="chevron" size={14} /></a></div>
        <div className="tool-group-grid">
          {groups.map((group, i) => {
            const ready = group.tools.filter(tool => !tool.unavailable).length;
            return <a key={group.page} href={'#/tools/' + group.page} className="group-card card interactive" style={{ '--delay': `${i * 45}ms` }}>
              <span className={'group-icon tone-' + (i % 6)}><Icon name={groupIcons[group.page] || 'sparkle'} size={20} /></span>
              <h3>{group.title}</h3>
              <p>{groupBlurbs[group.page] || `${group.tools.length} tools`}</p>
              <span className="group-meta">{ready} of {group.tools.length} ready <Icon name="arrowRight" size={14} /></span>
            </a>;
          })}
        </div>
      </section>

      <aside className="stack">
        <section className="card">
          <div className="section-head"><h2>Recent runs</h2><a href="#/results" className="link-quiet">View all</a></div>
          {runs.length ? <ul className="recent-list">
            {runs.slice(0, 6).map(run => <li key={run.run_id}><a href={'#/results/' + encodeURIComponent(run.run_id)}>
              <span className="recent-title">{run.label || run.tool_title}<small>{formatDate(run.created)}</small></span>
              <StatusBadge status={run.status} />
            </a></li>)}
          </ul> : <EmptyState icon="folder" title="No runs yet"><p className="muted">Pick a tool and load a preset to make your first run.</p></EmptyState>}
        </section>
        <section className="card">
          <div className="section-head"><h2>Server capabilities</h2><a href="#/system" className="link-quiet">Details</a></div>
          {system === null ? <div className="skeleton-group"><div className="skeleton" /><div className="skeleton" /></div> :
            system === false ? <p className="muted">Status unavailable.</p> :
              <ul className="capability-list">
                <Capability ok={system.engines.length > 0} label="ML potentials" detail={system.engines.join(', ') || 'No engine installed'} />
                <Capability ok={system.materials_project} label="Materials Project" detail={system.materials_project ? 'API key configured' : 'MP_API_KEY not set'} />
                <Capability ok={system.pseudopotentials} label="VASP pseudopotentials" detail={system.pseudopotentials ? 'Library found' : 'Not configured'} />
                <Capability ok={system.packages.PyTorch} label="PyTorch ML toolkit" detail={system.packages.PyTorch ? 'Installed' : 'Not installed'} />
                <Capability ok={system.assistant} label="AI assistant" detail={system.assistant ? 'Ready' : 'pydantic-ai missing'} />
              </ul>}
        </section>
      </aside>
    </div>

    <section className="card steps-card">
      <h2>Your first simulation in three steps</h2>
      <ol className="steps">
        <li><span>1</span><div><strong>Pick a crystal</strong><p>Browse bundled examples, Materials Project, OQMD, AFLOW, Alexandria or NOMAD — or upload a POSCAR/CIF.</p></div></li>
        <li><span>2</span><div><strong>Choose a tool</strong><p>Load a preset or tune parameters. Every field explains itself.</p></div></li>
        <li><span>3</span><div><strong>Review results</strong><p>Plots, interactive charts, 3D structures and downloadable files land in the library.</p></div></li>
      </ol>
    </section>
  </div>;
}

function Stat({ icon, label, value, hint, onClick, live }) {
  const Tag = onClick ? 'button' : 'div';
  return <Tag className={'stat card' + (onClick ? ' interactive' : '')} onClick={onClick} type={onClick ? 'button' : undefined}>
    <span className="stat-icon"><Icon name={icon} /></span>
    <span className="stat-label">{label}{live && <span className="pulse-dot" />}</span>
    <strong className="stat-value">{value}</strong>
    <span className="stat-hint">{hint}</span>
  </Tag>;
}

function Capability({ ok, label, detail }) {
  return <li className={ok ? 'ok' : 'off'}><span className="cap-dot"><Icon name={ok ? 'check' : 'close'} size={12} /></span>
    <span>{label}<small>{detail}</small></span></li>;
}
