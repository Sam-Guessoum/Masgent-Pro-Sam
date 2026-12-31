import { RunDetail } from './library.jsx';
import { MaterialsExplorer } from '../materials.jsx';
import { MlpBenchmark } from '../benchmark.jsx';
import React, { useEffect, useMemo, useRef, useState } from 'react';
import { api, encodeFile } from '../api.js';
import { useWorkspace } from '../context.js';
import { AimdPanel } from './aimd.jsx';
import { NebPanel } from './neb.jsx';
import { WORKFLOW_EXAMPLES, WorkflowExamples } from './workflowexamples.jsx';
import { ApiKeyForm } from './apikey.jsx';
import { DosBandRunPanel, isDosBandTool } from '../analysis.jsx';
import { DropZone, EmptyState, Icon, Markdown, groupIcons, navigate, runtimeLabels, useToast } from '../ui.jsx';

const PREFILL_KEY = 'masgent-prefill';
export function prefillTool(tool, values) {
  sessionStorage.setItem(PREFILL_KEY, JSON.stringify({ tool, values }));
}

let structureIndex = null;
function useStructureIndex() {
  const [index, setIndex] = useState(structureIndex);
  useEffect(() => {
    if (structureIndex) return;
    api('/structures').then(items => {
      structureIndex = Object.fromEntries(items.map(item => [item.name, item]));
      setIndex(structureIndex);
    }).catch(() => {});
  }, []);
  return index || {};
}

export function ToolsPage({ page, toolId }) {
  const { groups } = useWorkspace();
  const group = groups.find(item => item.page === page) || groups[0];
  const tool = group?.tools.find(item => item.id === toolId) || group?.tools.find(item => !item.unavailable) || group?.tools[0];
  if (!group || !tool) return <EmptyState icon="alert" title="Module not found"><a href="#/">Back to dashboard</a></EmptyState>;

  const sections = [];
  for (const item of group.tools) {
    let section = sections.find(entry => entry.name === item.section);
    if (!section) sections.push(section = { name: item.section, tools: [] });
    section.tools.push(item);
  }

  return <div className="stack-lg">
    <header className="page-head">
      <span className="page-icon"><Icon name={groupIcons[group.page] || 'sparkle'} size={22} /></span>
      <div><p className="eyebrow">Simulation module</p><h1>{tool.title}</h1>
        <p className="muted">{group.tools.length} tools · {group.tools.filter(item => !item.unavailable).length} available on this server</p></div>
    </header>
    <div className="tools-layout">
      <nav className="tool-list card" aria-label={group.title + ' tools'}>
        {sections.map(section => <div key={section.name} className="tool-section">
          <p className="tool-section-name">{section.name}</p>
          {section.tools.map(item => <a key={item.id} href={`#/tools/${group.page}/${encodeURIComponent(item.id)}`}
            className={'tool-item' + (item.unavailable ? ' is-locked' : '')} aria-current={item.id === tool.id ? 'true' : undefined}>
            <span className="tool-item-title">{item.title}</span>
            <span className="tool-item-meta">{item.unavailable ? <><Icon name="alert" size={12} /> Needs setup</> : runtimeLabels[item.runtime] || item.runtime}</span>
          </a>)}
        </div>)}
      </nav>
      <ToolPanel key={tool.id} tool={tool} />
    </div>
  </div>;
}

const AIMD_TOOL = 'generate_vasp_workflow_of_aimd';
// Tools whose page can also build a job and submit it to the cluster.
const CLUSTER_PANELS = { [AIMD_TOOL]: AimdPanel, generate_vasp_workflow_of_neb: NebPanel };

const qLinks = {
  generate_surface_slab_from_poscar: 4, generate_interface_from_poscars: 6, generate_sqs_from_poscar: 3,
  generate_vasp_poscar_with_vacancy_defects: 1, generate_vasp_poscar_with_interstitial_defects: 1,
  generate_vasp_poscar_with_substitution_defects: 1,
  generate_vasp_workflow_of_eos: 0, analyze_vasp_workflow_of_eos: 0,
  generate_vasp_workflow_of_elastic_constants: 0, analyze_vasp_workflow_of_elastic_constants: 0,
};

const models = [
 ['Near-equilibrium energy','Volume (Å³)','Energy (eV)','Cell volume (Å³)|Bulk modulus (GPa)|Minimum energy (eV)',[16,120,-5],'Quadratic expansion near equilibrium at fixed temperature. Supply a relaxed volume and a measured or fitted bulk modulus.'],
 ['Defect energy','Fermi level (eV)','Formation energy (eV)','Formation energy at VBM (eV)|Integer charge|Band gap (eV)',[1.7,-1,2],'Adds charge times Fermi level to the corrected formation energy at the valence band maximum.'],
 ['Reaction free energy','Temperature (K)','ΔG (kJ/mol)','ΔH (kJ/mol)|ΔS (J/mol/K)',[-95,-82],'Uses ΔG = ΔH − TΔS with constant enthalpy and entropy. Negative values favor products at the specified reference conditions.'],
 ['Binary pair mismatch','Atomic fraction','Absolute error','Fraction of species A (0–1)|Measured pair correlation (−1 to 1)',[0.35,0.15],'Compares a measured ±1 spin correlation with the random binary target (2x − 1)². The curve varies composition at fixed measured correlation.'],
 ['Mean adsorption energy','Adsorbates','eV per adsorbate','Covered slab (eV)|Clean slab (eV)|Reference per adsorbate (eV)|Adsorbate count',[-114,-100,-5,2],'Subtract the clean slab and adsorbate reference energies from the covered slab energy. Use compatible cells and settings.'],
 ['Average insertion voltage','Transferred electrons','Voltage (V)','Initial energy (eV)|Final energy (eV)|Metal per atom (eV)|Inserted atoms',[-20,-26,-2,1],'Monovalent insertion at 0 K. Uses the negative insertion energy per electron with a metal reference. Match host cell sizes.'],
 ['Work of adhesion','Total area (Å²)','Adhesion (J/m²)','Separated slabs combined (eV)|Joined cell (eV)|Total interface area (Å²)',[-90,-96,48],'Divides the energy gained by joining slabs by total interface area. Multiply the cell face area by the number of equivalent interfaces.']
];

function saveText(name,text,type) {
  const a=document.createElement('a');
  a.href=URL.createObjectURL(new Blob([text],{type})); a.download=name; a.click();
  setTimeout(()=>URL.revokeObjectURL(a.href),1000);
}

function Chart({points,title,x,y}) {
  const ref=useRef(null);
  const xs=points.map(p=>p[0]), ys=points.map(p=>p[1]);
  const axis=(vs,i)=>Math.min(...vs)+(Math.max(...vs)-Math.min(...vs))*i/4;
  const pos=(v,vs)=>axis(vs,4)===axis(vs,0) ? 0.5 : (v-axis(vs,0))/(axis(vs,4)-axis(vs,0));
  const fmt=v=>Number(v.toPrecision(5));
  return <div>
    <svg ref={ref} xmlns="http://www.w3.org/2000/svg" viewBox="0 0 640 335" width="100%" role="img" aria-label={title} style={{background:'#f8fafc',borderRadius:12}}>
      <rect width="640" height="335" fill="#f8fafc"/>
      <g fontFamily="sans-serif" fill="#18334a" fontSize="13">
        <text x="24" y="28" fontWeight="bold">{title}</text><text x="24" y="52">{y}</text>
        {[0,1,2,3,4].map(i=><g key={i}>
          <path stroke="#d5e1ec" d={'M105 '+(265-48*i)+' H585'}/>
          <text x="95" y={269-48*i} textAnchor="end">{fmt(axis(ys,i))}</text>
          <text x={105+i*120} y="287" textAnchor="middle">{fmt(axis(xs,i))}</text>
        </g>)}
        <text x="345" y="316" textAnchor="middle">{x}</text>
        <polyline fill="none" stroke="#087e85" strokeWidth="2" points={points.map(([a,b])=>[105+480*pos(a,xs),265-192*pos(b,ys)].join(',')).join(' ')}/>
        {points.map(([a,b],i)=><circle key={i} cx={105+480*pos(a,xs)} cy={265-192*pos(b,ys)} r="4" fill="#2454b4"><title>{fmt(a)} · {fmt(b)}</title></circle>)}
      </g>
    </svg>
    <div className="presets"><button className="preset" type="button" onClick={()=>saveText('plot.svg',ref.current.outerHTML,'image/svg+xml')}>Download plot</button>
    <button className="preset" type="button" onClick={()=>saveText('points.csv',[x+','+y,...points.map(p=>p.slice(0,2).join(','))].join('\n'),'text/csv')}>Download CSV</button></div>
  </div>;
}

