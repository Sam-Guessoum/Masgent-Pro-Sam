import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { api, encodePath } from '../api.js';
import { useWorkspace } from '../context.js';
import { CalculationResults } from '../results.jsx';
import { GraphAnalysis, hasGraphAnalysis } from '../analysis.jsx';
import { CrystalPreview } from '../materials.jsx';
import { EmptyState, Icon, Skeleton, StatusBadge, formatDate, formatDuration, navigate, runEstimate, useInterval, useToast } from '../ui.jsx';
import { prefillTool } from './tools.jsx';

import { FileResult, RunGallery, Incoming } from './dashboard.jsx';

function ClusterOutput({base,row}){
  const [file,set]=useState(null),[error,warn]=useState('');
  const url='/api'+base+'/file?path='+encodeURIComponent(row.path);
  useEffect(()=>{
    const controller=new AbortController();
    fetch(url,{signal:controller.signal}).then(r=>{
      if(!r.ok)throw Error('Output unavailable. Check the cluster connection.');
      return r.blob();
    }).then(blob=>{
      if(!controller.signal.aborted)set(new File([blob],row.path.split('/').pop()));
    }).catch(e=>{if(!controller.signal.aborted)warn(e.message);});
    return ()=>controller.abort();
  },[url]);
  return <div className="stack"><small>{row.path}</small>
    {error?<p role="alert">{error}</p>:file?<FileResult file={file}/>:<p>Opening output…</p>}
  </div>;
}

function ClusterLibrary(){
  const [queue,setQueue]=useState(null),[sync,setSync]=useState(null);
  const [job,choose]=useState(''),[listing,setListing]=useState(null),[error,warn]=useState('');
  const [page,setPage]=useState(0);
  useEffect(()=>{
    let active=true,timer;
    async function refresh(){
      try{
        const [q,s]=await Promise.all([api('/cluster/queue'),api('/turing/results')]);
        if(!active)return;
        const jobs=q.connected?q.items.filter(j=>j.username===q.username&&j.remote_dir&&['submitted','unknown','cancelled','failed'].includes(j.status)):[];
        setQueue({...q,items:jobs});setSync(s);
        const current=jobs.find(j=>j.id===job)||jobs[0];
        if(!current)setListing(null);
        else{
          const base='/cluster/jobs/'+encodeURIComponent(current.id);
          const data=await api(base+'/files');
          if(!active)return;
          setListing({base,id:current.id,...data});
        }
        warn(q.error||'');
      }catch(e){if(active){warn(e.message);setListing(null);setSync(null);}}
      finally{if(active)timer=setTimeout(refresh,30000);}
    }
    refresh();
    return ()=>{active=false;clearTimeout(timer);};
  },[job]);
  const files=(listing?.files||[]).filter(f=>! /POTCAR/i.test(f.path)&&/(?:\.(?:csv|tsv|json|png|jpe?g|webp|txt|out|log|pdf)|(?:^|\/)OSZICAR(?:\.\d+)?)$/i.test(f.path));
  const start=page*6<files.length?page*6:0;
  return <section className="card inset stack">
    <div className="section-head"><h2>Turing outputs</h2><a href="#/jobs">Job queue</a></div>
    {error&&<p role="alert">{error}</p>}
    {sync?.names?.length>0&&<details open><summary>Session files · {sync.names.length}</summary>
      {sync.names.map(n=><Incoming key={n} name={n} revision={sync.revision}/>)}</details>}
    {!queue?<p>Checking for results…</p>:!queue.connected?<p>Cluster disconnected. <a href="#/jobs">Connect through the job queue</a> to see your private jobs.</p>:!queue.items.length?<p>No submitted jobs for this account.</p>:<>
      <label>Job <select value={job||queue.items[0].id} onChange={e=>{setListing(null);setPage(0);choose(e.target.value);}}>
        {queue.items.map(j=><option key={j.id} value={j.id}>{j.name} · {j.id}</option>)}
      </select></label>
      <p>Results refresh every 30 seconds while this page is open. Originals remain on Turing.</p>
      {listing&&<>
        <div className="section-head"><strong>{files.length} supported outputs {listing.truncated?'(partial listing)':''}</strong>
        <a href={'/api'+listing.base+'/results.tar.gz'}>Download job results</a></div>
        {files.length>6&&<div className="presets"><button disabled={!start} onClick={()=>setPage(start/6-1)}>Previous</button>
          {start+1}–{Math.min(start+6,files.length)}
          <button disabled={start+6>=files.length} onClick={()=>setPage(start/6+1)}>Next</button></div>}
        {files.slice(start,start+6).map(row=>row.size>10000000||/\.pdf$/i.test(row.path)?
          <a key={row.path} href={'/api'+listing.base+'/file?path='+encodeURIComponent(row.path)}>{row.path}</a>:
          <ClusterOutput key={[listing.id,row.path,row.modified,row.size].join(':')} base={listing.base} row={row}/>)}
      </>}
    </>}
    <details><summary>Saved Turing examples · 10 modules · Slurm 2882767</summary><RunGallery/></details>
  </section>;
}

