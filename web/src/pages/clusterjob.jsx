import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { api } from '../api.js';
import { ConnectForm, JobBadge, JobProgress, useClusterQueue } from '../cluster.jsx';
import { useWorkspace } from '../context.js';
import { Icon, Modal, formatBytes, formatDate, useInterval, useToast } from '../ui.jsx';

/** Pieces shared by the AIMD and NEB pages and the job queue: reviewing, submitting and following one cluster job. */

export const jobPath = (job, action = '') => `/cluster/jobs/${encodeURIComponent(job.id)}${action}`;
const slurmIds = job => job.slurm_ids?.length ? job.slurm_ids : [job.array_job_id, job.analysis_job_id].filter(Boolean);
export const wasSubmitted = job => slurmIds(job).length > 0;
export const canDelete = job => ['draft', 'failed'].includes(job.status) && !wasSubmitted(job);
const canCancel = job => ['submitted', 'unknown'].includes(job.status) && job.live?.state !== 'finished';
const IMAGE = /\.(png|jpe?g|gif|svg|webp)$/i;

/** Which Q_Infinite commit new jobs are built from, and why it may be out of date. */
export function WorkflowVersion({ workflow }) {
  if (!workflow) return null;
  if (workflow.source === 'local') return <p className="field-hint">Q_Infinite code from the local folder {workflow.folder}. It is not updated automatically.</p>;
  return <>
    {workflow.commit && <p className="field-hint">Jobs use Q_Infinite {workflow.short} ({workflow.branch}, {formatDate(workflow.date)}): {workflow.subject}</p>}
    {workflow.error && <p className={'alert alert-' + (workflow.commit ? 'warning' : 'error')} role="alert"><Icon name="alert" size={16} />
      {workflow.commit ? 'Could not check for Q_Infinite updates, so new jobs use the version above. ' : 'The Q_Infinite workflow code is not available, so jobs cannot be created. '}
      {workflow.error}</p>}
  </>;
}

/** Saved settings without the Python set-up lines that were typed before Masgent did it by itself. */
export function withoutOldSetup(saved) {
  if (typeof saved.setup !== 'string') return saved;
  const kept = saved.setup.split('\n').filter(line => !/masgent_env|import numpy, matplotlib, spglib/.test(line));
  return { ...saved, setup: kept.join('\n').trim() };
}

/** The Python environment, POTCAR libraries and VASP modules Masgent found on the cluster for this job. */
function ClusterEnvironment({ job, host }) {
  const { reportError } = useWorkspace();
  const [env, setEnv] = useState(null);
  const [polls, setPolls] = useState(0);
  const load = useCallback(() => api('/cluster/environment').then(setEnv).catch(err => { if (err.status === 401) reportError(err); }), [reportError]);
  useEffect(() => { load(); }, [load]);
  const waiting = !env || env.state === 'running' || (env.state === 'unknown' && polls < 15);
  useInterval(() => { setPolls(count => count + 1); load(); }, waiting ? 4000 : null);
  const { summary } = job;
  if (!env || env.state === 'disconnected') return null;
  if (env.state === 'unknown' && !waiting) return <p className="muted">Could not read the set-up state on {host}. The job sets up Python itself when it is submitted.</p>;
  if (env.state === 'running' || env.state === 'unknown') return <p className="muted" role="status"><span className="spinner" /> {env.state === 'running'
    ? `Setting up Python on ${host} for Masgent jobs. The first time takes a few minutes; you can submit now and the job waits for it.`
    : `Checking the Python environment on ${host}…`}</p>;
  const modules = env.vasp_modules || [];
  const roots = env.potcar_roots || [];
  return <div className="stack">
    {env.state === 'ready' ? <p className="alert alert-success"><Icon name="check" size={16} /> {host} is ready: {env.python} with {env.packages.join(', ')}.</p>
      : <div className="alert alert-error" role="alert"><Icon name="alert" size={16} /><div>Masgent could not set up Python on {host}. Submitting tries again.
        {env.message && <pre className="log">{env.message}</pre>}</div></div>}
    {!summary.potcar_root && (roots.length
      ? <p className="field-hint">PBE POTCAR libraries found: {roots.join(', ')}. The job uses the first that has {summary.potcars.join(', ')}.</p>
      : <p className="alert alert-warning" role="alert"><Icon name="alert" size={16} /> No PBE POTCAR library was found in your home or scratch folders on {host}. Go back to the form and enter its folder.</p>)}
    {summary.vasp_module && modules.length > 0 && !modules.includes(summary.vasp_module) && <p className="alert alert-warning" role="alert"><Icon name="alert" size={16} />
      The VASP module {summary.vasp_module} is not listed on {host}. Modules there: {modules.join(', ')}.</p>}
  </div>;
}

