import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { api, encodePath } from '../api.js';
import { useWorkspace } from '../context.js';
import { CalculationResults } from '../results.jsx';
import { GraphAnalysis, hasGraphAnalysis } from '../analysis.jsx';
import { CrystalPreview } from '../materials.jsx';
import { EmptyState, Icon, Skeleton, StatusBadge, formatDate, formatDuration, navigate, runEstimate, useInterval, useToast } from '../ui.jsx';
import { prefillTool } from './tools.jsx';

import { FileResult, RunGallery, Incoming } from './dashboard.jsx';

import { modules as labModules } from './dashboard.jsx';

const scan=(n,a,b,fn)=>Array.from({length:n},(_,i)=>{
  const x=a+(b-a)*i/(n-1);
  return [x,fn(x)];
});
const experiments=[
  ['Classical oscillator','Velocity Verlet for one harmonic mode starting at rest. This tests classical motion only, without electronic forces.','Frequency (THz)|Amplitude (Å)',[5,.2],'Time_fs,Displacement_A',(f,a)=>{
    const w=2*Math.PI*f/1000;
    let x=a,v=0;
    return scan(301,0,300,i=>{
      if(i){v-=w*w*x/2;x+=v;v-=w*w*x/2;}
      return x;
    });
  }],
  ['Tight-binding band','One orbital per site in a 1D chain. The band is sampled across the Brillouin zone and broadened with a Gaussian for the density of states.','Hopping (eV)|Gaussian width (eV)',[1,.12],'ka_rad,Energy_eV',t=>scan(301,-Math.PI,Math.PI,k=>-2*t*Math.cos(k))],
  ['Energy and volume','Quadratic expansion around equilibrium at zero temperature.','Equilibrium volume (Å³)|Bulk modulus (GPa)|Minimum energy (eV)',[16,120,-5],'Volume_A3,Energy_eV',(v,b,e)=>scan(41,.9*v,1.1*v,x=>e+b*(x-v)**2/(320.4353268*v))],
  ['Charged defect','Formation energy varies linearly with Fermi level for a fixed charge state.','Energy at VBM (eV)|Charge (integer)|Band gap (eV)',[1.7,-1,2],'Fermi_level_eV,Formation_eV',(e,q,g)=>scan(41,0,g,x=>e+q*x)],
  ['Reaction free energy','ΔG = ΔH − TΔS with temperature-independent enthalpy and entropy.','ΔH (kJ/mol)|ΔS (J/mol/K)',[-95,-82],'Temperature_K,Reaction_kJ_mol',(h,s)=>scan(61,300,1500,t=>h-t*s/1000)],
  ['Binary alloy pair search','Seeded random arrangements on a periodic 100-site ring. Compare nearest-neighbor correlations with the ideal random alloy target. Lower error is better.','Species A (%)|Random seed',[35,17],'Candidate,Absolute_pair_error',(n,seed)=>scan(100,1,100,()=>{
    const spins=Array.from({length:100},(_,i)=>i<n?1:-1);
    for(let i=99;i>0;i--){
      seed=(Math.imul(1664525,seed)+1013904223)>>>0;
      const j=Math.floor((i+1)*seed/4294967296);
      [spins[i],spins[j]]=[spins[j],spins[i]];
    }
    return Math.abs(spins.reduce((s,v,i)=>s+v*spins[(i+1)%100],0)/100-(2*n/100-1)**2);
  })],
  ['Surface coverage','Langmuir adsorption on independent, identical surface sites at fixed temperature.','Equilibrium constant (1/bar)|Maximum pressure (bar)',[2,5],'Pressure_bar,Coverage',(k,p)=>scan(61,0,p,x=>k*x/(1+k*x))],
  ['Insertion voltage','Ideal lattice gas with a one-electron transfer. The Nernst term describes mixing between occupied and empty sites.','Midpoint voltage (V)|Temperature (K)',[3.7,298],'Site_fraction,Voltage_V',(v,t)=>scan(99,.01,.99,x=>v+8.617333262e-5*t*Math.log((1-x)/x))],
  ['Interface separation','Exponential cohesive law. Separation work approaches the supplied adhesion energy at large distances.','Adhesion (J/m²)|Characteristic length (Å)',[2,.6],'Gap_A,Work_J_m2',(w,l)=>scan(81,0,8*l,x=>w*(1-(1+x/l)*Math.exp(-x/l)))],
  ['Migration path','Symmetric double-well profile with a specified barrier. This visualizes the assumed path without optimizing an NEB trajectory.','Barrier (eV)|Hop length (Å)',[.4,2.8],'Distance_A,Relative_energy_eV',(e,l)=>scan(81,0,l,x=>16*e*(x/l)**2*(1-x/l)**2)]
];
function computeLab(i,values){
  const [, ,labels,,header,fn]=experiments[i];
  const nums=values.map(Number);
  if(values.some((v,j)=>String(v).trim()===''||!Number.isFinite(nums[j])||Math.abs(nums[j])>1e6))throw Error('Enter finite numbers within ±1,000,000.');
  const [a,b,c]=nums;
  if([0,1,2,6,8,9].includes(i)&&(a<1e-6||b<1e-6)||i===7&&b<=0||i===3&&(!(c>0)||!Number.isInteger(b)))throw Error('Check positive scales, temperatures and gaps. Charge must be an integer.');
  if(i===0&&a>100)throw Error('Use a frequency up to 100 THz for the 1 fs step.');
  if(i===1&&(b<a/30||b>5*a))throw Error('Use a width from 1/30 to 5 times the hopping energy.');
  if(i===5&&(!Number.isInteger(a)||a<1||a>99||!Number.isInteger(b)))throw Error('Use an integer percentage from 1 to 99 and an integer seed.');
  const rows=fn(...nums);
  const files=[[header,rows]];
  if(i===1){
    const range=2*a+4*b;
    const band=rows.slice(0,-1);
    files.push(['Energy_eV,DOS_per_eV',scan(401,-range,range,x=>band.reduce((s,[,e])=>s+Math.exp(-.5*((x-e)/b)**2),0)/(band.length*b*Math.sqrt(2*Math.PI)))]);
  }
  return {params:labels.split('|').map((s,j)=>s+' = '+nums[j]).join(' · '),
    files:files.map(([h,r],j)=>new File([h+'\n'+r.map(pair=>pair.map(v=>Number(v.toPrecision(10))).join(',')).join('\n')+'\n'],'browser-'+(i+1)+(j?'-DOS':'')+'.csv',{type:'text/csv'}))};
}
const labKey='masgent-browser-lab-v1';
function BrowserLab(){
  const root=React.useRef(null);
  const [inputs,edit]=useState(()=>experiments.map(m=>m[3].map(String)));
  const [saved,save]=useState(()=>{try{return JSON.parse(sessionStorage.getItem(labKey))||{};}catch{return {};}});
  const [error,warn]=useState('');
  const [filter,show]=useState('all');
  const [rev,bump]=useState(0);
  const outputs=useMemo(()=>Object.entries(saved).map(([k,v])=>[+k,computeLab(+k,v)]),[saved]);
  function run(which){
    try{
      const next=which==='clear'?{}:{...saved};
      for(let i=0;i<10;i++)if(which==='all'||which===i){
        try{computeLab(i,inputs[i]);}catch(e){throw Error(labModules[i].title+' · '+e.message);}
        next[i]=inputs[i];
      }
      save(next);bump(x=>x+1);show(which==='clear'?'all':which);warn('');
      try{sessionStorage.setItem(labKey,JSON.stringify(next));}catch{warn('Tab storage unavailable. Download results before navigating away.');}
    }catch(e){warn(e.message);}
  }
  return <section ref={root} className="card inset stack">
    <p className="eyebrow">Browser calculations</p>
    <h2>Generate module plots</h2>
    <p>Explore simplified models with editable inputs. These calculations run in this tab without VASP or Turing. Each model uses its own parameters. Results stay in this tab until cleared or closed.</p>
    <div className="presets"><button className="btn btn-primary" onClick={()=>run('all')}>Generate all 10 plots</button>
      <button className="btn" onClick={()=>edit(experiments.map(m=>m[3].map(String)))}>Reset inputs</button>
      {!!outputs.length&&<button className="btn" onClick={()=>run('clear')}>Clear browser results</button>}</div>
    <details><summary>Edit inputs or run one module</summary>
      {experiments.map(([title,desc,labels],i)=><section className="stack inset" key={title}>
        <strong>{i+1} · {labModules[i].title}</strong><p>{desc}</p>
        <div className="presets">{labels.split('|').map((label,j)=><label key={j}>{label} <input style={{width:105}} type="number" step="any" value={inputs[i][j]} onChange={e=>edit(inputs.map((r,k)=>k!==i?r:r.map((v,l)=>l===j?e.target.value:v)))}/></label>)}
        <button className="btn" onClick={()=>run(i)}>Run {title}</button></div>
      </section>)}
    </details>
    {error&&<p role="alert">{error}</p>}
    {!!outputs.length&&<><div className="section-head"><strong>{outputs.length} of 10 modules generated</strong>
      <button className="btn" onClick={()=>downloadLab(outputs.filter(([i])=>filter==='all'||filter===i),root.current).catch(e=>warn(e.message))}>Download visible results (ZIP)</button>
      <select aria-label="Show browser results" value={filter} onChange={e=>show(e.target.value==='all'?'all':+e.target.value)}><option value="all">All generated modules</option>{outputs.map(([i])=><option value={i} key={i}>{labModules[i].title}</option>)}</select></div>
      {outputs.filter(([i])=>filter==='all'||filter===i).map(([i,o])=><article data-result={i} className="stack" key={i+'-'+rev}>
        <p className="eyebrow">{i+1} · {labModules[i].title}</p><h3>{experiments[i][0]}</h3>
        <p>{experiments[i][1]}</p><strong>{o.params}</strong>
        {o.files.map(f=><FileResult key={f.name} file={f}/>)}
      </article>)}</>}
  </section>;
}

