import React, { useEffect, useState } from 'react';
import { HeroLattice } from './heroLattice.jsx';
import { api } from '../api.js';
import { useWorkspace } from '../context.js';
import { EmptyState, Icon, StatusBadge, formatDate, groupIcons, navigate } from '../ui.jsx';

const groupBlurbs = {
  build: 'Convert file formats, change coordinate systems and generate supercells.',
  defects: 'Create vacancies, substitutions, interstitials and special quasirandom structures (SQS).',
  surfaces: 'Cleave surface slabs and construct lattice-matched interfaces.',
  vasp: 'Generate INCAR, KPOINTS and complete VASP input sets, along with Slurm job scripts.',
  workflows: 'Set up and analyse convergence tests, equations of state, elastic constants, AIMD and NEB.',
  mlp: 'Run relaxations, equations of state and molecular dynamics with CHGNet, SevenNet, Orb-v3 and MatterSim.',
  mltoolkit: 'Feature analysis, PCA, CVAE data augmentation and neural-network property models.',
};

export function Dashboard() {
  const { groups, runs, catalog } = useWorkspace();
  const [system, setSystem] = useState(null);
  useEffect(() => { api('/system').then(setSystem).catch(() => setSystem(false)); }, []);

  const available = catalog.tools.filter(tool => !tool.unavailable).length;
  const succeeded = runs.filter(run => run.status === 'succeeded').length;
  const active = runs.filter(run => ['queued', 'running'].includes(run.status)).length;

  return <div className="stack-lg">
    <section className="hero card">
      <div className="hero-text">
        <p className="eyebrow"><Icon name="sparkle" size={14} /> Computational materials workspace</p>
        <h1>Model, simulate and analyse materials in one place.</h1>
        <p className="muted">Masgent brings structure preparation, DFT input generation, machine-learning interatomic potentials and property modelling into a single workspace, with every run recorded in your results library.</p>
        <div className="hero-actions">
          <a className="btn btn-primary" href="#/explorer"><Icon name="atom" size={16} /> Explore materials</a>
          <a className="btn btn-ghost" href="#/assistant"><Icon name="chat" size={16} /> Ask the assistant</a>
        </div>
      </div>
      <div className="hero-art">
        <HeroLattice />
      </div>
    </section>

    <section className="stats-grid" aria-label="Workspace summary">
      <Stat icon="sparkle" label="Tools available" value={`${available}/${catalog.tools.length}`} hint="Enabled on this server" />
      <Stat icon="folder" label="Total runs" value={runs.length} hint="Stored in the results library" onClick={() => navigate('results')} />
      <Stat icon="check" label="Completed" value={succeeded} hint={runs.length ? `${Math.round(succeeded / runs.length * 100)}% success rate` : 'No runs recorded'} />
      <Stat icon="clock" label="In progress" value={active} hint={active ? 'Running or queued' : 'Queue idle'} live={active > 0} onClick={() => navigate('results')} />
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
              <span className="group-meta">{ready} of {group.tools.length} available <Icon name="arrowRight" size={14} /></span>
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
          </ul> : <EmptyState icon="folder" title="No runs yet"><p className="muted">Completed calculations will appear here. Choose a toolkit and load a preset to begin.</p></EmptyState>}
        </section>
        <section className="card">
          <div className="section-head"><h2>System status</h2><a href="#/system" className="link-quiet">Details</a></div>
          {system === null ? <div className="skeleton-group"><div className="skeleton" /><div className="skeleton" /></div> :
            system === false ? <p className="muted">System status could not be retrieved.</p> :
              <ul className="capability-list">
                <Capability ok={system.engines.length > 0} label="ML potentials" detail={system.engines.join(', ') || 'No engine installed'} />
                <Capability ok={system.materials_project} label="Materials Project" detail={system.materials_project ? 'API key configured' : 'API key not configured (MP_API_KEY)'} />
                <Capability ok={system.pseudopotentials} label="VASP pseudopotentials" detail={system.pseudopotentials ? 'Library located' : 'Not configured'} />
                <Capability ok={system.packages.PyTorch} label="PyTorch (ML toolkit)" detail={system.packages.PyTorch ? 'Installed' : 'Not installed'} />
                <Capability ok={system.assistant} label="AI assistant" detail={system.assistant ? 'Ready' : 'Requires pydantic-ai'} />
              </ul>}
        </section>
      </aside>
    </div>

    <section className="card steps-card">
      <h2>Get started in three steps</h2>
      <ol className="steps">
        <li><span>1</span><div><strong>Select a structure</strong><p>Browse curated examples or search Materials Project, OQMD, AFLOW, Alexandria and NOMAD. You can also upload your own POSCAR or CIF file.</p></div></li>
        <li><span>2</span><div><strong>Configure the calculation</strong><p>Start from a preset or adjust parameters individually. Each field includes inline guidance.</p></div></li>
        <li><span>3</span><div><strong>Review the results</strong><p>Plots, interactive charts, 3D structures and output files are saved to the results library, ready to inspect and download.</p></div></li>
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