function EnergyPanel({file}) {
  const [result,set]=useState(null),[error,warn]=useState(''),[busy,wait]=useState(false);
  async function execute(mode,csv){
    wait(true);warn('');
    try {
      if(csv){
        if(csv.size>100000) throw Error('Select the energies.csv produced by your job.');
        const [header,...lines]=(await csv.text()).trim().split(/\r?\n/);
        const points=lines.map(line=>line.split(',').map(v=>v.trim()?Number(v):NaN));
        if(header!=='volume_A3,energy_eV'||![1,5].includes(points.length)||points.some(p=>p.length!==2||!p.every(Number.isFinite)||p[0]<=0))
          throw Error('Expected a complete single-point or five-volume energies.csv.');
        set({title:'VASP · imported PBE energies',points});
      } else {
        const data=await api('/cell-energy',{mode,filename:file.name,upload:await encodeFile(file)});
        if(data.reason) throw Error(data.reason);
        if(data.script) saveText('masgent-'+mode+'.slurm',data.script,'text/plain');
        else set({title:'EMT · estimated energy',points:data.points});
      }
    }catch(e){warn(e.message);}finally{wait(false);}
  }
  return <section className="card inset stack">
    <strong>Structure energy</strong>
    <p>Upload a crystal above to compute energies at fixed atomic positions. Compare energies only within the same method and composition.</p>
    <button className="btn btn-primary" type="button" disabled={!file||busy} onClick={()=>execute('emt')}>Instant · scan five volumes</button>
    <small>Effective medium theory for Al, Cu, Ag, Au, Ni, Pd and Pt · up to 64 atoms. Screening estimate only.</small>
    <details><summary>Advanced · VASP on Turing</summary>
      <p>Download a Slurm script. Review the PBE settings before running. These nonmagnetic static calculations use default elemental potentials, a 520 eV cutoff and 0.3 Å⁻¹ k-point spacing. Check convergence and spin requirements for your system.</p>
      <div className="presets">{['static','scan'].map(mode=><button type="button" className="preset" key={mode} disabled={busy||!file} onClick={()=>execute(mode)}>Download {mode==='static'?'single point':'five-volume scan'}</button>)}</div>
      <p>Upload the script through <a href="https://ondemand.turing.wpi.edu/" target="_blank" rel="noreferrer">WPI OnDemand</a>. In its directory run <code>sbatch masgent-scan.slurm</code> or <code>sbatch masgent-static.slurm</code>. The script uses $HOME/PBE54 or VASP_PP_PATH and requests four tasks for 30 minutes. Monitor with <code>squeue --me</code>.</p>
      <p>After completion download energies.csv from the pbe-JOBID folder. Import it below to plot the results.</p>
    </details>
    <button type="button" className="btn" disabled={busy} onClick={()=>{warn('');set({title:'Example · Al₄ · VASP PBE · Turing 2869639',points:[[61.93,-14.98982695],[63.91,-15.04208251],[65.89,-15.06366937],[67.86,-15.05615924],[69.84,-15.02245527]]});}}>View aluminum VASP example</button>
    <label>Import energies.csv <input type="file" accept=".csv" disabled={busy} onChange={e=>{const f=e.target.files[0];if(f)execute('',f);e.target.value='';}}/></label>
    {busy && <p role="status">Processing…</p>}{error && <p role="alert">{error}</p>}
    {result && <><Chart {...result} x="Cell volume (Å³)" y="Cell energy (eV)"/>
      <table><thead><tr><th>Å³</th><th>eV</th></tr></thead><tbody>{result.points.map(([v,e],i)=><tr key={i}><td>{v.toFixed(4)}</td><td>{e.toFixed(6)}</td></tr>)}</tbody></table></>}
  </section>;
}

function Calculator({index}) {
  const [crystal,setCrystal]=useState(null);
  const [title,x,y,fields,defaults,help]=models[index];
  const [values,set]=useState(defaults), [points,plot]=useState(null), [error,warn]=useState(''), [cell,load]=useState(null), [busy,wait]=useState(false);
  function update(i,v){set(values.map((a,j)=>i===j?v:a));plot(null);warn('');}
  async function run(file){
    wait(true);warn('');plot(null);
    try {
      if(file){setCrystal(null);load(null);load(await api('/q-cell',{filename:file.name,upload:await encodeFile(file)}));setCrystal(file);}
      else plot((await api('/q-calculate/'+index,{values:values.map(Number)})).points);
    } catch(e){warn(e.message);} finally {wait(false);}
  }
  return <div className="card inset stack">
    <strong>{title}</strong>
    <details><summary>About this tool</summary><p>{help}</p><p>Uses supplied values. A structure provides geometry and composition only. Obtain energies separately from consistent calculations.</p></details>
    <label>Inspect a POSCAR or CIF <input type="file" disabled={busy} onChange={e=>{const f=e.target.files[0];if(f)run(f);e.target.value='';}}/></label>
    {cell && <div>{cell.formula} · {cell.sites} sites · {cell.volume.toFixed(3)} Å³ · ab face {cell.area.toFixed(3)} Å²
      {index===0 && <button type="button" onClick={()=>update(0,cell.volume)}>Use volume</button>}
      {index===6 && <button type="button" onClick={()=>update(2,cell.area)}>Use one face</button>}
      {index===3 && Object.entries(cell.fractions).map(([el,v])=><button type="button" key={el} onClick={()=>update(0,v)}>Use {el} fraction</button>)}
    </div>}
    <EnergyPanel key={crystal ? crystal.name+crystal.lastModified : "empty"} file={crystal}/>
    <small>Illustrative starting values · replace with your inputs</small>
    <form className="stack" onSubmit={e=>{e.preventDefault();run();}}>
      {fields.split('|').map((f,i)=><label key={f}>{f} <input type="number" step="any" required disabled={busy} value={values[i]} onChange={e=>update(i,e.target.value)}/></label>)}
      <button className="btn btn-primary" disabled={busy}>{busy?'Working…':'Calculate'}</button>
    </form>
    {error && <p role="alert">{error}</p>}
    {points && <><strong>{y} · {points.length===1?points[0][1].toPrecision(6):Math.min(...points.map(p=>p[1])).toPrecision(5)+' to '+Math.max(...points.map(p=>p[1])).toPrecision(5)}</strong>
      {index===3 && <p>Selected mismatch {Math.abs((2*Number(values[0])-1)**2-Number(values[1])).toPrecision(5)}</p>}
      {points.length>1&&<Chart points={points} title={title} x={x} y={y}/>}</>}
  </div>;
}


const examples = [
 [[0,0],[200,-0.004],[400,-0.016],[600,-0.036],[800,-0.064],[1000,-0.1]],
 [[0.1,1.6],[0.4,1.15],[0.8,0.9],[1.2,1.05],[1.6,1.5]],
 [[300,-115],[500,-93],[700,-71],[900,-49],[1100,-27],[1300,-5]],
 [[16,0.21],[32,0.13],[48,0.09],[64,0.08],[96,0.046],[128,0.035]],
 [[0.125,-2.2],[0.25,-2.1],[0.5,-1.85],[0.75,-1.44],[1,-0.9]],
 [[0,4.2],[0.25,4.2],[0.25,3.9],[0.6,3.9],[0.6,3.55],[1,3.55]],
 [[1.5,-0.4],[1.8,1.1],[2,1.6],[2.2,1.4],[2.6,0.8],[3,0.35],[4,0.05]]
];

