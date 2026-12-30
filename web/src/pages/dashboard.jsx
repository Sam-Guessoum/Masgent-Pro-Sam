import React, { useEffect, useState } from 'react';
import { HeroLattice } from './heroLattice.jsx';
import { api } from '../api.js';
import { useWorkspace } from '../context.js';
import { EmptyState, Icon, Stat, StatusBadge, formatDate, groupIcons, navigate } from '../ui.jsx';

export const modules = [
  ['AIMD · Molecular dynamics','Track atomic motion and diffusion.','aimd'],
  ['DOS & Band Structure','Inspect electronic states and band gaps.','dos_band'],
  ['EOS & Temperature','Compare energy, volume and thermal properties.',0],
  ['Point Defects','Study defect formation and charge transitions.',1],
  ['Reaction Stability','Compare free energies and reaction products.',2],
  ['SQS · Disordered alloys','Assess atomic mixing and correlation errors.',3],
  ['Surface','Explore adsorption and surface coverage.',4],
  ['Battery Voltage','Study insertion voltage and capacity.',5],
  ['Interface','Compare interface configurations and adhesion.',6],
  ['NEB · Migration barriers','Trace pathways between atomic configurations.','neb']
].map(([title,description,key])=>({title,description,key,id:typeof key==='number'?'q_result_'+key:'generate_vasp_workflow_of_'+key}));

const measured='volume_A3,energy_eV\n61.93,-14.98982695\n63.91,-15.04208251\n65.89,-15.06366937\n67.86,-15.05615924\n69.84,-15.02245527';
function rowsFor(name,text){
  if(/^OSZICAR/i.test(name)){
    const rows=[['Step','E0 (eV)','T (K)']];
    for(const line of text.split(/\r?\n/)){
      const m=line.match(/^\s*(\d+)\s+.*?E0=\s*([-+.\deE]+)/);
      if(m)rows.push([m[1],m[2],line.match(/T=\s*([\d.]+)/)?.[1]||'']);
    }
    return rows;
  }
  if(!/\.(csv|tsv)$/i.test(name))return [];
  const delimiter=/\.tsv$/i.test(name)?'\t':',';
  const rows=[];let row=[],field='',quoted=false;
  for(let i=0;i<=text.length;i++){
    const ch=text[i]??'\n';
    if(ch==='"'){
      if(quoted&&text[i+1]==='"'){field+='"';i++;}else quoted=!quoted;
    }else if(!quoted&&(ch===delimiter||ch==='\n')){
      row.push(field.trim());field='';
      if(ch==='\n'){if(row.some(Boolean)) rows.push(row);row=[];}
    }else field+=ch;
    if(rows.length>50000||row.length>256)throw Error('Choose up to 50,000 rows and 256 columns.');
  }
  if(quoted)throw Error('Unclosed quoted field.');
  return rows;
}