const FILTERS = [['', 'All'], ['running,queued', 'Active'], ['succeeded', 'Succeeded'], ['failed', 'Failed'], ['cancelled', 'Cancelled']];
const isActive = status => ['queued', 'running'].includes(status);

export function Library({ runId }) {
  const { runs, refreshRuns, reportError } = useWorkspace();
  const [search, setSearch] = useState('');
  const [status, setStatus] = useState('');
  const [starredOnly, setStarredOnly] = useState(false);
  const [trashView, setTrashView] = useState(false);
  const [trash, setTrash] = useState(null);
  const toast = useToast();

  const loadTrash = useCallback(() => api('/runs?trashed=1').then(data => setTrash(data.items)).catch(reportError), [reportError]);
  useEffect(() => { if (trashView) loadTrash(); }, [trashView, loadTrash]);

  const source = trashView ? trash || [] : runs;
  const list = useMemo(() => {
    const words = search.toLowerCase().split(/\s+/).filter(Boolean);
    return source.filter(run => (!status || status.split(',').includes(run.status)) && (!starredOnly || run.starred) &&
      words.every(word => `${run.tool_title} ${run.label || ''} ${run.run_id}`.toLowerCase().includes(word)));
  }, [source, search, status, starredOnly]);

  async function emptyTrash() {
    if (!window.confirm('Permanently delete every run in the trash? This cannot be undone.')) return;
    try { const data = await api('/trash/empty', {}); toast(`Deleted ${data.deleted} runs permanently.`, { tone: 'success' }); loadTrash(); }
    catch (error) { reportError(error); }
  }

  return <div className="stack-lg">
    <header className="page-head">
      <span className="page-icon"><Icon name="folder" size={22} /></span>
      <div><p className="eyebrow">Workspace</p><h1>Results library</h1>
        <p className="muted">Every run with its status, plots, structures, logs and files.</p></div>
    </header>
    {!runId&&!trashView&&<ClusterLibrary/>}
    <div className={'library-layout' + (runId ? ' has-detail' : '')}>
      <section className="card run-list-card">
        <div className="library-toolbar">
          <div className="input-icon"><Icon name="search" size={16} />
            <input type="search" placeholder="Search runs" value={search} onChange={event => setSearch(event.target.value)} aria-label="Search runs" /></div>
          <div className="filter-row">
            {FILTERS.map(([value, label]) => <button key={label} className="filter-chip" aria-pressed={status === value}
              onClick={() => setStatus(value)}>{label}</button>)}
            <button className="filter-chip" aria-pressed={starredOnly} onClick={() => setStarredOnly(!starredOnly)}><Icon name="star" size={13} /> Starred</button>
          </div>
          <div className="view-switch">
            <button aria-pressed={!trashView} onClick={() => setTrashView(false)}>Library</button>
            <button aria-pressed={trashView} onClick={() => setTrashView(true)}><Icon name="trash" size={13} /> Trash</button>
            {trashView && trash?.length > 0 && <button className="danger-text" onClick={emptyTrash}>Empty trash</button>}
          </div>
        </div>
        {trashView && trash === null ? <Skeleton lines={4} /> : list.length ? <ul className="run-list">
          {list.map((run, i) => <li key={run.run_id} style={{ '--delay': `${Math.min(i, 12) * 25}ms` }}>
            <a className="run-row" href={'#/results/' + encodeURIComponent(run.run_id)} aria-current={run.run_id === runId ? 'true' : undefined}>
              <span className="run-row-main">
                <strong title={run.label || run.tool_title}>{run.starred && <Icon name="star" size={13} className="star-on" />}<span className="run-row-name">{run.label || run.tool_title}</span></strong>
                <small>{run.label ? run.tool_title + ' · ' : ''}{formatDate(run.created)}{run.duration_s != null ? ' · ' + formatDuration(run.duration_s) : ''}</small>
              </span>
              <StatusBadge status={run.status} />
            </a>
          </li>)}
        </ul> : <EmptyState icon={trashView ? 'trash' : 'folder'} title={trashView ? 'Trash is empty' : source.length ? 'No runs match' : 'No runs yet'}>
          {!trashView && !source.length && <a className="btn btn-primary btn-sm" href="#/tools/build">Start with a tool</a>}
        </EmptyState>}
      </section>
      {runId ? <RunDetail key={runId} runId={runId} onChanged={() => { refreshRuns(); if (trashView) loadTrash(); }} />
        : <section className="card detail-placeholder"><EmptyState icon="chevron" title="Select a run">
          <p className="muted">Choose a run to see its results, files and log.</p></EmptyState></section>}
    </div>
  </div>;
}