function contentURL(data,type){
  const bytes=Uint8Array.from(atob(data),c=>c.charCodeAt(0));
  return URL.createObjectURL(new Blob([bytes],{type}));
}
const materialLabels={
  encut:'Plane-wave cutoff (eV)',ediff:'Electronic tolerance (eV)',ediffg:'Force threshold (eV/Å)',sigma:'Smearing width (eV)',
  kpoint_spacing:'K-point spacing (Å⁻¹)',max_hkl:'Maximum Miller indices',max_inplane_strain:'In-plane strain limit (fraction)',
  max_area:'Maximum area (Å²)',gaps:'Starting gaps (Å)',registry_grid:'Registry grid',nedos:'DOS points',
  min_slab_thickness:'Minimum slab thickness (Å)',min_vacuum_size:'Vacuum (Å)',vacuum:'Vacuum (Å)',
  min_OO_distance_A:'Minimum O–O spacing (Å)',chgdiff:'Charge-density difference',dense_dos:'Dense DOS',
  max_n:'Maximum coverage count',n_steps:'Monte Carlo steps',height:'Adsorption height (Å)',relax_top_n:'Sites to relax'
};
function SetupFields({preset,values,onEdit,disabled}){
  return <details><summary>Edit workflow settings · {Object.keys(values).length} parameters</summary>
    <p>Use comma-separated values for grids and lists. The controller checks compatibility with the material before submission.</p>
    {Array.from(new Set(Object.keys(values).map(k=>k.split('.')[0]))).map(g=><fieldset key={g} disabled={disabled} style={{border:'1px solid #8495ac55',borderRadius:12,marginBlock:10,minWidth:0}}>
      <legend>{g.replaceAll('_',' ').toUpperCase()}</legend>
      <div style={{display:'grid',gap:12,gridTemplateColumns:'repeat(auto-fit,minmax(min(210px,100%),1fr))'}}>
      {Object.entries(values).filter(([k])=>k.startsWith(g+'.')).map(([k,v])=>{
        const f=k.split('.')[1],orig=preset.values[k],bounds=preset.bounds[k];
        return <label className="stack" key={k} title={k}>{materialLabels[f]||f.replaceAll('_',' ')}
          {typeof orig==='boolean'?<input type="checkbox" checked={v} onChange={e=>onEdit(k,e.target.checked)}/>:
          <input style={{maxWidth:'100%'}} type={Array.isArray(orig)?'text':'number'} min={bounds[0]} max={bounds[1]} step="any" value={String(v)} onChange={e=>onEdit(k,e.target.value)}/>}
        </label>;
      })}</div>
    </fieldset>)}
  </details>;
}
const actions21={start:'Start reviewed workflow',resume:'Resume workflow',migration:'Run migration probes',screen:'Screen adsorption sites',promote:'Promote selected sites',coverage:'Relax coverage series',coverage_static:'Run coverage statics',coverage_analysis:'Analyze coverage',electronic:'Analyze electronic structure',charge:'Submit charge references',charge_analysis:'Analyze charge density',thickness:'Test slab thickness',figures:'Generate available figures',postprocess:'Postprocess charge and DOS'};
function MaterialsSession({kind,session,refresh,report,onCheck,canCheck}){
  const key=useRef(null),[existing,setId]=useState(''),[pending,set]=useState(false);
  const s=session||{},mine=s.kind===kind,ready=s.material&&s.online&&s.worker==='ready';
  async function send(url,data){
    set(true);report('');
    try{await api(url,data);await refresh();}catch(e){report(e.message);}finally{set(false);}
  }
  const action=a=>{
    if(actions21[a]&&!window.confirm(actions21[a]+' for '+s.run+'? This may submit new jobs to your Turing allocation. Check the report and settings before continuing.'))return;
    send('/material-action',{action:a,run:s.run,approve:true,kind,id:existing.trim()});
  };
  return <details open={!!s.material}>
    <summary>Turing execution · {s.material?s.worker:'pair a materials worker'}</summary>
    <div className="stack">
      <p>A private materials worker must be running on Turing. Preflight checks the uploaded inputs without submitting simulations. Review each stage before proceeding. A connection expires after one hour. Keep your run ID to reopen it with a new worker on the same account.</p>
      {!s.active?<div className="presets"><label>Materials pairing key <input ref={key} type="password" autoComplete="off"/></label>
        <button disabled={pending} className="btn" onClick={()=>send('/turing/link',{key:key.current.value.trim()})}>Pair materials worker</button></div>:
        <>{!s.material&&<p>Waiting for a materials worker. Other active sessions must be cleared before pairing.</p>}
        {s.material&&<><strong>{s.online?'Connected':'Waiting for heartbeat'} · {Math.ceil(s.remaining/60)} min left</strong>
        <button className="btn" disabled={pending||!ready||!canCheck} onClick={onCheck}>Run Turing preflight</button>
        <div className="presets"><input aria-label="Previous run ID" placeholder="Previous run ID" value={existing} onChange={e=>setId(e.target.value)}/>
        <button className="btn" disabled={!ready||pending||!/^[a-f0-9]{24}$/.test(existing.trim())} onClick={()=>action('attach')}>Reopen run</button></div>
        {s.run&&<p>Active {s.kind} run · <code>{s.run}</code></p>}
        {mine&&s.run&&<>
          <p>Actions apply to the active run. Changes to the form require a new preflight.</p>
          <pre style={{whiteSpace:'pre-wrap',overflowWrap:'anywhere',maxHeight:350,overflow:'auto'}}>{s.report||'Waiting for the cluster report…'}</pre>
          <div className="presets">
          {['status','collect',...(s.checked&&!s.started?['start']:[]),...(s.started?(kind==='Surface'?['resume','migration','screen','promote','coverage','coverage_static','coverage_analysis','electronic','charge','charge_analysis','thickness','figures']:['resume','postprocess','figures']):[])].map(a=>
          <button className="btn" key={a} disabled={!ready||pending} onClick={()=>action(a)}>{actions21[a]||(a==='status'?'Check progress':'Retrieve results')}</button>)}</div>
          <a href="#/results">View returned files in Results library ({s.names?.length||0})</a>
        </>}</>}
        <button className="btn" disabled={pending} onClick={()=>{if(window.confirm('Clear temporary files and disconnect? Running Slurm jobs continue.'))send('/turing/pair',{stop:true});}}>Disconnect and clear session</button></>}
    </div>
  </details>;
}

function MaterialPanels({index}){
  const surface=index===4,kind=surface?'Surface':'interface';
  const names=surface?['FeCoCrNi_FCC_111_O','MoNbTaVW_BCC_110_O']:['Al_MgAl2Cu','Al_MgO'];
  const [option,setOption]=useState(0),[pictures,setPictures]=useState([]),[message,error]=useState('');
  const [output,setOutput]=useState(null),[busy,wait]=useState(false),[plan,review]=useState(null);
  const [files,pick]=useState({}),[ads,change]=useState('O_ox');
  const roles=surface?['Bulk']:['Lower','Upper'];
  const [galleryError,fail]=useState('');
  const match=surface?/^(coverage_energies|coverage_manifest|electronic_structure(_adsorbate)?|migration_results|screen_energies|adsorption_energies|thickness_convergence|surface_energies|coverage_structure)\.csv$/:/^(B1_gamma_surface|B7_interlayer_relaxation|B8_charge_density_difference_candidate_\d+|B9_interface_pdos_candidate_\d+|adhesion_results_(screen|final))\.csv$/;
  useEffect(()=>{let live=true;api('/example-figures').then(d=>{if(live)setPictures(d.items.filter(p=>p.module===(surface?6:8)));}).catch(e=>{if(live)fail(e.message);});return ()=>{live=false;};},[surface]);
  useEffect(()=>()=>{if(output){for(const f of output.files)URL.revokeObjectURL(f.url);URL.revokeObjectURL(output.url);}},[output]);
  useEffect(()=>()=>{if(plan)URL.revokeObjectURL(plan.url);},[plan]);
  const [preset,loadPreset]=useState(null),[values,update]=useState({}),[mag,setMag]=useState('auto'),[cell,setCell]=useState('');
  const [session,setSession]=useState(null);
  function reset(p){
    update(p.values);change(p.defaultAds);setMag('auto');setCell('');review(null);error('');
  }
  async function refresh(){setSession(await api('/turing/results'));}
  useEffect(()=>{
    let active=true;
    api('/material-defaults/'+kind).then(p=>{if(active){loadPreset(p);reset(p);}}).catch(e=>error(e.message));
    const poll=()=>refresh().catch(()=>setSession(null));poll();
    const timer=setInterval(poll,8000);return ()=>{active=false;clearInterval(timer);};
  },[kind]);
  async function prepare(preflight=false){
    wait(true);error('');review(null);
    try{
      const inputs=await Promise.all(roles.map(async r=>({filename:files[r].name,upload:await encodeFile(files[r])})));
      const parse=(v,k)=>{if(String(v).trim()===''||!Number.isFinite(Number(v)))throw Error('Check '+k);return Number(v);};
      const list=(v,k)=>String(v).split(',').map(x=>parse(x,k));
      const settings=Object.fromEntries(Object.entries(values).map(([k,v])=>[k,typeof v==='boolean'?v:Array.isArray(preset.values[k])?list(v,k):parse(v,k)]));
      if(preflight&&session?.run&&!window.confirm('Start a new review and clear session copies? Save the previous run ID first.'))return;
      const d=await api('/material-review/'+kind,{inputs,adsorbate:ads,settings,magnet:mag,cell:cell.trim()?list(cell,'facet and repeats'):null,preflight});
      if(preflight)await refresh();
      review({...d.plan,url:contentURL(d.archive,'application/zip')});
    }catch(e){error(e.message);}finally{wait(false);}
  }
  async function generate(list){
    wait(true);error('');setOutput(null);
    try{
      let tables;
      if(list){
        tables={};let size=0;
        for(const f of list.filter(f=>match.test(f.name))){
          if(tables[f.name]!=null)throw Error('Choose one run at a time. Duplicate '+f.name);
          size+=f.size;
          if(f.size>3000000||size>10000000)throw Error('Use tables under 3 MB each and 10 MB total.');
          tables[f.name]=await f.text();
        }
        if(!Object.keys(tables).length)throw Error('No supported result tables found. See the required file names below.');
      }
      const data=await api('/material-panels/'+((surface?0:2)+option),{tables});
      const converted=data.files.map(f=>({name:f.name,url:contentURL(f.content,f.name.endsWith('.png')?'image/png':f.name.endsWith('.pdf')?'application/pdf':'text/csv')}));
      setOutput({files:converted,notes:data.notes,url:contentURL(data.archive,'application/zip'),source:list?'Uploaded results':names[option].replaceAll('_',' ')+' · example data'});
    }catch(e){error(e.message);}finally{wait(false);}
  }
  const originals=pictures.filter(f=>f.path.startsWith('examples/'+names[option]+'/'));
  const plots=output?.files.filter(f=>f.name.endsWith('.png'))||[];
  return <>
    <section className="card inset stack">
      <h3>{surface?'Review a bulk structure':'Review two interface structures'}</h3>
      <p>Choose ordered POSCAR or CIF files with up to 128 sites each. Review prepares normalized inputs. Full simulations require cluster validation and approval.</p>
      {roles.map(role=><label key={role}>{role} structure <input type="file" disabled={busy} onChange={e=>{pick({...files,[role]:e.target.files[0]});review(null);}}/></label>)}
      {preset&&<>
        <p>Workflow defaults · {preset.version.slice(0,7)} · Scientific settings can be changed below. Resource limits and licensed potential paths are managed on Turing.</p>
        {surface&&<>
          <label>Adsorbate <select disabled={busy} value={ads} onChange={e=>{change(e.target.value);review(null);}}>{preset.adsorbates.map(a=><option key={a}>{a}</option>)}</select></label>
          <label>Facet and repeats (optional) <input value={cell} disabled={busy} placeholder="h,k,l,n1,n2,n3" onChange={e=>{setCell(e.target.value);review(null);}}/></label>
          <small>Leave blank for the controller’s cell selection. The native slab builder supports FCC, BCC and HCP. Verify site types for nonstandard facets.</small></>}
        <label>Magnetic order <select disabled={busy} value={mag} onChange={e=>{setMag(e.target.value);review(null);}}>
          <option value="auto">Automatic check</option><option value="fm">Ferromagnetic</option><option value="afm">Antiferromagnetic</option><option value="nm">Nonmagnetic</option></select></label>
        <SetupFields preset={preset} values={values} disabled={busy} onEdit={(k,v)=>{update({...values,[k]:v});review(null);}}/>
        <div className="presets"><button className="btn" disabled={busy} onClick={()=>reset(preset)}>Reset workflow defaults</button>
        <button className="btn btn-primary" disabled={busy||roles.some(r=>!files[r])} onClick={()=>prepare()}>Prepare structure review</button></div>
      </>}
      <MaterialsSession kind={kind} session={session} refresh={refresh} report={error} onCheck={()=>prepare(true)} canCheck={!!preset&&!busy&&roles.every(r=>files[r])}/>
      {plan&&<><strong>{plan.status}</strong>{plan.structures.map(s=><p key={s.role}>{s.role} · {s.formula} · {s.sites} sites · {s.volume} Å³</p>)}
        <details><summary>Reviewed settings</summary><pre style={{overflow:"auto"}}>{JSON.stringify({settings:plan.settings,cell:plan.cell,adsorbate:plan.adsorbate},null,2)}</pre></details><p>{plan.stages.join(' → ')}</p><a href={plan.url} download={kind+'-inputs.zip'}>Download reviewed structures and plan</a></>}
      {message&&<p role="alert">{message}</p>}
    </section>
    <section className="card inset stack">
      <h3>Generate figures from results</h3>
      <p>{surface?'Rebuild coverage and electronic panels with the original plotting routines. Explore site screening, migration, adsorption and thickness trends.':'Rebuild the original B1 registry map and plot layer displacement, charge redistribution and orbital spectra.'} This plots existing calculation data.</p>
      <div className="presets">{names.map((n,i)=><button key={n} disabled={busy} className="preset" aria-pressed={i===option} onClick={()=>{setOption(i);setOutput(null);error('');}}>{n.replaceAll('_',' ')}</button>)}</div>
      <button className="btn btn-primary" disabled={busy} onClick={()=>generate(null)}>{busy?'Processing…':'Generate figures from example tables'}</button>
      <details><summary>Generate from your own run</summary><p>Only matching CSVs are sent to the server. Choose one run folder or select individual tables.</p>
      <p>{surface?'coverage_energies.csv, coverage_manifest.csv, electronic_structure.csv, electronic_structure_adsorbate.csv, coverage_structure.csv, adsorption_energies.csv, screen_energies.csv, migration_results.csv, surface_energies.csv, thickness_convergence.csv':'B1_gamma_surface.csv or adhesion_results_screen.csv with optional adhesion_results_final.csv, B7_interlayer_relaxation.csv, B8_charge_density_difference_candidate_*.csv, B9_interface_pdos_candidate_*.csv'}</p>
      <label>Run folder <input type="file" multiple webkitdirectory="" disabled={busy} onChange={e=>{generate([...e.target.files]);e.target.value='';}}/></label>
      <label>Result tables <input type="file" multiple accept=".csv" disabled={busy} onChange={e=>{generate([...e.target.files]);e.target.value='';}}/></label></details>
      {output&&<><div className="section-head"><strong>{output.source} · {plots.length} plots</strong>{plots.length>0&&<a download={kind+'-figures.zip'} href={output.url}>Download figures (ZIP)</a>}</div>
        {output.notes.map(n=><small key={n}>{n}</small>)}
        {plots.map(f=><div className="stack" key={f.name}><strong>{f.name.slice(0,-4).replaceAll('_',' ')}</strong>
          <a href={f.url} target="_blank" rel="noreferrer"><img width="100%" src={f.url} alt={f.name}/></a>
          <div className="presets">{output.files.filter(a=>a.name.slice(0,-4)===f.name.slice(0,-4)).map(a=><a key={a.name} href={a.url} download={a.name}>Download {a.name.slice(-3).toUpperCase()}</a>)}</div></div>)}
      </>}
      <details><summary>Original figures · {originals.length} available for {names[option].replaceAll('_',' ')}</summary>
      <p>These include views requiring raw structures or charge grids beyond the CSV tables.</p>
      {galleryError&&<p role="alert">{galleryError}</p>}
      {originals.map(f=><figure key={f.id}><figcaption>{f.path.split('/').pop()}</figcaption><img loading="lazy" width="100%" alt={f.path} src={'./api/example-figures/'+f.id}/><a href={'./api/example-figures/'+f.id} download={f.path.split('/').pop()}>Download figure</a></figure>)}</details>
    </section>
  </>;
}