function Curve({rows}){
  const [head,...data]=rows;
  const numeric=v=>v!=null&&v.trim()!==''&&Number.isFinite(Number(v));
  const cols=head.map((_,i)=>i).filter(i=>data.some(r=>numeric(r[i])));
  const [x,setX]=useState(cols[0]),[y,setY]=useState(cols[1]);
  const svg=React.useRef(null);
  const pts=data.filter(r=>numeric(r[x])&&numeric(r[y])).map(r=>[+r[x],+r[y]]);
  const bounds=i=>pts.reduce(([lo,hi],p)=>[Math.min(lo,p[i]),Math.max(hi,p[i])],[Infinity,-Infinity]);
  const [a,b]=bounds(0),[c,d]=bounds(1);
  const fmt=v=>Number(v.toPrecision(7));
  const scale=(v,l,h)=>l===h ? 0.5 : (v-l)/(h-l);
  const path=pts.map(([u,v])=>[108+500*scale(u,a,b),240-185*scale(v,c,d)]);
  const axis=(label,value,set)=><label>{label} <select value={value} onChange={e=>set(+e.target.value)}>{cols.map(i=><option key={i} value={i}>{head[i]}</option>)}</select></label>;
  function download(){
    const link=document.createElement('a');
    link.href=URL.createObjectURL(new Blob([svg.current.outerHTML],{type:'image/svg+xml'}));
    link.download='turing-plot.svg';link.click();setTimeout(()=>URL.revokeObjectURL(link.href),1500);
  }
  return <div className="stack">
    {cols.length>=2&&<div className="presets">{axis('Horizontal',x,setX)} {axis('Vertical',y,setY)}</div>}
    {pts.length>0?<><div><strong>{pts.length} points · {head[y]} from {fmt(c)} to {fmt(d)}</strong> · {data.length-pts.length} rows excluded</div>
    <svg xmlns="http://www.w3.org/2000/svg" ref={svg} viewBox="0 0 680 305" width="100%" role="img" aria-label={head[y]+' vs '+head[x]}>
      <rect width="680" height="305" fill="#f6f9fc" rx="14"/>
      <g fontFamily="sans-serif" fontSize="12" fill="#183452">
        <text x="22" y="26" fontWeight="bold">{head[y].slice(0,68)}</text>
        {[0,1,2,3,4].map(i=><g key={i}>
          <path d={'M108 '+(240-i*46.25)+' H608'} stroke="#d5e2ed"/>
          {(c!==d||i===2)&&<text x="100" y={244-i*46.25} textAnchor="end">{fmt(c+i*(d-c)/4)}</text>}
          {(a!==b||i===2)&&<text x={108+125*i} y="260" textAnchor="middle">{fmt(a+i*(b-a)/4)}</text>}
        </g>)}
        <text x="358" y="288" textAnchor="middle">{head[x].slice(0,68)}</text>
        <polyline stroke="#07776c" strokeWidth="2" fill="none" points={path.map(p=>p.join(',')).join(' ')}/>
        {path.length<600&&path.map(([u,v],i)=><circle key={i} cx={u} cy={v} r="4" fill="#2957bf"><title>{pts[i].join(', ')}</title></circle>)}
      </g>
    </svg><button className="btn" onClick={download}>Download plot (SVG)</button></>:<p>No matching numeric pairs. See the table below.</p>}
    <div style={{overflow:'auto',maxHeight:300}}><table className="calculation-table"><thead><tr>{head.map((h,i)=><th key={i}>{h}</th>)}</tr></thead><tbody>
      {data.slice(0,200).map((r,i)=><tr key={i}>{r.map((v,j)=><td key={j}>{v}</td>)}</tr>)}
    </tbody></table></div>{data.length>200&&<small>First 200 rows shown. The plot uses all valid pairs.</small>}
  </div>;
}

function FileResult({file}){
  const [url,setUrl]=useState(''),[content,setContent]=useState(null);
  const image=/\.(png|jpe?g|webp)$/i.test(file.name);
  useEffect(()=>{
    let active=true;
    const src=URL.createObjectURL(file);setUrl(src);
    if(!image)file.text().then(text=>{
      const rows=rowsFor(file.name,text);
      if(/\.json$/i.test(file.name))text=JSON.stringify(JSON.parse(text),null,2);
      if(active)setContent({rows,text});
    }).catch(e=>{if(active)setContent({error:e.message});});
    return ()=>{active=false;URL.revokeObjectURL(src);};
  },[file]);
  return <section className="card inset stack">
    <div className="section-head"><strong>{file.name}</strong><a href={url} download={file.name}>Download file</a></div>
    {image?<img width="100%" src={url} alt={file.name}/>:content?.error?<p role="alert">{content.error}</p>:content?.rows?.length>1?<Curve rows={content.rows}/>:<pre style={{overflow:'auto',maxHeight:450}}>{content?.text?.slice(0,150000)}</pre>}
  </section>;
}