function packLab(entries){
  const bytes=new TextEncoder(),parts=[],index=[];
  let offset=0;
  for(const [path,text] of entries){
    const name=bytes.encode(path),data=bytes.encode(text);
    let crc=-1;
    for(const byte of data){
      crc^=byte;
      for(let bit=0;bit<8;bit++)crc=(crc>>>1)^((crc&1)?0xedb88320:0);
    }
    const header=new Uint8Array(30),v=new DataView(header.buffer);
    v.setUint32(0,0x04034b50,true);v.setUint16(4,20,true);v.setUint16(6,2048,true);
    v.setUint16(12,33,true);v.setUint32(14,~crc,true);
    for(const i of [18,22])v.setUint32(i,data.length,true);
    v.setUint16(26,name.length,true);
    parts.push(header,name,data);
    const meta=new Uint8Array(46),m=new DataView(meta.buffer);
    m.setUint32(0,0x02014b50,true);m.setUint16(4,20,true);
    meta.set(header.slice(4),6);m.setUint32(42,offset,true);
    index.push(meta,name);offset+=30+name.length+data.length;
  }
  const end=new Uint8Array(22),e=new DataView(end.buffer);
  e.setUint32(0,0x06054b50,true);
  for(const i of [8,10])e.setUint16(i,entries.length,true);
  e.setUint32(12,index.reduce((n,x)=>n+x.length,0),true);e.setUint32(16,offset,true);
  return new Blob([...parts,...index,end],{type:'application/zip'});
}
async function downloadLab(outputs,root){
  const entries=[];
  for(const [i,o] of outputs){
    const dir=(i+1)+'-'+labModules[i].title.replace(/[^a-zA-Z0-9]+/g,'-')+'/';
    entries.push([dir+'method.txt',['Browser model',experiments[i][0],experiments[i][1],o.params].join('\n')]);
    const charts=root.querySelectorAll('[data-result="'+i+'"] svg[role="img"]');
    for(const [j,f] of o.files.entries()){
      if(!charts[j])throw Error('Wait for the plots to finish loading and try again.');
      entries.push([dir+f.name,await f.text()],[dir+f.name.replace('.csv','.svg'),charts[j].outerHTML]);
    }
  }
  const a=document.createElement('a');
  a.href=URL.createObjectURL(packLab(entries));a.download='MASGent-browser-results.zip';a.click();
  setTimeout(()=>URL.revokeObjectURL(a.href),3000);
}
function ExampleFolders(){
  const [items,set]=useState([]),[err,warn]=useState(''),[mod,choose]=useState(0),[folder,open]=useState(''),[attempt,retry]=useState(0);
  useEffect(()=>{
    let active=true;
    api('/example-figures').then(d=>{if(active)set(d.items);}).catch(e=>{if(active)warn(e.message);});
    return ()=>{active=false;};
  },[attempt]);
  const files=items.filter(f=>f.module===mod);
  const parent=f=>f.path.includes('/')?f.path.slice(0,f.path.lastIndexOf('/')):'Overview';
  const folders=[...new Set(files.map(parent))];
  const current=folder||folders[0];
  return <section className="card inset stack">
    <h2>Example figures by folder</h2>
    <p>Original reference outputs · {items.length||'Loading'} figures across ten modules. Select a folder to inspect its plots and animations.</p>
    {err&&<p role="alert">{err} <button onClick={()=>{warn('');retry(attempt+1);}}>Retry</button></p>}
    <div className="presets"><label>Module <select value={mod} onChange={e=>{choose(+e.target.value);open('');}}>
      {labModules.map((m,i)=><option key={i} value={i}>{m.title} ({items.filter(x=>x.module===i).length})</option>)}</select></label>
      <label>Folder <select style={{maxWidth:'min(75vw,440px)'}} value={current||''} onChange={e=>open(e.target.value)}>
      {folders.map(f=><option key={f} value={f}>{f}</option>)}</select></label></div>
    <div style={{display:'grid',gap:16,gridTemplateColumns:'repeat(auto-fit,minmax(min(350px,100%),1fr))'}}>
      {files.filter(f=>parent(f)===current).map(f=>{
        const src='./api/example-figures/'+f.id,name=f.path.split('/').pop();
        return <figure key={f.id} style={{margin:0,overflowWrap:'anywhere'}}><figcaption>{name}</figcaption>
          <a href={src} target="_blank" rel="noreferrer"><img src={src} loading="lazy" width="100%" alt={name}/></a>
          <a href={src} download={name}>Download figure</a></figure>;
      })}
    </div>
  </section>;
}
function LocalOutputs(){
  const [files,set]=useState([]),[index,choose]=useState(0),[batch,bump]=useState(0),[url,link]=useState('');
  const file=files[index],path=f=>f.webkitRelativePath||f.name;
  useEffect(()=>{
    if(!file)return;
    const src=URL.createObjectURL(file);link(src);return ()=>URL.revokeObjectURL(src);
  },[file]);
  const load=e=>{
    const safe=Array.from(e.target.files).filter(f=>!/(POTCAR|WAVECAR|CHGCAR|(^|\/)\.)/i.test(path(f))).sort((a,b)=>path(a).localeCompare(path(b)));
    set(safe);choose(0);bump(n=>n+1);e.target.value='';
  };
  return <section className="card inset stack">
    <h2>Open your output folder</h2>
    <p>Select an extracted folder to browse nested files locally. No upload is required. Large files and unrecognized formats are available for download only.</p>
    <label>Choose folder <input type="file" webkitdirectory="" multiple onChange={load}/></label>
    {file&&<>
      <label>{files.length} files <select style={{maxWidth:'100%'}} value={index} onChange={e=>choose(+e.target.value)}>
        {files.map((f,i)=><option key={i} value={i}>{path(f)}</option>)}</select></label>
      {file.size<=10000000&&(/\.(png|webp|jpe?g|csv|tsv|json|txt|log|out|dat|vasp|poscar)$/i.test(file.name)||/^(OSZICAR|POSCAR|CONTCAR|INCAR|KPOINTS)$/i.test(file.name))?
        <FileResult key={batch+'-'+index} file={file}/>:
        <>{file.size<=10000000&&/\.(gif|svg)$/i.test(file.name)&&<img src={url} width="100%" alt={file.name}/>}<a download={file.name} href={url}>Download {file.name}</a></>}
    </>}
  </section>;
}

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

