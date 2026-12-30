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
    link.download=(head[y]+'-vs-'+head[x]).replace(/[^a-z0-9_-]/gi,'_')+'.svg';link.click();setTimeout(()=>URL.revokeObjectURL(link.href),1500);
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
        {path.length<150&&path.map(([u,v],i)=><circle key={i} cx={u} cy={v} r="4" fill="#2957bf"><title>{pts[i].join(', ')}</title></circle>)}
      </g>
    </svg><button className="btn" onClick={download}>Download plot (SVG)</button></>:<p>No matching numeric pairs. See the table below.</p>}
    <div style={{overflow:'auto',maxHeight:300}}><table className="calculation-table"><thead><tr>{head.map((h,i)=><th key={i}>{h}</th>)}</tr></thead><tbody>
      {data.slice(0,200).map((r,i)=><tr key={i}>{r.map((v,j)=><td key={j}>{v}</td>)}</tr>)}
    </tbody></table></div>{data.length>200&&<small>First 200 rows shown. The plot uses all valid pairs.</small>}
  </div>;
}

export function FileResult({file}){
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

const examples17 = {"1":"Time_fs,Temperature_K\n1,300\n2,300\n3,299\n4,298\n5,297\n6,294\n7,291\n8,286\n9,280\n10,273\n11,264\n12,254\n","2":"E-Ef_eV,DOS_states_per_eV\n-11.8723714,0\n-11.7903714,0\n-11.7073715,0\n-11.6253714,0\n-11.5433714,0\n-11.4603715,0\n-11.3783714,0\n-11.2953714,1.914e-15\n-11.2133715,9.372e-12\n-11.1303715,1.217e-08\n-11.0483714,4.217e-06\n-10.9653714,0.0003957\n-10.8833714,0.01028\n-10.8003715,0.07612\n-10.7183714,0.1649\n-10.6363714,0.1061\n-10.5533715,0.02008\n-10.4713714,0.001152\n-10.3883714,0.004557\n-10.3063715,0.09496\n-10.2233715,0.5685\n-10.1413714,1\n-10.0583714,0.5222\n-9.97637145,0.07999\n-9.89337145,0.003817\n-9.81137145,0.01843\n-9.72837145,0.2992\n-9.64637145,1.402\n-9.56437145,1.936\n-9.48137145,0.7936\n-9.39937145,0.09499\n-9.31637145,0.003819\n-9.23437145,0.0257\n-9.15137145,0.3146\n-9.06937145,1.118\n-8.98637145,1.174\n-8.90437145,0.3654\n-8.82137145,0.03302\n-8.73937145,0.002137\n-8.65737145,0.04084\n-8.57437145,0.365\n-8.49237145,0.9517\n-8.40937145,0.7359\n-8.32737145,0.1679\n-8.24437145,0.01124\n-8.16237145,0.01558\n-8.07937145,0.3404\n-7.99737145,2.155\n-7.91437145,4.003\n-7.83237145,2.208\n-7.75037145,0.3576\n-7.66737145,0.0174\n-7.58537145,0.04511\n-7.50237145,0.6783\n-7.42037145,2.955\n-7.33737145,3.801\n-7.25537145,1.449\n-7.17237145,0.1612\n-7.09037145,0.005084\n-7.00737145,4.423e-05\n-6.92537145,1.039e-07\n-6.84337145,6.508e-11\n-6.76037145,2.74e-10\n-6.67837145,3.056e-07\n-6.59537145,9.105e-05\n-6.51337145,0.007363\n-6.43037145,0.1654\n-6.34837145,1.062\n-6.26537145,2.001\n-6.18337145,1.119\n-6.10037145,0.1839\n-6.01837145,0.01016\n-5.93637145,0.07352\n-5.85337145,0.9993\n-5.77137145,3.94\n-5.68837145,4.598\n-5.60637145,1.593\n-5.52337145,0.1609\n-5.44137145,0.01359\n-5.35837145,0.2378\n-5.27637145,1.791\n-5.19337145,3.949\n-5.11137145,2.583\n-5.02937145,0.4976\n-4.94637145,0.02834\n-4.86437145,0.04449\n-4.78137145,0.6703\n-4.69937145,2.941\n-4.61637145,3.808\n-4.53437145,1.462\n-4.45137145,0.1648\n-4.36937145,0.03635\n-4.28637145,0.2624\n-4.20437145,0.6543\n-4.12237145,0.6045\n-4.03937145,0.629\n-3.95737145,0.6179\n-3.87437145,0.2108\n-3.79237145,0.05851\n-3.70937145,0.6067\n-3.62737145,2.819\n-3.54437145,3.866\n-3.46237145,1.573\n-3.37937145,0.2115\n-3.29737145,0.4695\n-3.21537145,2.5\n-3.13237145,3.999\n-3.05037145,2.392\n-2.96737145,2.897\n-2.88537145,3.943\n-2.80237145,1.74\n-2.72037145,0.2416\n-2.63737145,0.1707\n-2.55537145,0.4626\n-2.47237145,0.3905\n-2.39037145,0.09739\n-2.30837145,0.007618\n-2.22537145,0.02928\n-2.14337145,0.3985\n-2.06037145,1.576\n-1.97837145,1.841\n-1.89537145,0.6373\n-1.81337145,0.06439\n-1.73037145,0.01371\n-1.64837145,0.2498\n-1.56537145,1.739\n-1.48337145,4.621\n-1.40137145,4.922\n-1.31837145,2.083\n-1.23637145,0.7197\n-1.15337145,0.4449\n-1.07137145,0.8296\n-0.98837145,1.922\n-0.90637145,1.461\n-0.82337145,0.6056\n-0.74137145,1.394\n-0.65837145,1.999\n-0.57637145,1.446\n-0.49437145,2.861\n-0.41137145,5.118\n-0.32937145,3.933\n-0.24637145,1.095\n-0.16437145,0.4909\n-0.08137145,2.13\n0.00062855,4.701\n0.08362855,4.552\n0.16562855,1.642\n0.24862855,0.1882\n0.33062855,0.01382\n0.41262855,0.132\n0.49562855,0.6633\n0.57762855,0.9821\n0.66062855,0.4315\n0.74262855,0.05544\n0.82562855,0.002031\n0.90762855,0.0008742\n0.99062855,0.04571\n1.07262855,0.6859\n1.15562855,2.969\n1.23762855,3.81\n1.32062855,1.736\n1.40262855,2.07\n1.48462855,4.83\n1.56762855,5.221\n1.64962855,2.834\n1.73262855,0.7383\n1.81462855,0.07025\n1.89762855,0.01115\n1.97962855,0.1907\n2.06262855,1.139\n2.14462855,2\n2.22762855,1.042\n2.30962855,0.1593\n2.39162855,0.0125\n2.47462855,0.1712\n2.55662855,1.498\n2.63962855,3.829\n2.72162855,2.907\n2.80462855,0.7663\n2.88662855,0.6878\n2.96962855,1.278\n3.05162855,1.839\n3.13462855,2.034\n3.21662855,1.269\n3.29862855,2.562\n3.38162855,3.986\n3.46362855,2.042\n3.54662855,1.226\n3.62862855,2.073\n3.71162855,1.801\n3.79362855,1.566\n3.87662855,1.48\n3.95862855,2.955\n4.04162855,4.203\n4.12362855,4.335\n4.20562855,7.536\n4.28862855,6.133\n4.37062855,1.573\n4.45362855,0.1214\n4.53562855,0.002727\n4.61862855,1.727e-05\n4.70062855,4.599e-06\n4.78362855,0.0008859\n4.86562855,0.04695\n4.94862855,0.6974\n5.03062855,2.99\n5.11262855,3.819\n5.19562855,2.013\n5.27762855,2.951\n5.36062855,3.882\n5.44262855,1.611\n5.52562855,0.3561\n5.60762855,0.6201\n5.69062855,1.802\n5.77262855,3.896\n5.85562855,3.165\n5.93762855,1.038\n6.01962855,0.3217\n6.10262855,0.513\n6.18462855,0.9956\n6.26762855,0.6186\n6.34962855,0.1133\n6.43262855,0.005955\n6.51462855,8.724e-05\n6.59762855,3.551e-07\n6.67962855,5.055e-06\n6.76262855,0.0009585\n6.84462855,0.04969\n6.92662855,0.7224\n7.00962855,3.032\n7.09162855,3.758\n7.17462855,1.397\n7.25662855,0.3854\n7.33962855,1.01\n7.42162855,1.256\n7.50462855,0.4652\n7.58662855,0.05109\n7.66962855,0.03223\n7.75162855,0.3105\n7.83362855,0.9138\n7.91662855,0.797\n7.99862855,0.2055\n8.08162855,0.01532\n8.16362855,0.0003209\n8.24662855,1.84e-06\n8.32862855,2.836e-09\n8.41162855,1.159e-12\n8.49362855,0\n8.57662855,0\n8.65862855,0\n8.74062855,0\n8.82362855,0\n8.90562855,0\n8.98862855,0\n9.07062855,0\n9.15362855,0\n9.23562855,0\n9.31862855,0\n9.40062855,0\n9.48362855,0\n9.56562855,0\n9.64762855,0\n9.73062855,0\n9.81262855,0\n9.89562855,0\n9.97762855,0\n10.0606286,0\n10.1426286,0\n10.2256285,0\n10.3076286,0\n10.3906285,0\n10.4726285,0\n10.5546286,0\n10.6376285,0\n10.7196285,0\n10.8026285,0\n10.8846285,0\n10.9676286,0\n11.0496285,0\n11.1326285,3.282e-15\n11.2146286,1.751e-11\n11.2976285,2.466e-08\n11.3796285,9.283e-06\n11.4616286,0.0009512\n11.5446285,0.02732\n11.6266285,0.2294\n11.7096285,0.5947\n11.7916285,0.5035\n11.8746286,0.1453\n11.9566285,0.01435\n12.0396285,0.0004624\n12.1216286,4.516e-06\n12.2046285,1.253e-08\n12.2866285,9.487e-12\n12.3696285,1.936e-15\n12.4516285,0\n12.5336285,0\n12.6166285,0\n12.6986285,0\n12.7816286,0\n12.8636285,0\n","3":"Volume_A3,Energy_eV\n62.4443175,-14.87270516\n64.4372212,-14.90915875\n66.430125,-14.92515227\n68.4230287,-14.91842058\n70.4159325,-14.88556847\n","4":"Volume_ratio,Vacancy_energy_eV\n0.97,0.7914168925\n1,0.8639564925\n1.03,0.935532655\n","5":"Li_fraction,Formation_eV_per_atom\n0,0\n0.25,-0.07010966562\n0.5,-0.1128349887\n0.75,-0.07379017688\n","6":"Candidate,Absolute_pair_error\n1,0.04166666667\n2,0.02083333333\n3,0.1666666667\n4,0\n5,0\n6,0\n7,0.0625\n8,0.04166666667\n9,0.02083333333\n10,0.02083333333\n11,0.02083333333\n12,0.04166666667\n13,0\n14,0\n15,0.0625\n16,0.02083333333\n17,0.0625\n18,0\n19,0.02083333333\n20,0.04166666667\n21,0\n22,0.0625\n23,0.04166666667\n24,0.1041666667\n25,0.08333333333\n26,0.0625\n27,0.125\n28,0\n29,0.125\n30,0.1458333333\n31,0\n32,0.02083333333\n33,0.1041666667\n34,0.0625\n35,0.04166666667\n36,0.04166666667\n37,0.08333333333\n38,0.02083333333\n39,0.02083333333\n40,0.0625\n41,0\n42,0.02083333333\n43,0.125\n44,0.08333333333\n45,0.02083333333\n46,0.08333333333\n47,0.125\n48,0.0625\n49,0.08333333333\n50,0.02083333333\n51,0.02083333333\n52,0.04166666667\n53,0.0625\n54,0\n55,0.125\n56,0.04166666667\n57,0.0625\n58,0.04166666667\n59,0.08333333333\n60,0.04166666667\n61,0.04166666667\n62,0.02083333333\n63,0.125\n64,0.04166666667\n65,0.04166666667\n66,0.02083333333\n67,0.04166666667\n68,0.02083333333\n69,0.02083333333\n70,0.04166666667\n71,0.02083333333\n72,0.0625\n73,0.08333333333\n74,0.02083333333\n75,0\n76,0.08333333333\n77,0.125\n78,0\n79,0.04166666667\n80,0.04166666667\n81,0.04166666667\n82,0.02083333333\n83,0.04166666667\n84,0.04166666667\n85,0.02083333333\n86,0.0625\n87,0.04166666667\n88,0.02083333333\n89,0.02083333333\n90,0.04166666667\n91,0.02083333333\n92,0.1458333333\n93,0.08333333333\n94,0.02083333333\n95,0.02083333333\n96,0.1041666667\n97,0.0625\n98,0.08333333333\n99,0.0625\n100,0\n","7":"Layers,Surface_energy_J_m2\n3,0.7104190261\n4,0.824188976\n5,0.8924207641\n","8":"Li_per_Al,Voltage_vs_Li_V\n0.333333333,0.2804386625\n1,0.198285635\n3,0.034745365\n","9":"Added_gap_A,Cleavage_work_J_m2\n0,0\n1,1.057717578\n2,1.516206514\n4,1.564172434\n8,1.566360166\n","10":"Image,Relative_energy_eV\n0,0\n1,0.09961086135\n2,0.299887566\n3,0.3857071476\n4,0.299887566\n5,0.09961086135\n6,-1.509903313e-14\n"};
const notes17=[
  ['Al · temperature over time','VASP molecular dynamics, 12 steps of 1 fs from 300 K. This short trajectory checks temperature output. Diffusion requires a longer run.'],
  ['Al · electronic density of states','Total DOS from VASP, with the Fermi energy at zero. This coarse sampling illustrates the DOS calculation only.'],
  ['Al · energy versus volume','Five static VASP calculations around a lattice parameter of 4.05 Å. Compare the sampled energies before fitting an equation of state.'],
  ['Al · neutral vacancy','Energy of the three-atom cell minus ¾ of the perfect cell energy at each volume. This small, unrelaxed cell has strong periodic interactions.'],
  ['Li–Al · formation energies','Static VASP energies relative to bcc Li and fcc Al, divided by atom count. The structures use a fixed Al lattice. This comparison excludes entropy and competing phases.'],
  ['Binary alloy · pair correlations','100 seeded arrangements in a 32-site equiatomic fcc cell. Lower error means a closer match to the random nearest-neighbor correlation. Higher shells are excluded.'],
  ['Al (100) · surface energy','Slab excess energy divided by the combined area of both faces. Compare 3–5 unrelaxed layers with 8 Å of vacuum per side.'],
  ['Li–Al · voltage steps','Average voltage over successive composition intervals, referenced to metallic Li. Points mark interval ends. Fixed-lattice screening values may include unstable states.'],
  ['Al (100) · interface separation','Energy change per unit area as a periodic crystal opens along one plane. This is an ideal unrelaxed cleavage test for identical materials.'],
  ['Al · vacancy migration','Climbing-image NEB with seven images and the ASE EMT potential. The peak estimates the barrier for a neighboring atom to fill a vacancy.']
];
export function RunGallery({moduleId}){
  const ix=Math.max(0,modules.findIndex(m=>m.id===moduleId));
  const [all,toggle]=useState(false);
  const outputs=React.useMemo(()=>modules.map((m,i)=>new File([examples17[i+1]],'2882767-'+m.id+'.csv',{type:'text/csv'})),[]);
  return <section className="card inset stack">
    <div className="section-head"><h2>Turing examples</h2><button className="btn" onClick={()=>toggle(!all)}>{all?'Show selected module':'View all 10 plots'}</button></div>
    <p>Slurm 2882767 · Small test systems. These saved outputs stay available after live sync ends. VASP examples use PBE, a 520 eV cutoff and 0.45 Å⁻¹ k-point spacing.</p>
    <div className="presets">{modules.map((m,i)=><a key={m.id} className="preset" aria-current={i===ix?'page':undefined} href={'#/turing/'+m.id}>{i+1} · {m.title}</a>)}</div>
    {modules.map((m,i)=>(all||ix===i)&&<article className="stack" key={m.id}>
      <p className="eyebrow">{m.title} · {i===5?'Pair statistics':i===9?'ASE EMT':'VASP PBE'}</p>
      <h3>{notes17[i][0]}</h3><p>{notes17[i][1]}</p>
      <FileResult file={outputs[i]}/>
    </article>)}
  </section>;
}

export function Incoming({name,revision}){
  const [file,set]=useState(null),[error,warn]=useState('');
  useEffect(()=>{
    const controller=new AbortController();
    fetch('/api/turing/results?name='+encodeURIComponent(name),{signal:controller.signal})
      .then(r=>{if(!r.ok)throw Error('Could not load '+name);return r.blob();})
      .then(blob=>{if(!controller.signal.aborted){set(new File([blob],name));warn('');}})
      .catch(e=>{if(!controller.signal.aborted)warn(e.message);});
    return ()=>controller.abort();
  },[name,revision]);
  return error?<p role="alert">{error}</p>:file?<FileResult key={file.lastModified} file={file}/>:<p>Loading {name}…</p>;
}

function TuringSync(){
  const [state,set]=useState(null),[token,key]=useState(''),[error,warn]=useState('');
  const [name,choose]=useState(''),[all,toggle]=useState(false),[busy,wait]=useState(false);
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
        <p>To sync a running job, use the loop below in its output directory. Edit the list first to include only files you want to share. Existing files and newly created matches are sent every minute. Press Ctrl+C to stop.</p>
        <pre style={{whiteSpace:'pre-wrap'}}>for i in {'{1..60}'}; do mg_send OSZICAR *.csv *.png *.jpg *.webp; sleep 60; done</pre>
      </details>
      <div className="presets">{state.names.map(n=><button className="preset" key={n} aria-pressed={n===current} onClick={()=>{choose(n);toggle(false);}}>{n}</button>)}</div>
      {state.names.length>1&&<button className="btn" onClick={()=>toggle(!all)}>{all?'Show selected output':'View all synced outputs'}</button>}
      {!busy&&state.names.map(n=>(all||current===n)&&<Incoming key={n} name={n} revision={state.revision}/>)}
    </>}
  </section>;
}