export function RunDetail({ runId, onChanged }) {
  const { reportError, catalog, runs } = useWorkspace();
  const toast = useToast();
  const [run, setRun] = useState(null);
  const [missing, setMissing] = useState(false);
  const [tab, setTab] = useState('results');
  const [editing, setEditing] = useState(false);

  const load = useCallback(() => api('/runs/' + encodeURIComponent(runId)).then(setRun).catch(error => {
    if (error.status === 404) setMissing(true); else reportError(error);
  }), [runId, reportError]);
  useEffect(() => { load(); }, [load]);
  useInterval(load, run && isActive(run.status) ? 1500 : null);
  const wasActive = React.useRef(false);
  useEffect(() => {
    if (!run) return;
    if (wasActive.current && !isActive(run.status)) onChanged();
    wasActive.current = isActive(run.status);
  }, [run?.status]);

  if (missing) return <section className="card"><EmptyState icon="alert" title="Run not found">
    <p className="muted">It may have been deleted.</p><a href="#/results">Back to library</a></EmptyState></section>;
  if (!run) return <section className="card run-detail"><Skeleton lines={6} /></section>;

  const tool = catalog.tools.find(item => item.id === run.tool);
  const showAnalysis = !isActive(run.status) && hasGraphAnalysis(run);
  const act = async (path, body, message) => {
    try { await api(`/runs/${encodeURIComponent(runId)}/${path}`, body); if (message) toast(message, { tone: 'success' }); await load(); onChanged(); }
    catch (error) { reportError(error); }
  };
  const vaspTool = catalog.tools.find(item => item.id === 'run_vasp_workflow_of_dos_band');
  const canRunVasp = run.tool === 'generate_vasp_workflow_of_dos_band' && run.status === 'succeeded' && !run.trashed && vaspTool;
  const runVasp = async () => {
    try {
      const data = await api('/runs', { tool: vaspTool.id, label: `${run.label || run.title} · local VASP`,
        params: { dos_band_dir: { run: run.run_id }, mpi_ranks: 8 } });
      toast('VASP run started. Progress is in its Log tab; the graphs and Analysis appear when it finishes.', { tone: 'success' });
      onChanged();
      navigate('results', data.run_id);
    } catch (error) { reportError(error); }
  };
  const rerun = () => {
    if (!tool) return;
    prefillTool(tool.id, run.params || {});
    navigate('tools', tool.page, tool.id);
  };

  return <section className="card run-detail slide-in" aria-label="Run details">
    <a href="#/results" className="back-link only-mobile"><Icon name="chevron" size={14} className="flip" /> All runs</a>
    <div className="detail-head">
      <div className="detail-title">
        {editing ? <LabelEditor initial={run.label || run.title} onDone={async value => { setEditing(false); if (value !== null) await act('meta', { label: value }, 'Label saved.'); }} />
          : <h2>{run.label || run.title}
            {!run.trashed && <button className="icon-button subtle" aria-label="Rename run" title="Rename" onClick={() => setEditing(true)}><Icon name="file" size={15} /></button>}</h2>}
        <p className="muted">{run.label ? run.title + ' · ' : ''}{formatDate(run.created)}</p>
      </div>
      <div className="detail-actions">
        <StatusBadge status={run.status} />
        {!run.trashed && <button className={'icon-button' + (run.starred ? ' star-on' : '')} aria-pressed={run.starred} aria-label={run.starred ? 'Unstar' : 'Star'}
          title={run.starred ? 'Unstar' : 'Star'} onClick={() => act('meta', { starred: !run.starred })}><Icon name="star" /></button>}
      </div>
    </div>

    {isActive(run.status) && <div className="progress-block">
      <div className="progress"><span /></div>
      <p className="muted">{run.status === 'queued' ? `Waiting in queue${run.queue_position ? ` (position ${run.queue_position})` : ''}…` : 'Running — results appear here automatically.'}</p>
      <p className="muted">{runEstimate(run, runs)}</p>
    </div>}
    {run.message && <div className={'alert ' + (run.status === 'failed' ? 'alert-error' : run.status === 'succeeded' ? 'alert-success' : 'alert-info')}>
      <Icon name={run.status === 'failed' ? 'alert' : run.status === 'succeeded' ? 'check' : 'info'} size={16} /><span>{run.message}</span></div>}

    <div className="action-bar">
      {isActive(run.status) && <button className="btn btn-danger btn-sm" onClick={() => act('cancel', {}, 'Cancellation requested.')}><Icon name="stop" size={14} /> Cancel</button>}
      {!isActive(run.status) && !run.trashed && tool && run.params && <button className="btn btn-ghost btn-sm" onClick={rerun} disabled={Boolean(tool.unavailable)}><Icon name="refresh" size={14} /> Run again</button>}
      {canRunVasp && <button className="btn btn-primary btn-sm" onClick={runVasp} disabled={Boolean(vaspTool.unavailable)}
        title={vaspTool.unavailable || 'Run this workflow with the VASP engine on this machine, then analyze it'}>
        <Icon name="play" size={14} /> Run on local VASP</button>}
      {!isActive(run.status) && <a className="btn btn-ghost btn-sm" href={`./api/runs/${encodeURIComponent(runId)}/archive`}><Icon name="download" size={14} /> Download ZIP</a>}
      {!isActive(run.status) && !run.trashed && <button className="btn btn-ghost btn-sm danger-text" onClick={async () => {
        await act('trash', {}, 'Moved to trash.'); navigate('results');
      }}><Icon name="trash" size={14} /> Delete</button>}
      {run.trashed && <button className="btn btn-primary btn-sm" onClick={() => act('restore', {}, 'Run restored.')}><Icon name="restore" size={14} /> Restore</button>}
    </div>

    <div className="tabs" role="tablist">
      {[['results', 'Results'], ['files', `Files (${run.files.length})`], ['log', 'Log'], ['details', 'Details'],
        ...(showAnalysis ? [['analysis', 'Analysis']] : [])].map(([id, label]) =>
        <button key={id} role="tab" aria-selected={tab === id} onClick={() => setTab(id)}>{label}</button>)}
    </div>
    <div className="tab-panel" key={tab}>
      {tab === 'results' && (isActive(run.status) ? <Skeleton lines={4} /> : <CalculationResults run={run} api={api} onError={reportError} />)}
      {tab === 'files' && <FileList run={run} />}
      {tab === 'log' && <RunLog runId={runId} live={isActive(run.status)} />}
      {tab === 'details' && <Details run={run} save={notes => act('meta', { notes }, 'Notes saved.')} />}
      {tab === 'analysis' && showAnalysis && <GraphAnalysis run={run} api={api} onError={reportError} />}
    </div>
  </section>;
}