function QResults({ tool }) {
  const { catalog } = useWorkspace();
  const index = tool.qIndex ?? qLinks[tool.id];
  const spec = catalog.tools.find(t => t.qIndex === index);
  const [figure, choose] = useState(tool.id.includes('elastic_constants') ? 3 : 1);
  const [failed, fail] = useState(false);
  const [result, show] = useState(null);
  const [error, warn] = useState('');
  const [busy, wait] = useState(false);
  const [group, select] = useState(0);
  const path = '/q-results/' + index;
  const image = './api' + path + '/' + figure;
  const json = spec.files[0].endsWith('.json');
  async function read(file) {
    wait(true); warn(''); show(null); select(0);
    try {
      if (file && file.size > 2000000) throw Error('Select a file under 2 MB.');
      let text;
      if (file) text = await file.text();
      else {
        const response = await fetch('./api' + path + '/0');
        if (!response.ok) throw Error((await response.json()).error);
        text = await response.text();
      }
      show({ ...await api(path, { text }), source: file ? file.name : spec.files[0].split('/').pop() });
    } catch (e) { warn(e.message); } finally { wait(false); }
  }
  const points = result?.series[group].points || [];
  return <details className="card inset" open={tool.qIndex != null || !!tool.unavailable}>
    <summary><strong>Examples{spec.examplesEnabled && !failed ? ' · '+spec.label : ''}</strong></summary>
    <div className="stack">
      {spec.examplesEnabled && <div className="presets">{spec.files.slice(1).map((f,i) =>
        <button type="button" className="preset" key={f} aria-pressed={figure === i+1}
          onClick={() => { choose(i+1); fail(false); }}>{f.split('/').pop().replace('.png','').replaceAll('_',' ')}</button>)}</div>}
      {spec.examplesEnabled && !failed ? <><img key={image} alt={spec.label} width="100%" loading="lazy" src={image} onError={() => fail(true)} /><a href={image} download={spec.files[figure].split('/').pop()}>Download figure</a></> :
        <Chart title={'Illustrative example · '+spec.title} x={spec.x} y={spec.y} points={examples[index]}/>}
      <p>Plot {spec.y} against {spec.x} from {json ? 'a JSON array with name and temperature_profile for each reaction' : 'a CSV with these column names'}.</p>
      {spec.examplesEnabled && <button type="button" className="btn" disabled={busy} onClick={() => read(null)}>{busy ? 'Reading…' : 'Analyze example'}</button>}
      <label>Analyze your results on this server <input type="file" disabled={busy} accept={json ? '.json' : '.csv'}
        onChange={e => { const f=e.target.files[0]; if(f) read(f); e.target.value=''; }} /></label>
      {error && <p role="alert">{error}</p>}
      {result && <>
        <strong>{result.source} · {points.length} points · {result.skipped} skipped overall</strong>
        {json && <label>Reaction <select value={group} onChange={e=>select(Number(e.target.value))}>{result.series.map((s,i)=><option key={i} value={i}>{s.name}</option>)}</select></label>}
        <Chart points={points} title={spec.title} x={spec.x} y={spec.y}/>
        <details><summary>View data</summary><div style={{maxHeight:300,overflow:'auto'}}><table><thead><tr><th>Record / start</th><th>{spec.x}</th><th>{spec.y}</th></tr></thead>
          <tbody>{points.map(([a,b,id],i)=><tr key={i}><td>{id}</td><td>{a}</td><td>{b}</td></tr>)}</tbody></table></div></details>
      </>}
    </div>
  </details>;
}

function ToolPanel({ tool }) {
  if (tool.qIndex != null) return <section className="tool-panel card stack"><h2>{tool.title}</h2><p>{tool.description}</p>{[4,6].includes(tool.qIndex)&&<MaterialPanels key={tool.qIndex} index={tool.qIndex}/>}<Calculator index={tool.qIndex}/><QResults tool={tool} /></section>;
  return <StandardTool tool={tool} />;
}