function SolverSession(){
  const [state,set]=useState(null),[err,warn]=useState(''),[busy,wait]=useState(false);
  const key=React.useRef(null);
  const [preset,choose]=useState('short');
  useEffect(()=>{
    if(busy)return;
    let live=true,timer;
    async function check(){
      try{const s=await api('/turing/results');if(live)set(s);}
      catch(e){if(live)warn(e.message);}
      finally{if(live)timer=setTimeout(check,5000);}
    }
    check();return ()=>{live=false;clearTimeout(timer);};
  },[busy]);
  async function send(action,body){
    wait(true);warn('');
    try{await api('/turing/'+action,body);set(null);}
    catch(e){warn(e.message);}finally{wait(false);}
  }
  return <section className="card inset stack">
    <p className="eyebrow">Turing · SQS</p>
    <h2>Generate a disordered oxide with ICET</h2>
    <p>Original Monte Carlo workflow for equiatomic Zr, Hf, Ce, Ti and Sn on the cation sublattice. Requires one private Slurm worker per calculation. Files remain on Turing. Download session copies before expiry or a server restart.</p>
    {err&&<p role="alert">{err}</p>}
    {state&&!state.active&&<div className="presets"><label>Worker pairing key <input ref={key} type="password" autoComplete="off"/></label>
      <button className="btn" disabled={busy} onClick={()=>send('link',{key:key.current.value.trim()})}>Pair worker</button></div>}
    {state?.active&&<>
      <strong>{state.worker||'File transfer session'} · {Math.ceil(state.remaining/60)} min left</strong>
      {state.worker==='ready'&&state.online&&<div className="presets">
        <select aria-label="SQS search" value={preset} onChange={e=>choose(e.target.value)}>
          <option value="short">Test · 2 candidates · 2,000 steps each</option>
          <option value="standard">Full · 12 candidates · 50,000 steps each</option>
        </select><button disabled={busy} className="btn btn-primary" onClick={()=>send('sqs',{preset})}>Run ICET on Turing</button></div>}
      {state.worker&&!state.online&&!['complete','failed'].includes(state.worker)&&<p>Waiting for a worker heartbeat.</p>}
      {state.worker&&state.names.map(n=><Incoming key={n} name={n} revision={state.revision}/>)}
      <button className="btn" disabled={busy} onClick={()=>{if(window.confirm('Clear session files? This does not cancel running Slurm work.'))send('pair',{stop:true});}}>Clear Turing session</button>
    </>}
  </section>;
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
    {!sync?.worker&&sync?.names?.length>0&&<details open><summary>Session files · {sync.names.length}</summary>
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
    {!runId&&!trashView&&<><SolverSession/><BrowserLab/><ClusterLibrary/><ExampleFolders/><LocalOutputs/></>}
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