function LabelEditor({ initial, onDone }) {
  const [value, setValue] = useState(initial);
  return <form className="label-editor" onSubmit={event => { event.preventDefault(); onDone(value.trim()); }}>
    <input autoFocus value={value} maxLength={120} onChange={event => setValue(event.target.value)}
      onKeyDown={event => { if (event.key === 'Escape') onDone(null); }} aria-label="Run label" />
    <button className="btn btn-primary btn-sm">Save</button>
    <button type="button" className="btn btn-ghost btn-sm" onClick={() => onDone(null)}>Cancel</button>
  </form>;
}

const previewable = /(?:^|\/)(?:POSCAR|CONTCAR)(?:_[^/]+)?$|\.(?:vasp|poscar|cif)$/i;

function FileList({ run }) {
  const { reportError } = useWorkspace();
  const [preview, setPreview] = useState('');
  if (!run.files.length) return <EmptyState icon="file" title="No output files yet" />;
  return <>
    <ul className="file-list">
      {run.files.map(file => {
        const path = encodePath(file);
        const parts = file.split('/');
        return <li key={file}>
          <Icon name="file" size={16} />
          <span className="file-name">{parts.length > 1 && <small>{parts.slice(0, -1).join('/')}/</small>}{parts.at(-1)}</span>
          {previewable.test(file) && <button className="btn btn-ghost btn-sm" aria-pressed={preview === file} onClick={() => setPreview(preview === file ? '' : file)}>
            <Icon name="cube" size={14} /> {preview === file ? 'Hide 3D' : 'View 3D'}</button>}
          <a className="btn btn-ghost btn-sm" href={`./api/runs/${encodeURIComponent(run.run_id)}/files/${path}`} aria-label={'Download ' + file}><Icon name="download" size={14} /></a>
        </li>;
      })}
    </ul>
    {preview && <div className="preview-wrap"><CrystalPreview key={preview} endpoint={`/runs/${encodeURIComponent(run.run_id)}/structure/${encodePath(preview)}`} api={api} onError={reportError} /></div>}
  </>;
}