function StandardTool({ tool }) {
  const catalogHasResults = useWorkspace().catalog.tools.some(t => t.qIndex != null);
  const [showHelp, setShowHelp] = useState(false);
  const [filesOnly, setFilesOnly] = useState(false);
  const ClusterPanel = CLUSTER_PANELS[tool.id];
  const onCluster = Boolean(ClusterPanel) && !filesOnly;
  return <section className="tool-panel card slide-in" aria-labelledby="tool-title">
    <div className="tool-panel-head">
      <div>
        <h2 id="tool-title">{tool.title}</h2>
        <p className="muted">{toolGuide[tool.id] || tool.description}</p>
      </div>
      {!onCluster && <div className="chips">
        <span className={'chip runtime-' + tool.runtime}><Icon name="clock" size={13} /> {runtimeLabels[tool.runtime] || tool.runtime}</span>
        {tool.cli && <span className="chip" title="Masgent CLI menu entry">CLI {tool.cli}</span>}
      </div>}
    </div>
    {ClusterPanel && !tool.local_unavailable && <div className="segmented" role="radiogroup" aria-label="Where to run">
      <button type="button" role="radio" aria-checked={!filesOnly} onClick={() => setFilesOnly(false)}>Run on the cluster</button>
      <button type="button" role="radio" aria-checked={filesOnly} onClick={() => setFilesOnly(true)}>Generate VASP files only</button>
    </div>}
    {(tool.help || toolGuide[tool.id] || tool.description) && !onCluster && <div className={'help-box' + (showHelp ? ' open' : '')}>
      <button type="button" className="help-toggle" aria-expanded={showHelp} onClick={() => setShowHelp(!showHelp)}>
        <Icon name="info" size={16} /> About this tool <Icon name="chevron" size={14} className="chev" />
      </button>
      <div className="help-body"><div><Markdown text={tool.help || toolGuide[tool.id] || tool.description} /></div></div>
    </div>}
    {tool.unavailable && tool.id === 'generate_vasp_poscar' ? <div className="card inset"><ApiKeyForm /></div> : null}
    {tool.unavailable && tool.id !== 'generate_vasp_poscar' ? <div className="alert alert-warning"><Icon name="alert" size={18} />
      <div><strong>This tool needs server setup.</strong><p>{tool.unavailable}</p><a href="#/system">Check system status</a></div></div> : null}
    {WORKFLOW_EXAMPLES[tool.id] ? <WorkflowExamples toolId={tool.id} fallback={<ReferenceFigures tool={tool} />} />
      : qLinks[tool.id] != null && catalogHasResults ? <QResults tool={tool} /> : <ReferenceFigures tool={tool} />}
    {tool.id === "run_simulation_using_mlps" && <MlpBenchmark />}
    {onCluster ? <ClusterPanel /> : !tool.unavailable && <ToolForm tool={tool} />}
  </section>;
}

function defaultsFor(tool, examples, material) {
  const paired = tool.fields.filter(f => f.kind === 'structure').length > 1;
  const pair = paired && tool.presets?.[0]?.values;
  return Object.fromEntries(tool.fields.map(field => {
    if (field.kind === 'structure') return [field.name, paired ? pair?.[field.name] || '' : material || examples[0] || ''];
    if (['folder', 'csv', 'file'].includes(field.kind)) {
      if (field.options?.length) {
        const preferred = field.name.startsWith('output') ? field.options.find(option => /output/i.test(option)) : null;
        return [field.name, preferred || field.options[0]];
      }
      return [field.name, ''];
    }
    if (field.kind === 'toggle' || field.type === 'bool') return [field.name, Boolean(field.default)];
    if (field.kind === 'sqs') return [field.name, field.default || {}];
    if (field.kind === 'defect_amount') return [field.name, field.default ?? 1];
    return [field.name, field.default ?? ''];
  }));
}

function isVisible(field, values) {
  if (field.name === 'custom_kppa') return values.accuracy_level === 'Custom';
  if (field.name === 'scale_factors' && 'task_type' in values) return values.task_type === 'eos';
  if (['temperature', 'md_steps', 'md_timestep'].includes(field.name) && 'task_type' in values) return values.task_type === 'md';
  if (['max_steps', 'fmax'].includes(field.name)) return values.task_type !== 'md';
  if (field.name === 'kpoint_levels') return values.test_type !== 'encut';
  if (field.name === 'encut_levels') return values.test_type !== 'kpoints';
  return true;
}