function TuringSync(){
  const [state,set]=useState(null),[token,key]=useState(''),[error,warn]=useState('');
  const [name,choose]=useState(''),[file,show]=useState(null),[busy,wait]=useState(false);
  const current=state?.names?.includes(name)?name:state?.names?.[0];
  useEffect(()=>{
    if(busy)return;
    let active=true,timer;
    async function refresh(){
      try{
        const next=await api('/turing/results');
        if(active){set(next);if(!next.active)key('');warn('');}
      }catch(e){if(active)warn(e.message);}
      if(active)timer=setTimeout(refresh,8000);
    }
    refresh();
    return ()=>{active=false;clearTimeout(timer);};
  },[busy]);
  useEffect(()=>{
    show(null);
    if(!current)return;
    const controller=new AbortController();
    fetch('/api/turing/results?name='+encodeURIComponent(current),{signal:controller.signal})
      .then(r=>{if(!r.ok)throw Error('Could not load output. Reconnect or refresh.');return r.blob();})
      .then(blob=>{if(!controller.signal.aborted)show(new File([blob],current));})
      .catch(e=>{if(!controller.signal.aborted)warn(e.message);});
    return ()=>controller.abort();
  },[current,state?.revision,busy]);
  async function pair(stop){
    wait(true);
    try{const data=await api('/turing/pair',{stop});key(data.token||'');set(null);choose('');}
    catch(e){warn(e.message);}
    finally{wait(false);}
  }
  const command=`read -rs -p 'Upload key: ' mgkey; echo
mg_send() {
  for f in "$@"; do
    [[ -f "$f" && ! -L "$f" && "$f" =~ ^[a-zA-Z0-9_.+-]+$ && ! "$f" =~ POTCAR ]] || continue
    printf 'X-Result-Key: %s\\nX-Masgent-Request: 1\\n' "$mgkey" | curl -fsS --max-time 45 -H @- -F "file=@$f" ${location.origin}/turing-output
  done
}`;
  return <section className="card inset stack">
    <div className="section-head"><h2>Sync from Turing</h2>
      <button className="btn btn-primary" disabled={busy} onClick={()=>pair(!!state?.active)}>{state?.active?'Stop and clear results':'Start one-hour session'}</button>
    </div>
    <p>Send selected outputs from one job folder to this browser session. Files stay in temporary server memory until cleared, expired or restarted. Keep your originals on Turing.</p>
    {error&&<p role="alert">{error}</p>}
    {state?.active&&<>
      <strong>{state.names.length} files · {Math.ceil(state.remaining/60)} min left · checking every 8 seconds</strong>
      <details open={!state.names.length}><summary>Connect a Turing shell</summary>
        <p>In a Bash terminal in your run directory, paste the first line alone. At the hidden prompt enter the private key below. Then paste the function starting with mg_send.</p>
        {token?<label>Upload key <input type="password" readOnly value={token} onFocus={e=>e.target.select()}/> <button className="preset" onClick={()=>navigator.clipboard.writeText(token)}>Copy key</button></label>:<p>Key hidden after leaving this page. Existing transfers still work. Stop and restart to get a new key.</p>}
        <pre style={{whiteSpace:'pre-wrap',overflowWrap:'anywhere'}}>{command}</pre>
        <p>Replace the sample filenames with yours. Use simple filenames without spaces. Up to 25 files, 10 MB each. Matching names replace earlier versions.</p>
        <pre>mg_send energies.csv OSZICAR plot.png</pre>
        <p>For a running job, repeat every minute for up to one hour. Press Ctrl+C to stop.</p>
        <pre style={{whiteSpace:'pre-wrap'}}>for i in {'{1..60}'}; do mg_send OSZICAR; sleep 60; done</pre>
      </details>
      <div className="presets">{state.names.map(n=><button className="preset" key={n} aria-pressed={n===current} onClick={()=>choose(n)}>{n}</button>)}</div>
      {file&&<FileResult key={current+state.revision} file={file}/>}
    </>}
  </section>;
}