export function Section({ title, note, children }) {
  return <fieldset className="aimd-section"><legend>{title}</legend>{note && <p className="muted">{note}</p>}
    <div className="form-grid">{children}</div></fieldset>;
}

export function JobList({ jobs, open }) {
  if (!jobs.length) return null;
  return <section><div className="section-head"><h3>Submitted jobs</h3><a className="btn btn-ghost btn-sm" href="#/jobs"><Icon name="clock" size={14} /> View job queue</a></div><ul className="aimd-jobs">
    {jobs.map(job => <li key={job.id}><button type="button" className="aimd-job" onClick={() => open(job.id)}>
      <span><strong>{job.name}</strong><small>{formatDate(job.submitted || job.created)}{wasSubmitted(job) ? ` · Slurm ${slurmIds(job)[0]}` : ''}</small></span>
      <JobBadge job={job} /></button></li>)}
  </ul></section>;
}

function aimdFacts(job) {
  const { summary } = job;
  const { resources } = summary;
  return [
    ['Structure', `${summary.formula}, about ${summary.atoms} atoms`],
    ['Temperatures', summary.temperatures.join(', ') + ' K'],
    ['Length', `${summary.steps} steps (${summary.picoseconds} ps) each`],
    ['Mobile ion', summary.mobile],
    ['Slurm', `${summary.temperatures.length} × ${resources.ntasks} tasks on ${resources.nodes} node(s), ${resources.partition}, ${resources.walltime}`],
    ...(job.array_job_id ? [['Slurm job IDs', `AIMD ${job.array_job_id}, analysis ${job.analysis_job_id}`]] : []),
  ];
}

function nebFacts(job) {
  const { summary } = job;
  const { resources } = summary;
  const top = summary.displacements?.[0];
  const ids = [['Initial', job.initial_job_id], ['Final', job.final_job_id], ['NEB', job.neb_job_id]].filter(([, id]) => id);
  return [
    ['Path', `${summary.formula}, ${summary.atoms} atoms, ${summary.images} images${summary.bulk ? ', with the perfect cell' : ''}`],
    ...(top ? [['Largest move', `${top.element} atom ${top.index}, ${top.angstrom.toFixed(2)} Å`]] : []),
    ['Settings', `ENCUT ${summary.encut} eV, ${summary.kpoint_kppa} k-points per reciprocal atom, cell charge ${summary.charge_state}`],
    ['Transport', `${summary.auto_transport ? 'Starts by itself after the NEB' : 'Started by hand after the NEB'}, ${summary.temperature_range.join('–')} K`],
    ['Slurm', `${resources.ntasks} tasks on ${resources.nodes} node(s). Endpoints: ${resources.endpoint.partition}, ${resources.endpoint.walltime}. NEB: ${resources.neb.partition}, ${resources.neb.walltime}`],
    ...(ids.length ? [['Slurm job IDs', ids.map(([label, id]) => `${label} ${id}`).join(', ')]] : []),
  ];
}