function RunLog({ runId, live }) {
  const [log, setLog] = useState(null);
  const load = useCallback(() => api(`/runs/${encodeURIComponent(runId)}/log`).then(data => setLog(data.log)).catch(() => setLog('')), [runId]);
  useEffect(() => { load(); }, [load]);
  useInterval(load, live ? 2000 : null);
  const toast = useToast();
  if (log === null) return <Skeleton lines={5} />;
  return <div className="log-wrap">
    {log && <button className="btn btn-ghost btn-sm log-copy" onClick={() => navigator.clipboard?.writeText(log).then(() => toast('Log copied.', { tone: 'success' }))}>
      <Icon name="copy" size={14} /> Copy</button>}
    <pre className="log">{log || 'No log output.'}</pre>
  </div>;
}

function Details({ run, save }) {
  const [notes, setNotes] = useState(run.notes || '');
  const rows = [['Run ID', run.run_id], ['Tool', run.title], ['Status', run.status], ['Created', run.created && new Date(run.created).toLocaleString()],
    ['Started', run.started && new Date(run.started).toLocaleString()], ['Finished', run.ended && new Date(run.ended).toLocaleString()],
    ['Duration', formatDuration(run.duration_s)]];
  return <div className="details-grid">
    <dl className="kv">{rows.map(([key, value]) => <div key={key}><dt>{key}</dt><dd>{value || '—'}</dd></div>)}</dl>
    {run.params && Object.keys(run.params).length > 0 && <div>
      <h4>Parameters</h4>
      <dl className="kv">{Object.entries(run.params).map(([key, value]) => <div key={key}><dt>{key.replaceAll('_', ' ')}</dt>
        <dd><code>{typeof value === 'object' ? JSON.stringify(value) : String(value)}</code></dd></div>)}</dl>
    </div>}
    {!run.trashed && <form className="notes" onSubmit={event => { event.preventDefault(); save(notes); }}>
      <label className="field">Notes<textarea rows={3} maxLength={4000} value={notes} placeholder="Observations, next steps…" onChange={event => setNotes(event.target.value)} /></label>
      <button className="btn btn-ghost btn-sm" disabled={notes === (run.notes || '')}>Save notes</button>
    </form>}
  </div>;
}
