import React, { useCallback, useEffect, useRef, useState } from 'react';
import { api, encodeFile } from '../api.js';
import { useWorkspace } from '../context.js';
import { DropZone, Icon, formatDate, useInterval, useToast } from '../ui.jsx';

const SAVED_KEY = 'masgent-aimd-cluster';
const CLUSTER_FIELDS = ['partition', 'nodes', 'ntasks', 'walltime', 'memory', 'constraint', 'account', 'vasp_module',
  'potcar_root', 'remote_base', 'setup'];
const STATUS = {
  draft: ['Ready to submit', 'info'], submitting: ['Submitting', 'info'], submitted: ['Submitted', 'success'],
  failed: ['Not submitted', 'danger'], unknown: ['Check the cluster', 'warning'],
};
const start = {
  name: '', temperatures: '600, 800, 1000, 1200', target_steps: 10000, equilibration_steps: 2000, potim_fs: 2,
  supercell_multiplier: 8, mobile_element: '', mobile_charge: '', defects: [], defect_charge: 0, encut: 520,
  kpoints: '1 1 1', pbe_u: 'auto', ispin: 'auto', extrapolate_temperature: 300, potcars: {},
  potcar_root: '', remote_base: '~/masgent_aimd', setup: '',
};

function savedCluster() {
  try { return JSON.parse(localStorage.getItem(SAVED_KEY)) || {}; } catch { return {}; }
}