function PairedJob({job}) {
  const [s,set]=useState({}), [error,warn]=useState(''), [busy,wait]=useState(false);
  const key=React.useRef(null), previous=React.useRef(null);
  const refresh=()=>api('/turing/results').then(set).catch(e=>warn(e.message));
  useEffect(()=>{refresh();const timer=setInterval(refresh,6000);return ()=>clearInterval(timer)},[]);
  const kind=job.workflow||'aimd', ready=s.native&&s.online&&s.worker==='ready', mine=s.kind===kind&&s.run;
  async function send(action){
    const switching=['preflight','attach'].includes(action);
    if(switching&&s.run&&!window.confirm('Switch from '+s.run+'? Save the ID and download any temporary files first. Running jobs continue.'))return;
    if(action==='start'&&!window.confirm('Submit reviewed run '+s.run+' to Slurm using your paired Turing account?'))return;
    wait(true);warn('');
    try{
      if(action==='pair'){await api('/turing/link',{key:key.current.value.trim()});if(key.current)key.current.value=''}
      else if(action==='preflight')await api('/worker-draft',{id:job.id,replace:!!s.names?.length});
      else await api('/material-action',{kind,action,run:s.run,approve:true,replace:!!s.names?.length,id:previous.current.value.trim()});
      await refresh();
    }catch(e){warn(e.message)}finally{wait(false)}
  }
  const btn=(a,title,enabled=ready)=><button type="button" className="btn" disabled={busy||!enabled} onClick={()=>send(a)}>{title}</button>;
  return <section className="card inset stack"><h3>Turing · paired worker</h3>
    <p>Use your own WPI worker and allocation. The worker uses its installed workflow, VASP module, potential library and private run folder. Custom shell commands, accounts, MACE paths and SSH folder settings are excluded.</p>
    {!s.active?<><label>Materials pairing key <input type="password" autoComplete="off" ref={key}/></label>{btn('pair','Pair my worker',true)}</>:
      <p>{s.native?(s.online?s.worker:'Waiting for heartbeat'):'Waiting for a worker with AIMD and NEB support'} · {Math.ceil(s.remaining/60)} min left</p>}
    {s.active&&<><p>Keep your run ID to reopen results with a new worker on the same account. Use only one submission method per draft.</p>
      {s.run&&<p>Active {s.kind} run · <code>{s.run}</code></p>}
      <div className="presets">{btn('preflight','Check draft on Turing')}<input ref={previous} placeholder="Previous run ID" aria-label="Previous run ID"/>{btn('attach','Reopen run')}</div>
      {mine&&<><strong>{s.draft===job.id?'Current draft':'Separate run · actions below apply to the displayed run ID'}</strong>
      <pre style={{whiteSpace:'pre-wrap',overflowWrap:'anywhere'}}>{s.report||'Waiting for worker…'}</pre>
      <div className="presets">{s.checked&&!s.started&&s.draft===job.id&&btn('start','Submit reviewed run')}{btn('status','Check progress')}{btn('collect','Retrieve results')}</div>
      {(s.names||[]).map(n=><a key={n} href={'./api/turing/results?name='+encodeURIComponent(n)} download={n}>Download {n}</a>)}
      <a href="#/results">View returned files in Results library</a></>}</>}
    {error&&<p role="alert">{error}</p>}
  </section>
}