export function TuringResults({moduleId}){
  const [expanded,expand]=useState(false);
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
    <RunGallery moduleId={moduleId}/>
    <section className="card inset stack">
      <h2>Open calculation outputs</h2>
      <p>Choose files from one run. Images appear as figures. Select numeric columns to plot CSV or TSV data, or open OSZICAR for energy by step. Imports stay in this browser tab until you leave this page.</p>
      <label>Result files · CSV, TSV, JSON, OSZICAR, TXT, LOG, OUT, PNG, JPEG or WebP <input type="file" multiple onChange={e=>{read(e.target.files);e.target.value='';}}/></label>
      <div className="presets"><a href="#/jobs">Connected jobs and files</a><a href="https://ondemand.turing.wpi.edu/" target="_blank" rel="noreferrer">Open Turing</a></div>
      {error&&<p role="alert">{error}</p>}
    </section>
    {files.length>0&&<><h2>Imported results</h2><div className="presets">{files.map((f,i)=><button key={i} className="preset" aria-pressed={selected===i} onClick={()=>{select(i);expand(false);}}>{f.name}</button>)}</div>
      {files.length>1&&<button className="btn" onClick={()=>expand(!expanded)}>{expanded?'Show selected file':'View all imported outputs'}</button>}
      {files.map((f,i)=>(expanded||i===selected)&&<FileResult key={batch+'-'+i} file={f}/>)}</>}
    <details><summary><strong>Verified run · EOS · Al₄ · Slurm 2875679</strong></summary>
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