/** Build an AIMD job from a form, review it, then submit it to the cluster over SSH. */
export function AimdPanel() {
  const { catalog, material, reportError } = useWorkspace();
  const [cluster, setCluster] = useState(null);
  const [structure, setStructure] = useState(material || catalog.examples[0] || '');
  const [upload, setUpload] = useState(null);
  const [info, setInfo] = useState(null);
  const [form, setForm] = useState(start);
  const [job, setJob] = useState(null);
  const [jobs, setJobs] = useState([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [structureError, setStructureError] = useState('');
  const source = useRef(null);
  const set = (name, value) => setForm(current => ({ ...current, [name]: value }));

  const loadJobs = useCallback(() => api('/cluster/aimd/jobs').then(data => setJobs(data.items)).catch(reportError), [reportError]);
  useEffect(() => {
    api('/cluster').then(({ defaults, ...state }) => {
      setCluster(state);
      setForm(current => ({ ...current, ...defaults, ...savedCluster() }));
    }).catch(reportError);
    loadJobs();
  }, [loadJobs, reportError]);

  useEffect(() => {
    let current = true;
    setInfo(null); setStructureError('');
    (async () => {
      try {
        source.current = upload ? { filename: upload.name, upload: await encodeFile(upload) } : structure;
        const next = await api('/cluster/aimd/inspect', { structure: source.current });
        if (!current) return;
        setInfo(next);
        setForm(previous => {
          const mobile = next.elements.includes(previous.mobile_element) ? previous.mobile_element
            : ['Li', 'Na', 'O'].find(el => next.elements.includes(el)) || next.elements[0];
          return { ...previous, name: `${next.formula} AIMD`, mobile_element: mobile, mobile_charge: next.charges[mobile] || '',
            potcars: next.potcars, defects: previous.defects.filter(row => row.type !== 'vacancy' || next.elements.includes(row.element)) };
        });
      } catch (err) {
        if (!current) return;
        if (err.status === 401) reportError(err); else setStructureError(err.message);
      }
    })();
    return () => { current = false; };
  }, [structure, upload, reportError]);

  const elements = [...new Set([...(info?.elements || []), ...form.defects.map(row => row.element).filter(el => /^[A-Z][a-z]?$/.test(el))])];

  async function create(event) {
    event.preventDefault();
    setBusy(true); setError('');
    const list = value => String(value).trim().split(/[\s,;]+/).filter(Boolean).map(Number);
    const int = value => value === '' ? null : Number(value);
    try {
      const numbers = Object.fromEntries(['target_steps', 'equilibration_steps', 'potim_fs', 'supercell_multiplier', 'mobile_charge',
        'defect_charge', 'encut', 'extrapolate_temperature', 'nodes', 'ntasks'].map(key => [key, int(form[key])]));
      const created = await api('/cluster/aimd/jobs', { ...form, ...numbers, structure: source.current,
        temperatures: list(form.temperatures), kpoints: list(form.kpoints),
        defects: form.defects.map(row => ({ ...row, count: int(row.count), site_type: int(row.site_type) })),
        potcars: Object.fromEntries(elements.map(el => [el, form.potcars[el] ?? el])) });
      try { localStorage.setItem(SAVED_KEY, JSON.stringify(Object.fromEntries(CLUSTER_FIELDS.map(key => [key, form[key]])))); } catch { /* storage unavailable */ }
      setJob(created);
      window.scrollTo({ top: 0 });
    } catch (err) {
      if (err.status === 401) reportError(err); else setError(err.message);
    } finally { setBusy(false); }
  }

  const host = cluster?.host || 'the cluster';
  if (job) {
    return <JobReview job={job} setJob={setJob} cluster={cluster} setCluster={setCluster} onFinished={loadJobs} back={() => setJob(null)} />;
  }
  if (!cluster) return <div className="skeleton-group"><div className="skeleton" /><div className="skeleton" /></div>;

  const input = (name, label, props = {}, hint) => <Labelled label={label} hint={hint} optional={props.required === false}>
    <input type="text" required value={form[name]} onChange={event => set(name, event.target.value)} {...props} /></Labelled>;
  const num = (name, label, min, max, hint, step = 1) => input(name, label, { type: 'number', min, max, step }, hint);
  const options = material ? [material, ...catalog.examples.filter(name => name !== material)] : catalog.examples;

  return <form className="tool-form" onSubmit={create}>
    <p className="muted">Fill in the calculation, create the job and review its files. Nothing is sent to {host} until you choose Submit.</p>

    <Section title="Structure">
      <div className="field field-wide">
        <span className="field-label"><label htmlFor="aimd-structure">Crystal structure</label></span>
        <div className="picker">
          <select id="aimd-structure" value={upload ? '' : structure} disabled={Boolean(upload)} onChange={event => setStructure(event.target.value)}>
            {upload && <option value="">Using uploaded file</option>}
            {options.map(option => <option key={option} value={option}>{option === material && option.includes(':')
              ? `${option.slice(option.indexOf(':') + 1)} (from explorer)` : option}</option>)}
          </select>
          <DropZone accept=".cif,.vasp,.poscar,.contcar,POSCAR,CONTCAR" file={upload} onFile={setUpload} label="Upload POSCAR or CIF" />
        </div>
        <small className="field-hint">Use the relaxed, defect-free unit cell. The supercell and any defects are made for you.</small>
        {structureError && <small className="field-error" role="alert">{structureError}</small>}
        {info && <small className="field-hint">{info.formula} · {info.sites} atoms · {Object.entries(info.counts).map(([el, n]) => `${el} ${n}`).join(', ')}</small>}
      </div>
      {input('name', 'Job name', { maxLength: 60 })}
      {num('supercell_multiplier', 'Supercell size (× unit cell)', 1, 200, info && Number(form.supercell_multiplier) > 0
        ? `About ${info.sites * form.supercell_multiplier} atoms. The cluster picks the most compact cell near this size.` : null)}
    </Section>

    <Section title="Molecular dynamics">
      {input('temperatures', 'Temperatures (K)', {}, 'One Slurm job per temperature. Use at least two for an activation energy.')}
      {num('target_steps', 'MD steps per temperature', 10, 1000000, `${(form.target_steps * form.potim_fs / 1000).toFixed(1)} ps in total`)}
      {num('equilibration_steps', 'Equilibration steps', 0, 1000000, 'Left out of the analysis.')}
      {num('potim_fs', 'Time step (fs)', 0.1, 10, 'Use 1 fs or less if the cell contains hydrogen.', 0.1)}
      <Labelled label="Mobile element" hint="The ion whose diffusion is measured.">
        <select required value={form.mobile_element} onChange={event => setForm(current => ({ ...current, mobile_element: event.target.value,
          mobile_charge: info?.charges[event.target.value] || '' }))}>
          {elements.map(el => <option key={el}>{el}</option>)}
        </select>
      </Labelled>
      {num('mobile_charge', 'Mobile ion charge', -8, 8, 'Used for the conductivity, for example 1 for Li or -2 for O.')}
    </Section>

    <Section title="Defects" note="Optional. Vacancies use the most common site unless you enter a site type; the review lists them.">
      <div className="field field-wide">
        {form.defects.map((row, index) => {
          const change = (key, value) => set('defects', form.defects.map((item, i) => i === index ? { ...item, [key]: value } : item));
          return <div key={index} className="aimd-defect">
            <select aria-label="Defect type" value={row.type} onChange={event => change('type', event.target.value)}>
              <option value="vacancy">Vacancy</option><option value="interstitial">Interstitial</option></select>
            <input aria-label="Element" required maxLength={2} pattern="[A-Z][a-z]?" placeholder="Element" value={row.element}
              onChange={event => change('element', event.target.value)} />
            <input aria-label="Number of defects" type="number" required min={1} max={100} placeholder="How many" value={row.count}
              onChange={event => change('count', event.target.value)} />
            {row.type === 'vacancy' ? <input aria-label="Site type" type="number" min={0} max={99} placeholder="Site type (auto)" value={row.site_type}
              onChange={event => change('site_type', event.target.value)} /> : <small className="field-hint">Largest void</small>}
            <button type="button" className="icon-button" aria-label="Remove defect"
              onClick={() => set('defects', form.defects.filter((_, i) => i !== index))}><Icon name="trash" size={15} /></button>
          </div>;
        })}
        <div><button type="button" className="btn btn-ghost btn-sm" disabled={form.defects.length >= 6}
          onClick={() => set('defects', [...form.defects, { type: 'vacancy', element: form.mobile_element, count: 1, site_type: '' }])}>Add defect</button></div>
      </div>
    </Section>

    <Section title="Cluster resources" note={`Saved in this browser for your next ${host} job.`}>
      {input('partition', 'Partition')}
      {input('walltime', 'Wall time per segment', { placeholder: '24:00:00' }, 'Unfinished runs continue automatically in a new segment.')}
      {num('nodes', 'Nodes', 1, 16)}
      {num('ntasks', 'MPI tasks', 1, 1024)}
      {input('potcar_root', 'POTCAR library folder', { placeholder: '/path/to/potpaw_PBE' }, 'Folder on the cluster that contains Li_sv/POTCAR, O/POTCAR and so on.')}
      {input('remote_base', 'Cluster folder', {}, 'Each job gets its own folder here.')}
      <div className="field field-wide">
        <span className="field-label">POTCAR labels</span>
        <div className="triplet">{elements.map(el => <label key={el} className="mini-field"><span>{el}</span>
          <input type="text" required value={form.potcars[el] ?? el} onChange={event => set('potcars', { ...form.potcars, [el]: event.target.value.trim() })} /></label>)}</div>
      </div>
    </Section>

    <details className="aimd-advanced">
      <summary>Advanced settings</summary>
      <div className="form-grid">
        {num('encut', 'Plane-wave cutoff, ENCUT (eV)', 100, 1500)}
        {input('kpoints', 'k-point mesh', {}, 'Gamma only (1 1 1) is usual for large cells.')}
        <Labelled label="PBE+U" hint="Automatic adds U for V, Cr, Mn, Fe, Co, Ni, Mo and W in oxides and fluorides.">
          <select value={form.pbe_u} onChange={event => set('pbe_u', event.target.value)}><option value="auto">Automatic</option><option value="off">Off</option></select></Labelled>
        <Labelled label="Spin" hint="Automatic turns spin on when a magnetic element is present.">
          <select value={form.ispin} onChange={event => set('ispin', event.target.value)}>
            <option value="auto">Automatic</option><option value="1">Off (ISPIN = 1)</option><option value="2">On (ISPIN = 2)</option></select></Labelled>
        {num('defect_charge', 'Cell charge', -10, 10, '+1 removes one electron.')}
        {num('extrapolate_temperature', 'Extrapolate results to (K)', 50, 5000)}
        {input('memory', 'Memory', { required: false, placeholder: 'Cluster default' }, 'For example 128G.')}
        {input('constraint', 'Node constraint', { required: false })}
        {input('account', 'Slurm account', { required: false, placeholder: 'Your default' })}
        {input('vasp_module', 'VASP module')}
        <div className="field field-wide"><label htmlFor="aimd-setup">Extra setup commands</label>
          <textarea id="aimd-setup" rows={3} spellCheck={false} value={form.setup} placeholder="source ~/my_env/bin/activate"
            onChange={event => set('setup', event.target.value)} />
          <small className="field-hint">Run on the cluster after the VASP module loads. The job needs a <code>python</code> command with NumPy and Matplotlib.</small></div>
      </div>
    </details>

    {error && <p className="alert alert-error" role="alert"><Icon name="alert" size={16} /> {error}</p>}
    <div className="form-footer"><span />
      <button className="btn btn-primary" disabled={busy || !info}>{busy
        ? <><span className="spinner spinner-light" /> Creating…</> : <>Create job <Icon name="arrowRight" size={16} /></>}</button>
    </div>
    <JobList jobs={jobs} open={id => api('/cluster/aimd/jobs/' + id).then(setJob).catch(reportError)} />
  </form>;
}

function Section({ title, note, children }) {
  return <fieldset className="aimd-section"><legend>{title}</legend>{note && <p className="muted">{note}</p>}
    <div className="form-grid">{children}</div></fieldset>;
}

function Labelled({ label, hint, optional, children }) {
  return <label className="field"><span className="field-label">{label}{optional && <span className="optional">optional</span>}</span>
    {children}{hint && <small className="field-hint">{hint}</small>}</label>;
}

function Badge({ status }) {
  const [label, tone] = STATUS[status] || [status, 'muted'];
  return <span className={'badge badge-' + tone}>{status === 'submitting' && <span className="pulse-dot" aria-hidden="true" />}{label}</span>;
}

function JobList({ jobs, open }) {
  if (!jobs.length) return null;
  return <section><h3>Submitted jobs</h3><ul className="aimd-jobs">
    {jobs.map(job => <li key={job.id}><button type="button" className="aimd-job" onClick={() => open(job.id)}>
      <span><strong>{job.name}</strong><small>{formatDate(job.submitted || job.created)}{job.array_job_id ? ` · Slurm ${job.array_job_id}` : ''}</small></span>
      <Badge status={job.status} /></button></li>)}
  </ul></section>;
}

function JobReview({ job, setJob, cluster, setCluster, onFinished, back }) {
  const { reportError } = useWorkspace();
  const toast = useToast();
  const [file, setFile] = useState('INCAR');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const { summary } = job;
  const { resources } = summary;
  const sendable = ['draft', 'failed'].includes(job.status);

  useInterval(async () => {
    try {
      const next = await api('/cluster/aimd/jobs/' + job.id);
      setJob(current => current?.id === next.id ? next : current);
      if (next.status === 'submitting') return;
      onFinished();
      if (next.status === 'submitted') toast(`${next.name} submitted as Slurm job ${next.array_job_id}.`, { tone: 'success' });
    } catch (err) { if (err.status === 401) reportError(err); }
  }, job.status === 'submitting' ? 1500 : null);

  async function submit() {
    setBusy(true); setError('');
    try { setJob(await api(`/cluster/aimd/jobs/${job.id}/submit`, {})); }
    catch (err) {
      if (err.status === 401) reportError(err);
      else { setError(err.message); api('/cluster').then(({ defaults, ...state }) => setCluster(state)).catch(() => {}); }
    } finally { setBusy(false); }
  }

  const facts = [
    ['Structure', `${summary.formula}, about ${summary.atoms} atoms`],
    ['Temperatures', summary.temperatures.join(', ') + ' K'],
    ['Length', `${summary.steps} steps (${summary.picoseconds} ps) each`],
    ['Mobile ion', summary.mobile],
    ['Slurm', `${summary.temperatures.length} × ${resources.ntasks} tasks on ${resources.nodes} node(s), ${resources.partition}, ${resources.walltime}`],
    ['POTCARs', `${summary.potcars.join(', ')} from ${summary.potcar_root}`],
    ['Cluster folder', job.remote_dir || `${job.remote_base}/${job.id}`],
    ...(job.array_job_id ? [['Slurm job IDs', `AIMD ${job.array_job_id}, analysis ${job.analysis_job_id}`]] : []),
  ];

  return <div className="stack">
    <div className="aimd-review-head"><div><h3>{job.name}</h3><Badge status={job.status} /></div>
      <div className="form-actions">
        <button className="btn btn-ghost btn-sm" onClick={back} disabled={job.status === 'submitting'}>{sendable ? 'Edit settings' : 'Back to the form'}</button>
        <a className="btn btn-ghost btn-sm" href={`/api/cluster/aimd/jobs/${job.id}/archive`}><Icon name="download" size={14} /> Download job files</a>
      </div></div>
    {job.status === 'submitting' && <p className="alert alert-info" role="status"><span className="spinner" /> {job.message}</p>}
    {job.status === 'submitted' && <p className="alert alert-success"><Icon name="check" size={16} /> Slurm accepted the job. Follow it on the cluster with squeue -j {job.array_job_id}.</p>}
    {['failed', 'unknown'].includes(job.status) && <p className={'alert alert-' + (job.status === 'failed' ? 'error' : 'warning')} role="alert"><Icon name="alert" size={16} /> {job.message}</p>}
    <dl className="kv">{facts.map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}</dl>
    {summary.warnings.length > 0 && <div className="alert alert-warning"><Icon name="alert" size={16} />
      <ul>{summary.warnings.map(text => <li key={text}>{text}</li>)}</ul></div>}
    {summary.sites.map((table, index) => <div key={index}><strong>{table.defect}</strong>
      <ul className="aimd-sites">{table.sites.map(site => <li key={site.site_type}>Site type {site.site_type}: {site.label}
        {site.site_type === table.chosen && <span className="badge badge-info">used</span>}</li>)}</ul></div>)}

    <div>
      <div className="segmented small" role="tablist" aria-label="Job files">
        {[...Object.keys(summary.preview), ...(job.log ? ['Submission log'] : [])].map(name => <button key={name} type="button" role="tab"
          aria-selected={file === name} aria-checked={file === name} onClick={() => setFile(name)}>{name}</button>)}</div>
      <pre className="log aimd-file">{file === 'Submission log' ? job.log : summary.preview[file]}</pre>
      {file === 'INCAR' && <small className="field-hint">Preview for {summary.temperatures[0]} K. The cluster writes the final INCAR for each temperature from the actual supercell.</small>}
    </div>

    {sendable && cluster && <section className="card inset stack">
      {cluster.connected ? <div className="aimd-review-head">
        <p>Connected to <strong>{cluster.host}</strong> as {cluster.username}.</p>
        <div className="form-actions">
          <button className="btn btn-ghost btn-sm" onClick={() => api('/cluster/disconnect', {}).then(setCluster).catch(reportError)}>Disconnect</button>
          <button className="btn btn-primary" onClick={submit} disabled={busy}><Icon name="send" size={16} /> {job.status === 'failed' ? 'Try again' : 'Submit to cluster'}</button>
        </div></div>
        : <ConnectForm host={cluster.host} onConnected={setCluster} />}
      {error && <p className="alert alert-error" role="alert"><Icon name="alert" size={16} /> {error}</p>}
    </section>}
  </div>;
}

function ConnectForm({ host, onConnected }) {
  const { reportError } = useWorkspace();
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [code, setCode] = useState('');
  const [prompt, setPrompt] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  async function connect(event) {
    event.preventDefault();
    setBusy(true); setError('');
    try { onConnected(await api('/cluster/connect', { username: username.trim(), password, code })); }
    catch (err) {
      if (err.status === 401) reportError(err);
      setError(err.message); setCode('');
      if (err.prompt) setPrompt(err.prompt); else setPassword('');
    } finally { setBusy(false); }
  }

  return <form className="stack" onSubmit={connect}>
    <div><h3>Connect to {host}</h3>
      <p className="muted">Use your cluster login. Your password opens this connection only and is not saved. It closes when you sign out or after 30 idle minutes.</p></div>
    <div className="form-grid">
      <Labelled label="Username"><input type="text" required autoComplete="username" spellCheck={false} value={username} onChange={event => setUsername(event.target.value)} /></Labelled>
      <Labelled label="Password"><input type="password" required autoComplete="current-password" value={password} onChange={event => setPassword(event.target.value)} /></Labelled>
      {prompt && <Labelled label="Second step" hint={prompt}><input type="text" required autoComplete="one-time-code" value={code} onChange={event => setCode(event.target.value)} /></Labelled>}
    </div>
    {error && <p className="alert alert-error" role="alert"><Icon name="alert" size={16} /> {error}</p>}
    <div><button className="btn btn-primary" disabled={busy}>{busy ? <><span className="spinner spinner-light" /> Connecting…</> : 'Connect'}</button></div>
  </form>;
}