export function JobReview({ job, setJob, cluster, setCluster, onFinished, back, backLabel, onDeleted }) {
  const { reportError } = useWorkspace();
  const toast = useToast();
  const { summary } = job;
  const neb = job.workflow === 'neb';
  const [file, setFile] = useState(Object.keys(summary.preview)[0]);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState('');
  const sendable = ['draft', 'failed'].includes(job.status);
  const followed = wasSubmitted(job);
  const { queue, refresh } = useClusterQueue(followed);
  const tracked = { ...job, ...(queue?.items.find(item => item.id === job.id) || {}) };
  const connected = Boolean(queue?.connected ?? cluster?.connected);

  useInterval(async () => {
    try {
      const next = await api(jobPath(job));
      setJob(current => current?.id === next.id ? next : current);
      if (next.status === 'submitting') return;
      onFinished();
      if (next.status === 'submitted') toast(`${next.name} submitted to Slurm (${slurmIds(next).join(', ')}).`, { tone: 'success' });
    } catch (err) { if (err.status === 401) reportError(err); }
  }, job.status === 'submitting' ? 1500 : null);

  async function act(name, path, confirmText) {
    if (confirmText && !window.confirm(confirmText)) return;
    setBusy(name); setError('');
    try {
      const result = await api(jobPath(job, path), {});
      if (name === 'delete') {
        toast(result.note ? `${job.name} deleted. ${result.note}` : `${job.name} deleted.`, { tone: result.note ? 'warning' : 'success' });
        onFinished(); (onDeleted || back)();
        return;
      }
      setJob(result);
      if (name === 'cancel') toast(`${job.name} cancelled.`, { tone: 'success' });
      if (name === 'transport') toast('The frequency and transport stage was submitted.', { tone: 'success' });
      onFinished(); refresh();
    } catch (err) {
      if (err.status === 401) reportError(err);
      else { setError(err.message); api('/cluster').then(({ defaults, workflow, ...state }) => setCluster(state)).catch(() => {}); }
    } finally { setBusy(''); }
  }

  const facts = [
    ...(neb ? nebFacts(job) : aimdFacts(job)),
    ['POTCARs', `${summary.potcars.join(', ')} from ${summary.potcar_root || 'the PBE library found on the cluster when the job is submitted'}`],
    ['Cluster folder', job.remote_dir || `${job.remote_base}/${job.id}`],
    ...(summary.q_infinite?.commit ? [['Q_Infinite', `${summary.q_infinite.short}, ${summary.q_infinite.subject}`]] : []),
  ];
  const live = tracked.live;
  const transportReady = neb && live?.stages && live.state === 'paused';
  const cancellable = canCancel(tracked) && tracked.status !== 'cancelled';
  const working = Boolean(busy) || job.status === 'submitting';

  return <div className="stack">
    <div className="aimd-review-head"><div><h3>{job.name}</h3><JobBadge job={tracked} /></div>
      <div className="form-actions">
        <button className="btn btn-ghost btn-sm" onClick={back} disabled={job.status === 'submitting'}>{backLabel || (sendable ? 'Edit settings' : 'Back to the form')}</button>
        {followed && !backLabel && <a className="btn btn-ghost btn-sm" href="#/jobs"><Icon name="clock" size={14} /> View job queue</a>}
        <a className="btn btn-ghost btn-sm" href={'/api' + jobPath(job, '/archive')}><Icon name="download" size={14} /> Download job files</a>
        {canDelete(job) && <button className="btn btn-ghost btn-sm btn-danger-text" disabled={working}
          onClick={() => act('delete', '/delete', `Delete “${job.name}”? It was never submitted.${job.remote_dir ? ' Its uploaded folder on the cluster is removed too while you are connected.' : ''}`)}>
          {busy === 'delete' ? <span className="spinner" /> : <Icon name="trash" size={14} />} Delete</button>}
      </div></div>
    {job.status === 'submitting' && <p className="alert alert-info" role="status"><span className="spinner" /> {job.message}</p>}
    {job.status === 'submitted' && !live && <p className="alert alert-success"><Icon name="check" size={16} /> Slurm accepted the job ({slurmIds(job).join(', ')}).</p>}
    {['failed', 'unknown', 'cancelled'].includes(job.status) && job.message && <p className={'alert alert-' + ({ failed: 'error', unknown: 'warning', cancelled: 'info' }[job.status])} role="alert">
      <Icon name={job.status === 'cancelled' ? 'info' : 'alert'} size={16} /> {job.message}</p>}
    {followed && queue?.error && <p className="alert alert-warning" role="alert"><Icon name="alert" size={16} /> {queue.error}</p>}
    {live ? <JobProgress live={live} cancelled={job.status === 'cancelled'} /> : followed && (queue
      ? queue.connected && !queue.error && <p className="muted">Progress is shown for jobs submitted with the connected account.</p>
      : <p className="muted" role="status"><span className="spinner" /> Reading the Slurm queue…</p>)}
    {(cancellable || transportReady) && <div className="form-actions job-actions">
      {transportReady && <button className="btn btn-primary btn-sm" disabled={working || !connected} onClick={() => act('transport', '/transport')}>
        {busy === 'transport' ? <span className="spinner spinner-light" /> : <Icon name="play" size={14} />} Start frequency and transport stage</button>}
      {cancellable && <button className="btn btn-danger btn-sm" disabled={working || !connected}
        onClick={() => act('cancel', '/cancel', `Cancel every Slurm job of “${job.name}”? Running calculations stop now and cannot be resumed from Masgent.`)}>
        {busy === 'cancel' ? <span className="spinner spinner-light" /> : <Icon name="stop" size={14} />} Kill job</button>}
      {!connected && <small className="muted">Connect below to {transportReady ? 'start the next stage' : 'kill the job'}.</small>}
    </div>}
    {error && <p className="alert alert-error" role="alert"><Icon name="alert" size={16} /> {error}</p>}
    {followed && queue && !queue.connected && tracked.status !== 'cancelled' && <section className="card inset">
      <ConnectForm host={queue.host} onConnected={state => { setCluster(state); refresh(); }} /></section>}
    <dl className="kv">{facts.map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}</dl>
    {summary.warnings.length > 0 && <div className="alert alert-warning"><Icon name="alert" size={16} />
      <ul>{summary.warnings.map(text => <li key={text}>{text}</li>)}</ul></div>}
    {(summary.sites || []).map((table, index) => <div key={index}><strong>{table.defect}</strong>
      <ul className="aimd-sites">{table.sites.map(site => <li key={site.site_type}>Site type {site.site_type}: {site.label}
        {site.site_type === table.chosen && <span className="badge badge-info">used</span>}</li>)}</ul></div>)}

    {job.remote_dir && !['draft', 'submitting'].includes(job.status) && <JobFiles job={job} connected={connected} />}

    <div>
      <h3 className="files-title">Input files</h3>
      <div className="segmented small" role="tablist" aria-label="Job files">
        {[...Object.keys(summary.preview), ...(job.log ? ['Submission log'] : [])].map(name => <button key={name} type="button" role="tab"
          aria-selected={file === name} aria-checked={file === name} onClick={() => setFile(name)}>{name}</button>)}</div>
      <pre className="log aimd-file">{file === 'Submission log' ? job.log : summary.preview[file]}</pre>
      {file === 'INCAR' && !neb && <small className="field-hint">Preview for {summary.temperatures[0]} K. The cluster writes the final INCAR for each temperature from the actual supercell.</small>}
      {file?.startsWith('INCAR') && neb && <small className="field-hint">Preview. KPAR and NCORE are chosen on the cluster from the k-point mesh and the task count{summary.charge_state ? ', and NELECT is added there from the POTCAR' : ''}.</small>}
    </div>

    {job.status === "draft" && <PairedJob key={job.id} job={job} />}
    {sendable && cluster && <section className="card inset stack">
      {cluster.connected ? <div className="aimd-review-head">
        <p>Connected to <strong>{cluster.host}</strong> as {cluster.username}.</p>
        <div className="form-actions">
          <button className="btn btn-ghost btn-sm" onClick={() => api('/cluster/disconnect', {}).then(setCluster).catch(reportError)}>Disconnect</button>
          <button className="btn btn-primary" onClick={() => act('submit', '/submit')} disabled={working}><Icon name="send" size={16} /> {job.status === 'failed' ? 'Try again' : 'Submit to cluster'}</button>
        </div></div>
        : <ConnectForm host={cluster.host} onConnected={setCluster} />}
      {cluster.connected && <ClusterEnvironment key={cluster.username} job={job} host={cluster.host} />}
    </section>}
  </div>;
}

