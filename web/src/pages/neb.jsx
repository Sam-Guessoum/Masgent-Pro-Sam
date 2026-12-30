import React, { useCallback, useEffect, useRef, useState } from 'react';
import { api, encodeFile } from '../api.js';
import { useWorkspace } from '../context.js';
import { Labelled } from '../cluster.jsx';
import { DropZone, Icon } from '../ui.jsx';
import { JobList, JobReview, Section, WorkflowVersion, jobPath, withoutOldSetup } from './clusterjob.jsx';

const SAVED_KEY = 'masgent-neb-cluster';
const AIMD_KEY = 'masgent-aimd-cluster';
const CLUSTER_FIELDS = ['partition', 'walltime', 'neb_partition', 'neb_walltime', 'nodes', 'ntasks', 'memory', 'constraint',
  'account', 'vasp_module', 'potcar_root', 'remote_base', 'setup', 'mace_python'];
const SHARED = ['potcar_root', 'setup', 'account', 'vasp_module'];  // also filled in from the AIMD page
const start = {
  name: '', images: 5, charge_state: 0, kpoint_kppa: 3000, encut: 520, temperature_start: 300, temperature_stop: 1500,
  auto_transport: true, potcars: {}, potcar_root: '', remote_base: '~/masgent_neb', setup: '', mace_python: '',
};
const EXAMPLE = { initial: 'NEB initial image (La-Ni-O)', final: 'NEB final image (La-Ni-O)' };

function saved() {
  const read = key => { try { return JSON.parse(localStorage.getItem(key)) || {}; } catch { return {}; } };
  const aimd = read(AIMD_KEY);
  return withoutOldSetup({ ...Object.fromEntries(SHARED.filter(key => aimd[key]).map(key => [key, aimd[key]])), ...read(SAVED_KEY) });
}

/** One structure for the NEB: an example or explorer material, or an uploaded file. */
function StructurePicker({ id, label, hint, options, value, onChange, optional }) {
  return <div className="field field-wide">
    <span className="field-label"><label htmlFor={id}>{label}</label>{optional && <span className="optional">optional</span>}</span>
    <div className="picker">
      <select id={id} value={value.upload ? '' : value.name} disabled={Boolean(value.upload)} onChange={event => onChange({ name: event.target.value, upload: null })}>
        {value.upload && <option value="">Using uploaded file</option>}
        {optional && <option value="">None</option>}
        {options.map(option => <option key={option} value={option}>{option.includes(':') ? `${option.slice(option.indexOf(':') + 1)} (from explorer)` : option}</option>)}
      </select>
      <DropZone accept=".cif,.vasp,.poscar,.contcar,POSCAR,CONTCAR" file={value.upload} onFile={upload => onChange({ ...value, upload })} label="Upload POSCAR or CIF" />
    </div>
    {hint && <small className="field-hint">{hint}</small>}
  </div>;
}