function ToolForm({ tool }) {
  const { catalog, material, refreshRuns, reportError } = useWorkspace();
  const toast = useToast();
  const structures = useStructureIndex();
  const [values, setValues] = useState(() => {
    const base = defaultsFor(tool, catalog.examples, material);
    try {
      const saved = JSON.parse(sessionStorage.getItem(PREFILL_KEY) || 'null');
      if (saved?.tool === tool.id) {
        sessionStorage.removeItem(PREFILL_KEY);
        return { ...base, ...saved.values };
      }
    } catch { /* ignore malformed prefill */ }
    return base;
  });
  const [browse, setBrowse] = useState(null);
  const [runId, setRunId] = useState('');
  const [uploads, setUploads] = useState({});
  const [label, setLabel] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [activePreset, setActivePreset] = useState('');
  const set = (name, value) => { setValues(previous => ({ ...previous, [name]: value })); setActivePreset(''); };
  const fields = tool.fields.filter(field => isVisible(field, values));

  function applyPreset(preset) {
    setValues({ ...defaultsFor(tool, catalog.examples, material), ...preset.values });
    setUploads({});
    setError('');
    setActivePreset(preset.name);
  }

  async function submit(event) {
    event.preventDefault();
    setError('');
    setBusy(true);
    try {
      const params = {};
      for (const field of fields) {
        const file = uploads[field.name];
        if (file) { params[field.name] = { filename: file.name, upload: await encodeFile(file) }; continue; }
        params[field.name] = coerce(field, values[field.name]);
      }
      const result = await api('/runs', { tool: tool.id, params, label: label.trim() });
      toast(`${tool.title} submitted.`, { tone: 'success' });
      refreshRuns();
      setRunId(result.run_id);
    } catch (err) {
      if (err.status === 401) reportError(err);
      else setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  const structureOf = name => {
    const field = tool.fields.find(item => item.kind === 'structure' && (item.name === name || !name));
    if (!field || uploads[field.name]) return null;
    return structures[values[field.name]] || null;
  };
  const hostElements = structureOf()?.elements?.join(',') || '';
  useEffect(() => {
    if (!hostElements) return;
    const symbols = hostElements.split(',');
    setValues(previous => {
      const next = { ...previous };
      let changed = false;
      for (const field of tool.fields) {
        if (field.kind === 'element_in_structure' && !symbols.includes(previous[field.name])) { next[field.name] = symbols[0]; changed = true; }
      }
      return changed ? next : previous;
    });
  }, [hostElements, tool]);

  return <>
  {browse && <section>
    <button className="btn btn-ghost" onClick={() => setBrowse(null)}>Back to inputs</button>
    <h3>Choose {browse.label}</h3>
    <MaterialsExplorer api={api} onError={reportError} useMaterial={id => {
      set(browse.name, id);
      setUploads(prev => ({ ...prev, [browse.name]: undefined }));
      setBrowse(null);
    }} />
  </section>}
  <div hidden={Boolean(browse)}><form className="tool-form"  onSubmit={submit} noValidate={false}>
    {tool.presets?.length > 0 && <div className="presets">
      <span className="presets-label"><Icon name="sparkle" size={14} /> Presets</span>
      {tool.presets.map(preset => <button key={preset.name} type="button" className="preset" aria-pressed={activePreset === preset.name}
        onClick={() => applyPreset(preset)}>{preset.name}</button>)}
    </div>}
    <div className="form-grid">
      {fields.map(field => <Field key={field.name} field={field} browse={() => setBrowse(field)} value={values[field.name]} set={value => set(field.name, value)}
        upload={uploads[field.name]} setUpload={file => setUploads(current => ({ ...current, [field.name]: file }))}
        examples={catalog.examples} material={material} structure={structureOf(field.structure_field)}
        structureElements={structureOf()?.elements} />)}
    </div>
    <div className="form-footer">
      <label className="field label-field">Run label <span className="optional">optional</span>
        <input type="text" maxLength={120} value={label} placeholder="e.g. Al vacancy, 2×2×2" onChange={event => setLabel(event.target.value)} />
      </label>
      <div className="form-actions">
        <button type="button" className="btn btn-ghost" onClick={() => { setValues(defaultsFor(tool, catalog.examples, material)); setUploads({}); setError(''); setActivePreset(''); }}>
          <Icon name="refresh" size={16} /> Reset
        </button>
        <button className="btn btn-primary" disabled={busy}>
          {busy ? <><span className="spinner spinner-light" /> Submitting…</> : <><Icon name="play" size={16} /> Run tool</>}
        </button>
      </div>
    </div>
    {error && <p className="alert alert-error shake" role="alert"><Icon name="alert" size={16} /> {error}</p>}
  </form></div>
  {runId && !browse && (isDosBandTool(tool.id) ? <DosBandRunPanel key={runId} runId={runId} api={api} catalog={catalog} onError={reportError} onRunsChanged={refreshRuns} /> : <RunDetail key={runId} runId={runId} onChanged={refreshRuns} />)}
  </>;
}

function coerce(field, value) {
  const numeric = ['int', 'float', 'number'].includes(field.type);
  if (field.kind === 'miller') return (Array.isArray(value) ? value : String(value).trim().split(/[\s,]+/)).map(Number);
  if (['list_float', 'list_int'].includes(field.kind)) {
    if (Array.isArray(value)) return value.map(Number);
    return String(value).trim().split(/[\s,;]+/).filter(Boolean).map(Number);
  }
  if (field.kind === 'toggle' || field.type === 'bool') return Boolean(value);
  if (numeric && value !== '' && value !== null) return Number(value);
  return value;
}

function Field({ field, browse, value, set, upload, setUpload, examples, material, structure, structureElements }) {
  const id = 'f-' + field.name;
  const hint = field.help && <small className="field-hint"><Markdown text={field.help} /></small>;
  const wide = ['textarea', 'sqs', 'structure', 'folder', 'csv'].includes(field.kind);
  let control;

  if (field.kind === 'structure' || field.kind === 'folder' || field.kind === 'csv' || field.kind === 'file') {
    let options = field.kind === 'structure' ? [...new Set([value, material, ...examples].filter(Boolean))] : field.options || [];
    const optionLabel = option => option === material && option.includes(':')
      ? `${option.slice(option.indexOf(':') + 1)} · ${option.split(':')[0].toUpperCase()} (from explorer)` : option;
    const accept = { structure: '.cif,.vasp,.poscar,.contcar,POSCAR,CONTCAR', folder: '.zip', csv: '.csv' }[field.kind];
    control = <div className="picker">
      {options.length > 0 && <select id={id} value={upload ? '' : value} disabled={Boolean(upload)} required={!upload && field.kind !== 'folder'}
        onChange={event => set(event.target.value)}>
        {upload && <option value="">Using uploaded file</option>}
        {!value && !upload && <option value="" disabled>Choose…</option>}
        {options.map(option => <option key={option} value={option}>{optionLabel(option)}</option>)}
      </select>}
      {field.kind === 'structure' && <button type="button" className="btn btn-ghost" onClick={browse}>Browse crystals</button>}
      {accept && <DropZone accept={accept} file={upload} onFile={setUpload} required={!options.length}
        label={{ structure: 'Upload POSCAR or CIF', folder: 'Upload VASP outputs (ZIP)', csv: 'Upload CSV' }[field.kind]} />}
    </div>;
  } else if (field.kind === 'segmented' && field.options?.length) {
    control = <div className="segmented" role="radiogroup" aria-labelledby={id + '-label'}>
      {field.options.map(option => <button key={option} type="button" role="radio" aria-checked={value === option}
        onClick={() => set(option)}>{field.labels?.[option] ?? option}</button>)}
    </div>;
  } else if (field.kind === 'toggle' || field.type === 'bool') {
    control = <button type="button" role="switch" id={id} aria-checked={Boolean(value)} className="switch" onClick={() => set(!value)}>
      <span className="switch-thumb" /><span className="switch-text">{value ? 'On' : 'Off'}</span>
    </button>;
  } else if (field.options?.length) {
    control = <select id={id} value={value} required onChange={event => set(event.target.value)}>
      {!value && <option value="" disabled>Choose…</option>}
      {field.options.map(option => <option key={option} value={option}>{field.labels?.[option] ?? option}</option>)}
    </select>;
  } else if (field.kind === 'element_in_structure' && structure?.elements?.length) {
    control = <div className="segmented">{structure.elements.map(symbol => <button key={symbol} type="button" role="radio"
      aria-checked={value === symbol} onClick={() => set(symbol)}>{symbol}</button>)}</div>;
  } else if (field.kind === 'element' || field.kind === 'element_in_structure') {
    control = <input id={id} type="text" required maxLength={2} pattern="[A-Z][a-z]?" placeholder="e.g. Mg" value={value}
      onChange={event => { const raw = event.target.value.replace(/[^A-Za-z]/g, ''); set(raw.charAt(0).toUpperCase() + raw.slice(1).toLowerCase()); }} />;
  } else if (field.kind === 'matrix3') {
    const diag = String(value || '1 0 0; 0 1 0; 0 0 1').split(';').map((row, i) => Number(row.trim().split(/\s+/)[i]) || 1);
    const update = (axis, n) => { const next = [...diag]; next[axis] = n; set(`${next[0]} 0 0; 0 ${next[1]} 0; 0 0 ${next[2]}`); };
    control = <div className="triplet">{['a', 'b', 'c'].map((axis, i) => <label key={axis} className="mini-field"><span>{axis} ×</span>
      <input type="number" min={1} max={4} step={1} required value={diag[i]} onChange={event => update(i, Number(event.target.value))} /></label>)}
      <span className="triplet-note">{diag.join(' × ')} = {diag[0] * diag[1] * diag[2]}× cell</span></div>;
  } else if (field.kind === 'miller') {
    const hkl = Array.isArray(value) ? value : String(value || '0 0 1').split(/[\s,]+/).map(Number);
    control = <div className="triplet">{['h', 'k', 'l'].map((axis, i) => <label key={axis} className="mini-field"><span>{axis}</span>
      <input type="number" min={-3} max={3} step={1} required value={hkl[i] ?? 0}
        onChange={event => { const next = [...hkl]; next[i] = Number(event.target.value); set(next); }} /></label>)}
      <span className="triplet-note">({hkl.join(' ')})</span></div>;
  } else if (field.kind === 'sqs') {
    control = <SqsEditor value={value} set={set} elements={structureElements} />;
  } else if (field.kind === 'slider_float') {
    control = <div className="slider-row">
      <input id={id} type="range" min={field.min ?? 0} max={field.max ?? 100} step={field.step ?? 0.01} value={value}
        onChange={event => set(Number(event.target.value))} />
      <input type="number" className="slider-number" min={field.min ?? undefined} max={field.max ?? undefined} step={field.step ?? 'any'}
        value={value} onChange={event => set(event.target.value === '' ? '' : Number(event.target.value))} aria-label={field.label} />
    </div>;
  } else if (field.kind === 'textarea') {
    control = <textarea id={id} rows={4} required value={value} onChange={event => set(event.target.value)} spellCheck={false} />;
  } else if (['list_float', 'list_int'].includes(field.kind)) {
    control = <input id={id} type="text" required inputMode="decimal" value={Array.isArray(value) ? value.join(', ') : value}
      placeholder="Comma-separated values" onChange={event => set(event.target.value)} />;
  } else {
    const numeric = ['int', 'float', 'number'].includes(field.type);
    control = <input id={id} type={numeric ? 'number' : 'text'} required min={field.min ?? undefined} max={field.max ?? undefined}
      step={field.type === 'int' ? 1 : field.step ?? 'any'} placeholder={field.placeholder || undefined}
      value={Array.isArray(value) ? value.join(' ') : value ?? ''} onChange={event => set(event.target.value)} />;
  }

  const range = field.min != null && field.max != null && !['slider_float', 'matrix3', 'miller'].includes(field.kind)
    ? <span className="field-range">{field.min} – {field.max}</span> : null;
  const extra = field.kind === 'defect_amount' ? <small className="field-hint">Whole number of sites, or a fraction between 0 and 1.</small> : null;
  return <div className={'field' + (wide ? ' field-wide' : '')}>
    <span className="field-label" id={id + '-label'}><label htmlFor={id}>{field.label}</label>{range}</span>
    {control}{hint}{extra}
  </div>;
}

function SqsEditor({ value, set, elements }) {
  const rows = useMemo(() => {
    const entries = Object.entries(value || {});
    if (entries.length) return entries.map(([site, mix]) => [site, Object.entries(mix).map(([el, x]) => `${el} ${x}`).join(', ')]);
    return (elements || ['']).map(site => [site, site ? `${site} 1` : '']);
  }, [value, elements]);
  const [text, setText] = useState(rows);
  const [error, setError] = useState('');
  const committed = useRef(JSON.stringify(value || {}));
  useEffect(() => {
    if (JSON.stringify(value || {}) !== committed.current) { committed.current = JSON.stringify(value || {}); setText(rows); }
  }, [value, rows]);

  function commit(next) {
    setText(next);
    const result = {};
    for (const [site, mix] of next) {
      if (!site.trim()) continue;
      const parts = mix.split(',').map(part => part.trim()).filter(Boolean).map(part => part.split(/[\s:=]+/));
      const entry = {};
      for (const [el, x] of parts) entry[el] = Number(x);
      const total = Object.values(entry).reduce((a, b) => a + b, 0);
      if (!parts.length || Object.values(entry).some(x => !Number.isFinite(x)) || Math.abs(total - 1) > 1e-6) {
        setError(`Fractions on the ${site} site must be numbers summing to 1 (now ${Number.isFinite(total) ? total.toFixed(3) : '—'}).`);
        return;
      }
      result[site.trim()] = entry;
    }
    setError('');
    committed.current = JSON.stringify(result);
    set(result);
  }

  return <div className="sqs">
    {text.map(([site, mix], i) => <div key={i} className="sqs-row">
      <input aria-label="Site element" value={site} maxLength={2} placeholder="Site"
        onChange={event => commit(text.map((row, j) => j === i ? [event.target.value, row[1]] : row))} />
      <Icon name="arrowRight" size={14} />
      <input aria-label="Composition" value={mix} placeholder="Al 0.5, Cu 0.5"
        onChange={event => commit(text.map((row, j) => j === i ? [row[0], event.target.value] : row))} />
    </div>)}
    <button type="button" className="btn btn-ghost btn-sm" onClick={() => setText([...text, ['', '']])}>+ Add site</button>
    {error && <small className="field-error">{error}</small>}
  </div>;
}


const toolGuide = {
  "convert_structure_format": "Save a crystal in another file format for use in a different simulation package.",
  "convert_poscar_coordinates": "Switch between fractional and Cartesian atomic coordinates in a POSCAR.",
  "generate_supercell_from_poscar": "Repeat a crystal along each axis to make room for defects or larger simulations.",
  "generate_vasp_poscar_with_vacancy_defects": "Remove selected atoms to model empty lattice sites.",
  "generate_vasp_poscar_with_substitution_defects": "Replace host atoms with another element to study doping.",
  "generate_vasp_poscar_with_interstitial_defects": "Place extra atoms in gaps between lattice sites.",
  "generate_surface_slab_from_poscar": "Cut a bulk crystal along a chosen plane and add a vacuum layer.",
  "customize_vasp_kpoints_with_accuracy": "Choose how densely VASP samples reciprocal space to balance accuracy and cost.",
  "generate_interface_from_poscars": "Match two crystal surfaces and stack them to model their interface.",
  "generate_vasp_poscar": "Find a crystal by chemical formula and save its structure as a POSCAR.",
  "generate_vasp_inputs_from_poscar:incar": "Create the settings file that tells VASP which calculation to perform.",
  "generate_vasp_inputs_from_poscar": "Prepare the structure, settings, sampling grid and pseudopotentials for a VASP run.",
  "generate_vasp_workflow_of_convergence_tests": "Prepare several cutoff energies and sampling grids to test when the energy settles.",
  "generate_vasp_workflow_of_eos": "Prepare compressed and expanded cells to find the equilibrium volume.",
  "generate_vasp_workflow_of_elastic_constants": "Generate strained cells to measure how a crystal resists deformation.",
  "generate_vasp_workflow_of_aimd": "Set up atomic motion at selected temperatures or submit a job to a connected cluster.",
  "generate_vasp_workflow_of_neb": "Build intermediate images between two structures to study an atomic migration path.",
  "generate_vasp_workflow_of_dos_band": "Prepare calculations for electronic bands and the density of available states.",
  "run_vasp_workflow_of_dos_band": "Run a prepared workflow on the configured local VASP engine and inspect the resulting bands and density of states.",
  "analyze_vasp_workflow_of_convergence_tests": "Compare completed runs to find a cutoff and sampling grid that give stable energies.",
  "analyze_vasp_workflow_of_eos": "Fit energy versus volume to estimate the equilibrium volume and bulk modulus.",
  "analyze_vasp_workflow_of_elastic_constants": "Convert stress responses into a stiffness matrix and elastic moduli.",
  "analyze_vasp_workflow_of_aimd": "Track how far atoms move over time to estimate diffusion.",
  "analyze_vasp_workflow_of_neb": "Find the energy barrier along a migration path from completed image calculations.",
  "analyze_vasp_workflow_of_dos_band": "Inspect electronic energy levels and the density of states from VASP outputs.",
  "analyze_features_for_machine_learning": "Check which input features vary together before training a model.",
  "reduce_dimensions_for_machine_learning": "Compress many correlated features into fewer coordinates while retaining important variation.",
  "generate_vasp_inputs_hpc_slurm_script": "Write a Slurm script specifying resources and commands for a cluster job.",
  "generate_sqs_from_poscar": "Build an alloy cell that approximates random atomic mixing at a chosen composition.",
  "augment_data_for_machine_learning": "Generate synthetic training rows to supplement a small dataset.",
  "design_model_for_machine_learning": "Compare model settings across trials to find a promising configuration.",
  "train_model_for_machine_learning": "Fit a model to labelled data and compare predictions with reference values.",
  "retrain_model_for_machine_learning": "Update an existing model with additional observations.",
  "model_prediction_for_AlMgSiSc": "Estimate mechanical properties for a scandium-modified aluminium alloy.",
  "model_prediction_for_AlCoCrFeNi": "Estimate phase stability and elastic properties for a high-entropy alloy.",
  "run_simulation_using_mlps": "Use a trained potential to estimate energy, stiffness or atomic motion without running VASP."
};

const figureIndex = {
  "dos_band_si": ["Band structure + element-projected DOS · diamond Si, indirect gap 0.612 eV", "", "Masgent run · VASP 6.2.1 (PBE), workflow aligned with Q_Infinite DOS_Band", "Band structure & DOS · Si"],
  "dos_band_al": ["Band structure + element-projected DOS · fcc Al (metal)", "", "Masgent run · VASP 6.2.1 (PBE), workflow aligned with Q_Infinite DOS_Band", "Band structure & DOS · Al"],
  "dos_transport_al": ["Conductivity and Seebeck vs temperature · fcc Al, BoltzTraP2 (intrinsic)", "", "Masgent run · VASP 6.2.1 (PBE), workflow aligned with Q_Infinite DOS_Band · BoltzTraP2", "Transport vs temperature"],
  "dos_seebeck_al": ["Seebeck coefficient: BTE vs Wang et al. · fcc Al (intrinsic)", "", "Masgent run · VASP 6.2.1 (PBE), workflow aligned with Q_Infinite DOS_Band · BoltzTraP2", "Seebeck: BTE vs Wang et al."],
  "encut_tests": [
    "Plane-wave cutoff convergence",
    "https://github.com/IMPDGroup/Masgent/blob/ba6d47a7de517f15fd57f43ce7ba03851e9fd35e/examples/1.%20Density%20Functional%20Theory%20(DFT)%20Simulations/1.3%20Standard%20VASP%20Workflow%20Preparation%20and%20Output%20Analysis/convergence_tests/encut_tests.png",
    "IMPDGroup/Masgent \u00b7 example output"
  ],
  "kpoint_tests": [
    "K-point sampling convergence",
    "https://github.com/IMPDGroup/Masgent/blob/ba6d47a7de517f15fd57f43ce7ba03851e9fd35e/examples/1.%20Density%20Functional%20Theory%20(DFT)%20Simulations/1.3%20Standard%20VASP%20Workflow%20Preparation%20and%20Output%20Analysis/convergence_tests/kpoint_tests.png",
    "IMPDGroup/Masgent \u00b7 example output"
  ],
  "eos_curve": [
    "Energy\u2013volume fit",
    "https://github.com/IMPDGroup/Masgent/blob/ba6d47a7de517f15fd57f43ce7ba03851e9fd35e/examples/1.%20Density%20Functional%20Theory%20(DFT)%20Simulations/1.3%20Standard%20VASP%20Workflow%20Preparation%20and%20Output%20Analysis/eos_calculations/eos_curve.png",
    "IMPDGroup/Masgent \u00b7 example output"
  ],
  "elastic": [
    "Elastic stiffness \u00b7 Hill bulk modulus 173.31 GPa, shear modulus 66.07 GPa",
    "https://github.com/IMPDGroup/Masgent/blob/ba6d47a7de517f15fd57f43ce7ba03851e9fd35e/examples/1.%20Density%20Functional%20Theory%20(DFT)%20Simulations/1.3%20Standard%20VASP%20Workflow%20Preparation%20and%20Output%20Analysis/elastic_constants/elastic_constants.txt",
    "Replotted from IMPDGroup/Masgent \u00b7 elastic_constants.txt"
  ],
  "aimd_arrhenius_plot": [
    "Diffusion versus inverse temperature",
    "https://github.com/IMPDGroup/Masgent/blob/ba6d47a7de517f15fd57f43ce7ba03851e9fd35e/examples/1.%20Density%20Functional%20Theory%20(DFT)%20Simulations/1.3%20Standard%20VASP%20Workflow%20Preparation%20and%20Output%20Analysis/aimd_simulations/aimd_arrhenius_plot.png",
    "IMPDGroup/Masgent \u00b7 example output"
  ],
  "neb_energy_profile": [
    "Migration energy along the reaction path",
    "https://github.com/IMPDGroup/Masgent/blob/ba6d47a7de517f15fd57f43ce7ba03851e9fd35e/examples/1.%20Density%20Functional%20Theory%20(DFT)%20Simulations/1.3%20Standard%20VASP%20Workflow%20Preparation%20and%20Output%20Analysis/neb_calculations/neb_energy_profile.png",
    "IMPDGroup/Masgent \u00b7 example output"
  ],
  "study_history": [
    "Optuna trial history",
    "https://github.com/IMPDGroup/Masgent/blob/ba6d47a7de517f15fd57f43ce7ba03851e9fd35e/examples/3.%20Simple%20Machine%20Learning%20for%20Materials%20Science/machine_learning/ml_model_design/study_history.png",
    "IMPDGroup/Masgent \u00b7 example output"
  ],
  "study_importance": [
    "Hyperparameter importance",
    "https://github.com/IMPDGroup/Masgent/blob/ba6d47a7de517f15fd57f43ce7ba03851e9fd35e/examples/3.%20Simple%20Machine%20Learning%20for%20Materials%20Science/machine_learning/ml_model_design/study_importance.png",
    "IMPDGroup/Masgent \u00b7 example output"
  ],
  "correlation_matrix": [
    "Feature correlations",
    "https://github.com/IMPDGroup/Masgent/blob/ba6d47a7de517f15fd57f43ce7ba03851e9fd35e/examples/3.%20Simple%20Machine%20Learning%20for%20Materials%20Science/machine_learning/ml_feature_analysis/correlation_matrix.png",
    "IMPDGroup/Masgent \u00b7 example output"
  ],
  "loss": [
    "Training and validation loss",
    "https://github.com/IMPDGroup/Masgent/blob/ba6d47a7de517f15fd57f43ce7ba03851e9fd35e/examples/3.%20Simple%20Machine%20Learning%20for%20Materials%20Science/machine_learning/ml_model_training/loss.png",
    "IMPDGroup/Masgent \u00b7 example output"
  ],
  "pred_vs_true_fcc_hf": [
    "Predicted versus reference formation enthalpy",
    "https://github.com/IMPDGroup/Masgent/blob/ba6d47a7de517f15fd57f43ce7ba03851e9fd35e/examples/3.%20Simple%20Machine%20Learning%20for%20Materials%20Science/machine_learning/ml_model_training/pred_vs_true_fcc_hf.png",
    "IMPDGroup/Masgent \u00b7 example output"
  ],
  "md_log": [
    "Molecular dynamics trajectory",
    "https://github.com/IMPDGroup/Masgent/blob/ba6d47a7de517f15fd57f43ce7ba03851e9fd35e/examples/2.%20Fast%20Simulations%20Using%20Machine%20Learning%20Potentials%20(MLPs)/mlps_simulation/CHGNet/md/md_log.png",
    "IMPDGroup/Masgent \u00b7 example output"
  ],
  "liu-4": [
    "Crystal viewer",
    "https://doi.org/10.1039/D6DD00043F",
    "Liu, Yang & Zhong \u00b7 Digital Discovery (2026) \u00b7 CC BY 4.0 \u00b7 figure excerpt"
  ],
  "liu-5": [
    "Vacancies, substitutions and interstitials",
    "https://doi.org/10.1039/D6DD00043F",
    "Liu, Yang & Zhong \u00b7 Digital Discovery (2026) \u00b7 CC BY 4.0 \u00b7 figure excerpt"
  ],
  "liu-6": [
    "Supercell and disordered alloy (SQS)",
    "https://doi.org/10.1039/D6DD00043F",
    "Liu, Yang & Zhong \u00b7 Digital Discovery (2026) \u00b7 CC BY 4.0 \u00b7 figure excerpt"
  ],
  "liu-7": [
    "Slabs and interfaces",
    "https://doi.org/10.1039/D6DD00043F",
    "Liu, Yang & Zhong \u00b7 Digital Discovery (2026) \u00b7 CC BY 4.0 \u00b7 figure excerpt"
  ],
  "liu-8": [
    "VASP workflow directory layouts",
    "https://doi.org/10.1039/D6DD00043F",
    "Liu, Yang & Zhong \u00b7 Digital Discovery (2026) \u00b7 CC BY 4.0 \u00b7 figure excerpt"
  ],
  "liu-9": [
    "ML potential workflow",
    "https://doi.org/10.1039/D6DD00043F",
    "Liu, Yang & Zhong \u00b7 Digital Discovery (2026) \u00b7 CC BY 4.0 \u00b7 figure excerpt"
  ],
  "liu-10": [
    "Machine learning workflows",
    "https://doi.org/10.1039/D6DD00043F",
    "Liu, Yang & Zhong \u00b7 Digital Discovery (2026) \u00b7 CC BY 4.0 \u00b7 figure excerpt"
  ],
  "liu-11": [
    "ML potential benchmarks",
    "https://doi.org/10.1039/D6DD00043F",
    "Liu, Yang & Zhong \u00b7 Digital Discovery (2026) \u00b7 CC BY 4.0 \u00b7 figure excerpt"
  ],
  "liu-12": [
    "DFT case studies \u00b7 convergence, EOS, diffusion and migration",
    "https://doi.org/10.1039/D6DD00043F",
    "Liu, Yang & Zhong \u00b7 Digital Discovery (2026) \u00b7 CC BY 4.0 \u00b7 figure excerpt"
  ],
  "liu-13": [
    "Al\u2013Co\u2013Cr\u2013Fe\u2013Ni case study",
    "https://doi.org/10.1039/D6DD00043F",
    "Liu, Yang & Zhong \u00b7 Digital Discovery (2026) \u00b7 CC BY 4.0 \u00b7 figure excerpt"
  ]
};
const toolFigures = {
  "convert_structure_format": [
    "liu-4"
  ],
  "convert_poscar_coordinates": [
    "liu-4"
  ],
  "generate_supercell_from_poscar": [
    "liu-6"
  ],
  "generate_vasp_poscar_with_vacancy_defects": [
    "liu-5"
  ],
  "generate_vasp_poscar_with_substitution_defects": [
    "liu-5"
  ],
  "generate_vasp_poscar_with_interstitial_defects": [
    "liu-5"
  ],
  "generate_surface_slab_from_poscar": [
    "liu-7"
  ],
  "customize_vasp_kpoints_with_accuracy": [
    "kpoint_tests"
  ],
  "generate_interface_from_poscars": [
    "liu-7"
  ],
  "generate_vasp_poscar": [
    "liu-4"
  ],
  "generate_vasp_inputs_from_poscar:incar": [
    "liu-8"
  ],
  "generate_vasp_inputs_from_poscar": [
    "liu-8"
  ],
  "generate_vasp_workflow_of_convergence_tests": [
    "encut_tests",
    "kpoint_tests",
    "liu-12"
  ],
  "generate_vasp_workflow_of_eos": [
    "eos_curve",
    "liu-12"
  ],
  "generate_vasp_workflow_of_elastic_constants": [
    "elastic"
  ],
  "generate_vasp_workflow_of_aimd": [
    "aimd_arrhenius_plot",
    "liu-12"
  ],
  "generate_vasp_workflow_of_neb": [
    "neb_energy_profile",
    "liu-12"
  ],
  "generate_vasp_workflow_of_dos_band": ["dos_band_si", "dos_band_al", "dos_transport_al", "dos_seebeck_al"],
  "analyze_vasp_workflow_of_convergence_tests": [
    "encut_tests",
    "kpoint_tests",
    "liu-12"
  ],
  "analyze_vasp_workflow_of_eos": [
    "eos_curve",
    "liu-12"
  ],
  "analyze_vasp_workflow_of_elastic_constants": [
    "elastic"
  ],
  "analyze_vasp_workflow_of_aimd": [
    "aimd_arrhenius_plot",
    "liu-12"
  ],
  "analyze_vasp_workflow_of_neb": [
    "neb_energy_profile",
    "liu-12"
  ],
  "analyze_vasp_workflow_of_dos_band": ["dos_band_si", "dos_band_al", "dos_transport_al", "dos_seebeck_al"],
  "run_vasp_workflow_of_dos_band": ["dos_band_si", "dos_band_al", "dos_transport_al", "dos_seebeck_al"],
  "analyze_features_for_machine_learning": [
    "correlation_matrix",
    "liu-13"
  ],
  "reduce_dimensions_for_machine_learning": [
    "liu-10"
  ],
  "generate_vasp_inputs_hpc_slurm_script": [
    "liu-8"
  ],
  "generate_sqs_from_poscar": [
    "liu-6"
  ],
  "augment_data_for_machine_learning": [
    "liu-10"
  ],
  "design_model_for_machine_learning": [
    "study_history",
    "study_importance",
    "liu-13"
  ],
  "train_model_for_machine_learning": [
    "loss",
    "pred_vs_true_fcc_hf",
    "liu-13"
  ],
  "retrain_model_for_machine_learning": [
    "loss",
    "pred_vs_true_fcc_hf",
    "liu-13"
  ],
  "model_prediction_for_AlMgSiSc": [
    "liu-10"
  ],
  "model_prediction_for_AlCoCrFeNi": [
    "liu-10"
  ],
  "run_simulation_using_mlps": [
    "liu-11",
    "md_log",
    "liu-9"
  ]
};

function ReferenceFigures({ tool }) {
  const keys = toolFigures[tool.id] || [];
  const [selected, select] = useState(0);
  if (!keys.length) return null;
  const id = keys[selected] || keys[0];
  const [title, source, credit] = figureIndex[id];
  const image = './assets/' + id + '.png';
  return <details className="card inset" open={Boolean(tool.unavailable || tool.local_unavailable)}>
    <summary><strong>{keys.length === 1 ? 'Example' : 'Examples'}</strong></summary>
    {keys.length > 1 && <div className="presets">{keys.map((key, i) =>
      <button type="button" className="preset" key={key} aria-pressed={key === id}
        onClick={() => select(i)}>{figureIndex[key][3] || figureIndex[key][0]}</button>)}</div>}
    <figure>
      <a href={image} target="_blank" rel="noreferrer">
        <img key={id} width="100%" loading="lazy" src={image} alt={title} />
      </a>
      <figcaption><strong>{title}</strong><br /><small className="muted">Example ·{' '}
        <span>{credit.startsWith("Liu") ? "Liu et al. · CC BY 4.0" : credit.startsWith("Masgent run") ? credit : "Reference plot"}</span>
        {' · '}<a href={image} download>Download PNG</a></small>
      </figcaption>
    </figure>
  </details>;
}