/** Every file of the job folder on the cluster: figures shown inline, text opened in the page, anything downloaded. */
export function JobFiles({ job, connected }) {
  const { reportError } = useWorkspace();
  const [listing, setListing] = useState(null);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(false);
  const [filter, setFilter] = useState('');
  const [open, setOpen] = useState(null);
  const raw = (path, view) => `/api${jobPath(job, '/file')}?path=${encodeURIComponent(path)}${view ? '&view=1' : ''}`;

  const load = useCallback(async () => {
    setLoading(true); setError('');
    try { setListing(await api(jobPath(job, '/files'))); }
    catch (err) { if (err.status === 401) reportError(err); else setError(err.message); }
    finally { setLoading(false); }
  }, [job, reportError]);
  useEffect(() => { if (connected) load(); }, [connected, load]);

  const files = listing?.files || [];
  const figures = files.filter(row => IMAGE.test(row.path)).sort((a, b) => b.modified.localeCompare(a.modified));
  const shown = useMemo(() => {
    const words = filter.toLowerCase().split(/\s+/).filter(Boolean);
    return files.filter(row => words.every(word => row.path.toLowerCase().includes(word)));
  }, [files, filter]);
  const total = files.reduce((sum, row) => sum + row.size, 0);

  return <section className="card inset stack job-files">
    <div className="section-head"><h3>Results and files on the cluster</h3>
      {connected && <div className="form-actions">
        <button className="btn btn-ghost btn-sm" onClick={load} disabled={loading}>{loading ? <span className="spinner" /> : <Icon name="refresh" size={14} />} Refresh</button>
        <a className="btn btn-ghost btn-sm" href={`/api${jobPath(job, '/results.tar.gz')}`} title="Every file except WAVECAR, CHGCAR and the other large VASP restart files">
          <Icon name="download" size={14} /> Download results</a>
        <a className="btn btn-ghost btn-sm" href={`/api${jobPath(job, '/results.tar.gz')}?all=1`} title="Every file, including WAVECAR and CHGCAR. This can be large.">
          <Icon name="download" size={14} /> Everything</a>
      </div>}</div>
    {!connected ? <p className="muted">Connect to the cluster to see this job’s files and figures. They stay in {job.remote_dir}.</p>
      : error ? <p className="alert alert-warning" role="alert"><Icon name="alert" size={16} /> {error}</p>
      : !listing ? <p className="muted" role="status"><span className="spinner" /> Listing the job folder…</p>
      : <>
        <p className="muted">{files.length.toLocaleString()} files, {formatBytes(total)}{listing.truncated ? ' (only the first files are listed)' : ''}.
          Downloads are .tar.gz archives; “Download results” leaves out WAVECAR, CHGCAR and the other large restart files.</p>
        {figures.length > 0 && <div><h4>Figures</h4><ul className="figure-grid">{figures.slice(0, 24).map(row => <li key={row.path}>
          <button type="button" onClick={() => setOpen(row)} title={row.path}>
            <img src={raw(row.path, true)} alt={row.path} loading="lazy" /><span>{row.path}</span></button></li>)}</ul>
          {figures.length > 24 && <small className="muted">{figures.length - 24} more figures are in the list below.</small>}</div>}
        <label className="field"><span className="field-label">Find a file</span>
          <input type="search" value={filter} placeholder="For example: summary, OSZICAR, T0800" onChange={event => setFilter(event.target.value)} /></label>
        <div className="queue-table"><table className="calculation-table file-table">
          <thead><tr><th scope="col">File</th><th scope="col">Size</th><th scope="col">Changed</th><th scope="col"><span className="sr-only">Actions</span></th></tr></thead>
          <tbody>{shown.slice(0, 400).map(row => <tr key={row.path}>
            <td><button type="button" className="link-button" onClick={() => setOpen(row)}>{row.path}</button></td>
            <td>{formatBytes(row.size)}</td><td>{formatDate(row.modified)}</td>
            <td><a className="icon-button" href={raw(row.path)} aria-label={`Download ${row.path}`} title="Download"><Icon name="download" size={15} /></a></td>
          </tr>)}</tbody></table></div>
        {shown.length > 400 && <small className="muted">Showing 400 of {shown.length.toLocaleString()} files. Type in the box above to narrow the list.</small>}
      </>}
    {open && <FileViewer row={open} url={raw(open.path, true)} download={raw(open.path)} onClose={() => setOpen(null)} />}
  </section>;
}