export function TuringResults({moduleId}){
  const [files,setFiles]=useState([]),[error,warn]=useState('');
  const [selected,select]=useState(0),[batch,reset]=useState(0);
  const job=React.useMemo(()=>new File([measured],'energies.csv',{type:'text/csv'}),[]);
  function read(list){
    const items=Array.from(list);
    if(items.length>25||items.some(f=>f.size>10000000||!(/\.(csv|tsv|json|png|jpe?g|webp|txt|log|out)$/i.test(f.name)||/^OSZICAR(\.\d+)?$/i.test(f.name))))
      return warn('Choose up to 25 supported files of 10 MB each. Extract archives first.');
    warn('');setFiles(items);select(0);reset(n=>n+1);
  }
  return <div className="stack-lg">
    <header className="page-head"><div><p className="eyebrow">Turing results</p><h1>{modules.find(m=>m.id===moduleId)?.title||'Calculations and figures'}</h1></div></header>
    <TuringSync/>
    <section className="card inset stack">
      <h2>Open calculation outputs</h2>
      <p>Choose files from one run. Images appear as figures. Select numeric columns to plot CSV or TSV data, or open OSZICAR for energy by step. Imports stay in this browser tab until you leave this page.</p>
      <label>Result files · CSV, TSV, JSON, OSZICAR, TXT, LOG, OUT, PNG, JPEG or WebP <input type="file" multiple onChange={e=>{read(e.target.files);e.target.value='';}}/></label>
      <div className="presets"><a href="#/jobs">Connected jobs and files</a><a href="https://ondemand.turing.wpi.edu/" target="_blank" rel="noreferrer">Open Turing</a></div>
      {error&&<p role="alert">{error}</p>}
    </section>
    {files.length>0&&<><h2>Imported results</h2><div className="presets">{files.map((f,i)=><button key={i} className="preset" aria-pressed={selected===i} onClick={()=>select(i)}>{f.name}</button>)}</div>
      <FileResult key={batch+'-'+selected} file={files[selected]}/></>}
    <details open={!files.length}><summary><strong>Verified run · EOS · Al₄ · Slurm 2875679</strong></summary>
      <p>VASP PBE · 5 converged calculations · 19 seconds · lowest sampled energy −15.06366937 eV at 65.89 Å³. Saved results from Turing, independent of your imports.</p>
      <FileResult file={job}/>
    </details>
  </div>;
}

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
        <p className="muted">Masgent brings structure preparation, DFT input generation, machine-learning interatomic potentials and property modelling into a single workspace, with a dedicated viewer for Turing calculations and figures.</p>
        <div className="hero-actions">
          <a className="btn btn-primary" href="#/explorer"><Icon name="atom" size={16} /> Explore materials</a>
          <a className="btn btn-ghost" href="#/turing"><Icon name="folder" size={16} /> Turing results</a>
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
      <Stat icon="clock" label="In progress" value={active} hint={active ? 'Running or queued' : 'Queue idle'} live={active > 0} onClick={() => navigate('jobs')} />
    </section>

    <section>
        <div className="section-head"><h2>Simulation modules</h2><a href="#/help" className="link-quiet">How it works <Icon name="chevron" size={14} /></a></div>
        <div className="tool-group-grid">
          {modules.map((m,i)=>{
            const tool=catalog.tools.find(t=>t.id===m.id);
            if(!tool)return null;
            return <div key={m.id} className={'group-card card cat-'+i%7}>
              <span className={'group-icon tone-'+i%7}>{String(i+1).padStart(2,'0')}</span>
              <h3><a href={'#/tools/'+tool.page+'/'+m.id}>{m.title}</a></h3>
              <p>{m.description}</p>
              <div className="presets"><a className="group-meta" href={'#/tools/'+tool.page+'/'+m.id}>Open module →</a>
              <a href={'#/turing/'+m.id}>View results</a></div>
            </div>;
          })}
        </div>
    </section>

    <div className="dashboard-columns">
        <section className="card">
          <div className="section-head"><h2>Recent runs</h2><a href="#/results" className="link-quiet">View all</a></div>
          {runs.length ? <ul className="recent-list">
            {runs.slice(0, 6).map(run => <li key={run.run_id}><a href={'#/results/' + encodeURIComponent(run.run_id)}>
              <span className="recent-title">{run.label || run.tool_title}<small>{formatDate(run.created)}</small></span>
              <StatusBadge status={run.status} />
            </a></li>)}
          </ul> : <EmptyState icon="folder" title="No runs yet"><p className="muted">Completed calculations will appear here. Choose a module and load a preset to begin.</p></EmptyState>}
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

function Capability({ ok, label, detail }) {
  return <li className={ok ? 'ok' : 'off'}><span className="cap-dot"><Icon name={ok ? 'check' : 'close'} size={12} /></span>
    <span>{label}<small>{detail}</small></span></li>;
}
