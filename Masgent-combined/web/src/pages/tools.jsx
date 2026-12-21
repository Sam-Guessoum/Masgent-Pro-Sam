import { RunDetail } from './library.jsx';
import { MaterialsExplorer } from '../materials.jsx';
import { MlpBenchmark } from '../benchmark.jsx';
import React, { useEffect, useMemo, useRef, useState } from 'react';
import { api, encodeFile } from '../api.js';
import { useWorkspace } from '../context.js';
import { AimdPanel } from './aimd.jsx';
import { ApiKeyForm } from './apikey.jsx';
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
  if (!group || !tool) return <EmptyState icon="alert" title="Toolkit not found"><a href="#/">Back to dashboard</a></EmptyState>;

  const sections = [];
  for (const item of group.tools) {
    let section = sections.find(entry => entry.name === item.section);
    if (!section) sections.push(section = { name: item.section, tools: [] });
    section.tools.push(item);
  }

  return <div className="stack-lg">
    <header className="page-head">
      <span className="page-icon"><Icon name={groupIcons[group.page] || 'sparkle'} size={22} /></span>
      <div><p className="eyebrow">Simulation toolkit</p><h1>{group.title}</h1>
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

function ToolPanel({ tool }) {
  const [showHelp, setShowHelp] = useState(false);
  const [filesOnly, setFilesOnly] = useState(false);
  const onCluster = tool.id === AIMD_TOOL && !filesOnly;
  return <section className="tool-panel card slide-in" aria-labelledby="tool-title">
    <div className="tool-panel-head">
      <div>
        <h2 id="tool-title">{tool.title}</h2>
        <p className="muted">{tool.description}</p>
      </div>
      {!onCluster && <div className="chips">
        <span className={'chip runtime-' + tool.runtime}><Icon name="clock" size={13} /> {runtimeLabels[tool.runtime] || tool.runtime}</span>
        {tool.cli && <span className="chip" title="Masgent CLI menu entry">CLI {tool.cli}</span>}
      </div>}
    </div>
    {tool.id === AIMD_TOOL && !tool.local_unavailable && <div className="segmented" role="radiogroup" aria-label="Where to run">
      <button type="button" role="radio" aria-checked={!filesOnly} onClick={() => setFilesOnly(false)}>Run on the cluster</button>
      <button type="button" role="radio" aria-checked={filesOnly} onClick={() => setFilesOnly(true)}>Generate VASP files only</button>
    </div>}
    {tool.help && !onCluster && <div className={'help-box' + (showHelp ? ' open' : '')}>
      <button type="button" className="help-toggle" aria-expanded={showHelp} onClick={() => setShowHelp(!showHelp)}>
        <Icon name="info" size={16} /> About this tool <Icon name="chevron" size={14} className="chev" />
      </button>
      <div className="help-body"><div><Markdown text={tool.help} /></div></div>
    </div>}
    {tool.unavailable && tool.id === 'generate_vasp_poscar' ? <div className="card inset"><ApiKeyForm /></div> : null}
    {tool.unavailable && tool.id !== 'generate_vasp_poscar' ? <div className="alert alert-warning"><Icon name="alert" size={18} />
      <div><strong>This tool needs server setup.</strong><p>{tool.unavailable}</p><a href="#/system">Check system status</a></div></div> : null}
    {tool.id === "run_simulation_using_mlps" && <MlpBenchmark />}
    {onCluster ? <AimdPanel /> : !tool.unavailable && <ToolForm tool={tool} />}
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
  {runId && !browse && <RunDetail key={runId} runId={runId} onChanged={refreshRuns} />}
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