function FileViewer({ row, url, download, onClose }) {
  const image = IMAGE.test(row.path);
  const pdf = /\.pdf$/i.test(row.path);
  const [content, setContent] = useState(null);
  useEffect(() => {
    if (image || pdf) return undefined;
    let current = true;
    fetch(url).then(async response => {
      if (!current) return;
      if (!response.ok) {
        const details = await response.json().catch(() => ({}));
        setContent({ error: details.error || 'The file could not be read.' });
      } else {
        setContent({ text: await response.text(), truncated: response.headers.get('X-Masgent-Truncated') === '1' });
      }
    }).catch(() => current && setContent({ error: 'The file could not be read.' }));
    return () => { current = false; };
  }, [url, image, pdf]);

  return <Modal title={row.path} onClose={onClose} wide>
    <div className="stack">
      <div className="form-actions"><span className="muted">{formatBytes(row.size)} · changed {formatDate(row.modified)}</span>
        <a className="btn btn-ghost btn-sm" href={download}><Icon name="download" size={14} /> Download</a></div>
      {image ? <img className="file-image" src={url} alt={row.path} />
        : pdf ? <p className="muted">PDF files open after downloading.</p>
        : !content ? <p className="muted" role="status"><span className="spinner" /> Loading…</p>
        : content.error ? <p className="alert alert-info"><Icon name="info" size={16} /> {content.error}</p>
        : <>{content.truncated && <p className="alert alert-info"><Icon name="info" size={16} /> Showing the first 2 MB. Download the file to see all of it.</p>}
          <pre className="log aimd-file file-text">{content.text}</pre></>}
    </div>
  </Modal>;
}