/** Build a CI-NEB job (endpoint relaxations, band, then frequencies and transport), review it and submit it. */
export function NebPanel() {
  const { catalog, material, reportError } = useWorkspace();
  const examples = catalog.examples;
  const [cluster, setCluster] = useState(null);
  const [workflow, setWorkflow] = useState(null);
  const [initial, setInitial] = useState({ name: examples.includes(EXAMPLE.initial) ? EXAMPLE.initial : material || examples[0] || '', upload: null });
  const [final, setFinal] = useState({ name: examples.includes(EXAMPLE.final) ? EXAMPLE.final : material || examples[0] || '', upload: null });
  const [bulk, setBulk] = useState({ name: '', upload: null });
  const [info, setInfo] = useState(null);
  const [checking, setChecking] = useState(false);
  const [form, setForm] = useState(start);
  const [job, setJob] = useState(null);
  const [jobs, setJobs] = useState([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [structureError, setStructureError] = useState('');
  const sources = useRef({});
  const set = (name, value) => setForm(current => ({ ...current, [name]: value }));

  const loadJobs = useCallback(() => api('/cluster/neb/jobs').then(data => setJobs(data.items)).catch(reportError), [reportError]);
  useEffect(() => {
    api('/cluster/neb').then(({ defaults, workflow: version, ...state }) => {
      setCluster(state); setWorkflow(version);
      setForm(current => ({ ...current, ...defaults, ...saved() }));
    }).catch(reportError);
    loadJobs();
  }, [loadJobs, reportError]);

  useEffect(() => {
    let current = true;
    setInfo(null); setStructureError(''); setChecking(true);
    (async () => {
      try {
        const encode = async value => value.upload ? { filename: value.upload.name, upload: await encodeFile(value.upload) } : value.name;
        sources.current = { initial: await encode(initial), final: await encode(final), bulk: bulk.upload || bulk.name ? await encode(bulk) : null };
        const next = await api('/cluster/neb/inspect', sources.current);
        if (!current) return;
        setInfo(next);
        setForm(previous => ({ ...previous, name: previous.name && !previous.name.endsWith(' NEB') ? previous.name : `${next.formula} NEB`,
          potcars: Object.fromEntries(next.elements.map(el => [el, previous.potcars[el] ?? next.potcars[el] ?? el])) }));
      } catch (err) {
        if (!current) return;
        if (err.status === 401) reportError(err); else setStructureError(err.message);
      } finally { if (current) setChecking(false); }
    })();
    return () => { current = false; };
  }, [initial, final, bulk, reportError]);

  async function create(event) {
    event.preventDefault();
    setBusy(true); setError('');
    const int = value => value === '' ? null : Number(value);
    try {
      const numbers = Object.fromEntries(['images', 'charge_state', 'kpoint_kppa', 'encut', 'temperature_start', 'temperature_stop',
        'nodes', 'ntasks'].map(key => [key, int(form[key])]));
      const created = await api('/cluster/neb/jobs', { ...form, ...numbers, ...sources.current,
        potcars: Object.fromEntries((info?.elements || []).map(el => [el, form.potcars[el] ?? el])) });
      try { localStorage.setItem(SAVED_KEY, JSON.stringify(Object.fromEntries(CLUSTER_FIELDS.map(key => [key, form[key]])))); } catch { /* storage unavailable */ }
      setJob(created);
      window.scrollTo({ top: 0 });
    } catch (err) {
      if (err.status === 401) reportError(err); else setError(err.message);
    } finally { setBusy(false); }
  }

  const host = cluster?.host || 'the cluster';
  if (job) return <JobReview job={job} setJob={setJob} cluster={cluster} setCluster={setCluster} onFinished={loadJobs} back={() => setJob(null)} />;
  if (!cluster) return <div className="skeleton-group"><div className="skeleton" /><div className="skeleton" /></div>;

  const input = (name, label, props = {}, hint) => <Labelled label={label} hint={hint} optional={props.required === false}>
    <input type="text" required value={form[name]} onChange={event => set(name, event.target.value)} {...props} /></Labelled>;
  const num = (name, label, min, max, hint, step = 1) => input(name, label, { type: 'number', min, max, step }, hint);
  const options = material ? [material, ...examples.filter(name => name !== material)] : examples;
  const check = info?.check;
  const images = Number(form.images) || 1;
  const tasksOk = Number(form.ntasks) % images === 0;

  return <form className="tool-form" onSubmit={create}>
    <p className="muted">Finds the migration barrier between two endpoints with VTST CI-NEB, then the hop rate, diffusion coefficient and conductivity from
      harmonic transition-state theory. Create the job and review its files; nothing is sent to {host} until you choose Submit.</p>
    <WorkflowVersion workflow={workflow} />

    <Section title="Endpoints" note="Both endpoints are relaxed in their fixed cell first, so they need not be relaxed already. They must share the cell and list the atoms in the same order.">
      <StructurePicker id="neb-initial" label="Initial structure" options={options} value={initial} onChange={setInitial} />
      <StructurePicker id="neb-final" label="Final structure" options={options} value={final} onChange={setFinal}
        hint="The same cell with the migrating atom (or atoms) on the target site." />
      <StructurePicker id="neb-bulk" label="Perfect cell" optional options={options} value={bulk} onChange={setBulk}
        hint="The cell without the defect. Needed for vacancy diffusion in a pure metal or alloy; for a compound it makes the analysis more precise." />
      {checking && <p className="muted field-wide" role="status"><span className="spinner" /> Checking the endpoints…</p>}
      {structureError && <p className="alert alert-error field-wide" role="alert"><Icon name="alert" size={16} /> {structureError}</p>}
      {info && <div className="field field-wide">
        <small className="field-hint">{info.formula} · {info.sites} atoms · {Object.entries(info.counts).map(([el, n]) => `${el} ${n}`).join(', ')}</small>
        {check?.errors?.length > 0 && <p className="alert alert-error" role="alert"><Icon name="alert" size={16} /> {check.errors.join(' ')}</p>}
        {[...(check?.warnings || []), ...(check?.notes || [])].map(text => <p key={text} className="alert alert-warning"><Icon name="alert" size={16} /> {text}</p>)}
        {check?.largest_displacements?.length > 0 && <details className="aimd-advanced"><summary>Largest atom moves between the endpoints</summary>
          <table className="calculation-table"><thead><tr><th scope="col">Atom</th><th scope="col">Element</th><th scope="col">Move (Å)</th></tr></thead>
            <tbody>{check.largest_displacements.slice(0, 6).map(row => <tr key={row.index}><td>{row.index}</td><td>{row.element}</td><td>{row.angstrom.toFixed(3)}</td></tr>)}</tbody>
          </table><small className="field-hint">A very large move usually means the two files list the atoms in a different order.</small></details>}
      </div>}
      {input('name', 'Job name', { maxLength: 60 })}
    </Section>

    <Section title="NEB">
      {num('images', 'Intermediate images', 1, 16, 'Five is usual. Each image is one VASP run inside the NEB job.')}
      {num('charge_state', 'Cell charge', -10, 10, '0 unless fixed-valence dopants outside the cell compensate the defect, for example +2 for an oxygen vacancy.')}
      <Labelled label="Frequencies and transport" hint="After the NEB converges: HTST frequencies at the initial state and saddle, then rates, D and σ.">
        <select value={form.auto_transport ? 'auto' : 'manual'} onChange={event => set('auto_transport', event.target.value === 'auto')}>
          <option value="auto">Start automatically</option><option value="manual">I will start them from the job page</option></select></Labelled>
      {num('temperature_start', 'Lowest temperature (K)', 50, 5000)}
      {num('temperature_stop', 'Highest temperature (K)', 50, 5000)}
    </Section>

    <Section title="Cluster resources" note={`Saved in this browser for your next ${host} NEB job.`}>
      {input('partition', 'Endpoint partition', {}, 'Also used for the dense-k single points.')}
      {input('walltime', 'Endpoint wall time', { placeholder: '24:00:00' })}
      {input('neb_partition', 'NEB partition', {}, 'Also used for the frequency jobs.')}
      {input('neb_walltime', 'NEB wall time', { placeholder: '168:00:00' })}
      {num('nodes', 'Nodes', 1, 64)}
      <Labelled label="MPI tasks" hint={tasksOk ? `A multiple of the ${images} images, so each image gets ${Number(form.ntasks) / images} tasks.` : null}>
        <input type="number" required min={1} max={4096} value={form.ntasks} onChange={event => set('ntasks', event.target.value)} aria-invalid={!tasksOk} />
        {!tasksOk && <small className="field-error">Use a multiple of {images}: VASP splits the tasks evenly over the images.</small>}</Labelled>
      {input('potcar_root', 'POTCAR library folder', { required: false, placeholder: 'Found automatically' }, 'Leave empty and Masgent finds your PBE library in your home and scratch folders on the cluster.')}
      {input('remote_base', 'Cluster folder', {}, 'Each job gets its own folder here.')}
      {info && <div className="field field-wide">
        <span className="field-label">POTCAR labels</span>
        <div className="triplet">{info.elements.map(el => <label key={el} className="mini-field"><span>{el}</span>
          <input type="text" required value={form.potcars[el] ?? el} onChange={event => set('potcars', { ...form.potcars, [el]: event.target.value.trim() })} /></label>)}</div>
      </div>}
    </Section>

    <details className="aimd-advanced">
      <summary>Advanced settings</summary>
      <div className="form-grid">
        {num('encut', 'Plane-wave cutoff, ENCUT (eV)', 100, 1500, 'Used by every stage.')}
        {num('kpoint_kppa', 'k-points per reciprocal atom', 10, 200000, 'For the endpoints, the NEB and the frequencies. 3000 is the workflow default.')}
        {input('memory', 'Memory per job', { required: false, placeholder: 'Cluster default' }, 'For example 128G.')}
        {input('constraint', 'Node constraint', { required: false })}
        {input('account', 'Slurm account', { required: false, placeholder: 'Your default' })}
        {input('vasp_module', 'VASP module', {}, 'It must provide a VTST build of VASP for the NEB.')}
        {(bulk.name || bulk.upload) && info?.metal && input('mace_python', 'MACE Python on the cluster', { required: false, placeholder: '/path/to/venv_mace/bin/python' },
          'For the vacancy formation entropy. Without it the entropy is set to 0, which lowers D* by a factor of exp(S_f/k_B), about 12 for Al.')}
        <div className="field field-wide"><span className="field-label"><label htmlFor="neb-setup">Extra setup commands</label><span className="optional">optional</span></span>
          <textarea id="neb-setup" rows={2} spellCheck={false} value={form.setup} placeholder="Not needed"
            onChange={event => set('setup', event.target.value)} />
          <small className="field-hint">Masgent sets up Python on the cluster by itself (NumPy, SciPy, Matplotlib, spglib, ASE and pymatgen, in ~/.masgent/env). Leave this empty unless your site needs something unusual.</small></div>
      </div>
    </details>

    {error && <p className="alert alert-error" role="alert"><Icon name="alert" size={16} /> {error}</p>}
    <div className="form-footer"><span />
      <button className="btn btn-primary" disabled={busy || !info || checking || check?.valid === false || !tasksOk}>{busy
        ? <><span className="spinner spinner-light" /> Creating…</> : <>Create job <Icon name="arrowRight" size={16} /></>}</button>
    </div>
    <JobList jobs={jobs} open={id => api(jobPath({ id })).then(setJob).catch(reportError)} />
  </form>;
}
