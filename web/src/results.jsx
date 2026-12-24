import React, { useEffect, useMemo, useState } from 'react';
import { EmptyState, Icon, Modal, Skeleton } from './ui.jsx';
import { CrystalPreview } from './materials.jsx';
import { ImageViewer } from './imageViewer.jsx';

const encoded = name => name.split('/').map(encodeURIComponent).join('/');
const dataFile = /\.csv$|(?:^|\/)(?:elastic_constants\.txt|masgent_mlps_(?:md|single|eos_[^/]+|elastic_[^/]+)\.log)$/i;
const outputTitles = {
  'relaxation_convergence.png': 'Geometry relaxation · energy and force convergence',
  'elastic_tensor.png': 'Elastic tensor heatmap (GPa)',
  'eos_curve.png': 'Equation of state · calculated points and fitted curve',
  'md_log.png': 'Molecular dynamics · energy and temperature',
  'eos_cal.csv': 'Calculated energy–volume points',
  'eos_fit.csv': 'Fitted equation-of-state curve',
  'elastic_constants.txt': 'Elastic tensor and moduli',
  'masgent_mlps_single.log': 'Geometry relaxation convergence',
  'masgent_mlps_md.log': 'Molecular dynamics time series',
};
const outputTitle = path => outputTitles[path.split('/').pop()] || path.split('/').pop().replaceAll('_', ' ');
const structureFile = /(?:^|\/)(?:POSCAR|CONTCAR)(?:_[^/]+)?$|\.(?:vasp|poscar|cif)$/i;
const structureRank = file => (/CONTCAR/i.test(file) ? 0 : /equilibrium|supercell|slab|interface|defect/i.test(file) ? 1 : /(^|\/)POSCAR$/.test(file) ? 2 : 3);
const SUPERSCRIPT = { '-': '⁻', 0: '⁰', 1: '¹', 2: '²', 3: '³', 4: '⁴', 5: '⁵', 6: '⁶', 7: '⁷', 8: '⁸', 9: '⁹' };
const sup = text => [...String(text)].map(c => SUPERSCRIPT[c] ?? c).join('');
const UNITS = [[/_uV_K$/, 'µV/K'], [/_S_cm$/, 'S/cm'], [/_W_mK2?$/, 'W/m·K'], [/_eV_atom$/, 'eV/atom'], [/_meV$/, 'meV'], [/_eV$/, 'eV'], [/_GPa$/, 'GPa'], [/_A3$/, 'Å³'], [/_Ang$|_A$/, 'Å'], [/_s$/, 's']];
const WORDS = { bte: 'BTE', wang: 'Wang', yi: 'Yi', avg: 'average', sigma: 'Conductivity σ', seebeck: 'Seebeck', dos: 'DOS', vbm: 'VBM', cbm: 'CBM', mae: 'MAE', rmse: 'RMSE', r2: 'R²', n: 'n-type', p: 'p-type' };
/** "seebeck_n_1e19_cm-3_300K_uV_K" -> { label: "Seebeck n-type 1×10¹⁹ cm⁻³ · 300 K", unit: "µV/K" } */
export function metricLabel(key) {
  let name = String(key), unit = '';
  for (const [pattern, text] of UNITS) if (pattern.test(name)) { unit = text; name = name.replace(pattern, ''); break; }
  const words = name.split('_').filter(Boolean).map(word => {
    if (/^\d+K$/.test(word)) return `· ${word.slice(0, -1)} K`;
    const power = word.match(/^(\d+(?:\.\d+)?)e(-?\d+)$/);
    if (power) return `${power[1]}×10${sup(power[2])}`;
    if (/^cm-?\d$/.test(word)) return 'cm' + sup(word.slice(2));
    return WORDS[word.toLowerCase()] ?? word;
  });
  const label = words.join(' ').replace(/^./, c => c.toUpperCase());
  return { label, unit };
}
const MetricTile = ({ name, value, delay }) => {
  const { label, unit } = metricLabel(name);
  return <div className="metric" style={delay ? { '--delay': delay } : undefined} title={name}>
    <span>{label}</span><strong>{format(value)}{unit && <small> {unit}</small>}</strong></div>;
};
const format = value => typeof value === 'number' ? Number(value.toPrecision(5)).toString() : (value ?? '—');

export function CalculationResults({ run, api, onError }) {
  const plots = run.files.filter(file => /\.png$/i.test(file));
  const datasets = run.files.filter(file => dataFile.test(file));
  const structures = run.files.filter(file => structureFile.test(file)).sort((a, b) => structureRank(a) - structureRank(b)).slice(0, 40);
  const [picked, setPicked] = useState('');
  const [pickedStructure, setPickedStructure] = useState('');
  const [zoomed, setZoomed] = useState('');
  const activeStructure = structures.includes(pickedStructure) ? pickedStructure : structures[0];
  const active = datasets.includes(picked) ? picked : datasets[0];
  const metrics = Object.entries(run.metrics || {});
  const base = `./api/runs/${encodeURIComponent(run.run_id)}`;

  if (!plots.length && !active && !metrics.length && !activeStructure) {
    return run.status === 'succeeded'
      ? <EmptyState icon="file" title="No charts for this run"><p className="muted">It produced files without a numerical series. Open the Files tab to download or view them in 3D.</p></EmptyState>
      : <EmptyState icon="alert" title="No results"><p className="muted">This run did not produce results. Check the message and Log tab.</p></EmptyState>;
  }
  return <div className="calculation-results">
    {activeStructure && <div className="structure-block">
      {structures.length > 1 && <label className="field">Crystal structure<select value={activeStructure} onChange={event => setPickedStructure(event.target.value)}>
        {structures.map(file => <option key={file} value={file}>{outputTitle(file)}</option>)}</select></label>}
      <CrystalPreview key={activeStructure} endpoint={`/runs/${encodeURIComponent(run.run_id)}/structure/${encoded(activeStructure)}`} api={api} onError={onError} />
    </div>}
    {metrics.length > 0 && <div className="metric-grid">{metrics.map(([name, value], i) =>
      <MetricTile key={name} name={name} value={value} delay={`${i * 40}ms`} />)}</div>}
    {plots.length > 0 && <div className="calculation-plots">{plots.map(file =>
      <figure key={file}>
        <button type="button" className="plot-button" onClick={() => setZoomed(file)} aria-label={'Enlarge ' + file.split('/').pop()}>
          <img src={`${base}/plot/${encoded(file)}`} alt={file.split('/').pop().replace(/\.png$/i, '').replaceAll('_', ' ')} loading="lazy" />
        </button>
        <figcaption><span>{file.split('/').pop()}</span><a href={`${base}/files/${encoded(file)}`} aria-label={'Download ' + file}><Icon name="download" size={14} /></a></figcaption>
      </figure>)}</div>}
    {active && <div className="dataset-block">
      <div className="dataset-head">
        <label className="field">Calculation data<select value={active} onChange={event => setPicked(event.target.value)}>
          {datasets.map(file => <option key={file} value={file}>{outputTitle(file)}</option>)}
        </select></label>
        <a className="btn btn-ghost btn-sm" href={`${base}/files/${encoded(active)}`}><Icon name="download" size={14} /> Source file</a>
      </div>
      <Dataset key={active} endpoint={`/runs/${encodeURIComponent(run.run_id)}/data/${encoded(active)}`} api={api} onError={onError} />
    </div>}
    {zoomed && plots.includes(zoomed) && <ImageViewer index={plots.indexOf(zoomed)} onIndex={i => setZoomed(plots[i])} onClose={() => setZoomed('')}
      images={plots.map(file => ({ src: `${base}/plot/${encoded(file)}`, name: file.split('/').pop(), download: `${base}/files/${encoded(file)}` }))} />}
  </div>;
}

function Dataset({ endpoint, api, onError }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState('');
  const [x, setX] = useState(null);
  const [y, setY] = useState(null);
  const [view, setView] = useState('chart');
  useEffect(() => {
    let active = true;
    api(endpoint).then(result => { if (active) setData(result); }).catch(err => {
      if (!active) return;
      if (err.status === 401) onError(err);
      else setError(err.message);
    });
    return () => { active = false; };
  }, [endpoint]);
  if (error) return <p role="alert" className="alert alert-error"><Icon name="alert" size={16} /> {error}</p>;
  if (!data) return <Skeleton lines={4} />;
  if (!data.rows.length) return <p className="muted">No recorded data points.</p>;
  const numeric = data.headers.map((_, index) => index).filter(index => data.rows.some(row => Number.isFinite(row[index])));
  const horizontal = x ?? numeric.find(index => /volume|time|step|distance|reaction|temperature|encut|kpoint/i.test(data.headers[index])) ?? numeric[0];
  const vertical = y ?? numeric.find(index => index !== horizontal && /energy/i.test(data.headers[index])) ??
    numeric.find(index => index !== horizontal) ?? numeric[0];
  const maxTensorValue = data.matrix ? Math.max(1, ...data.rows.flatMap(row => row.slice(1).map(Math.abs))) : 1;
  const points = data.rows.map((row, i) => [horizontal === -1 ? i + 1 : row[horizontal], row[vertical]]).filter(point => point.every(Number.isFinite));

  const table = <div className="data-scroll"><table className="calculation-table">
    <thead><tr>{data.headers.map((name, i) => <th key={i}>{name}</th>)}</tr></thead>
    <tbody>{data.rows.slice(0, 500).map((row, i) => <tr key={i}>{row.map((value, j) => <td key={j}>{format(value)}</td>)}</tr>)}</tbody>
  </table></div>;

  return <>
    {data.matrix ? <div className="data-scroll"><table className="calculation-table tensor"><caption>Elastic constants (GPa)</caption>
      <thead><tr>{data.headers.map((name, i) => <th key={i}>{name}</th>)}</tr></thead>
      <tbody>{data.rows.map((row, i) => <tr key={i}>{row.map((value, j) => <td key={j} className={j === 0 ? undefined :
        'tensor-' + (value < 0 ? 'negative-' : 'positive-') + Math.min(4, Math.round(Math.abs(value) / maxTensorValue * 4))}>{format(value)}</td>)}</tr>)}</tbody>
    </table></div> : numeric.length > 0 ? <>
      <div className="chart-fields">
        <label className="field">Horizontal axis<select value={horizontal} onChange={e => setX(Number(e.target.value))}>
          <option value={-1}>Row number</option>
          {numeric.map(i => <option key={i} value={i}>{data.headers[i]}</option>)}
        </select></label>
        <label className="field">Vertical axis<select value={vertical} onChange={e => setY(Number(e.target.value))}>
          {numeric.map(i => <option key={i} value={i}>{data.headers[i]}</option>)}
        </select></label>
        <div className="segmented small" role="radiogroup" aria-label="Display">
          <button type="button" role="radio" aria-checked={view === 'chart'} onClick={() => setView('chart')}>Chart</button>
          <button type="button" role="radio" aria-checked={view === 'table'} onClick={() => setView('table')}>Table</button>
        </div>
      </div>
      {view === 'table' ? table : points.length ? <NumericPlot key={`${horizontal}-${vertical}`} points={points}
        xLabel={data.headers[horizontal] || 'Row number'} yLabel={data.headers[vertical]} />
        : <p className="muted">No paired numerical values in the selected columns.</p>}
    </> : table}
    {data.metrics && Object.keys(data.metrics).length > 0 && <div className="metric-grid">{Object.entries(data.metrics).map(([key, value]) =>
      <MetricTile key={key} name={key} value={value} />)}</div>}
    {data.truncated && <p className="muted small">Preview limited to the first 2,000 rows. Download the source file for all values.</p>}
  </>;
}

function NumericPlot({ points, xLabel, yLabel }) {
  const [hover, setHover] = useState(null);
  const { sx, sy, xmin, xmax, ymin, ymax, path, monotonic } = useMemo(() => {
    const bounds = axis => {
      const values = points.map(point => point[axis]);
      const low = Math.min(...values), high = Math.max(...values);
      const pad = low === high ? Math.abs(low) * .05 || .5 : (high - low) * .05;
      return [low - pad, high + pad];
    };
    const [xmin, xmax] = bounds(0), [ymin, ymax] = bounds(1);
    const sx = value => 105 + (value - xmin) / (xmax - xmin) * 615;
    const sy = value => 244 - (value - ymin) / (ymax - ymin) * 210;
    const monotonic = points.every((point, i) => i === 0 || point[0] >= points[i - 1][0]);
    const path = points.map(([px, py], i) => `${i ? 'L' : 'M'}${sx(px).toFixed(1)} ${sy(py).toFixed(1)}`).join(' ');
    return { sx, sy, xmin, xmax, ymin, ymax, path, monotonic };
  }, [points]);
  const ticks = [0, .25, .5, .75, 1];

  function onMove(event) {
    const svg = event.currentTarget;
    const rect = svg.getBoundingClientRect();
    const px = (event.clientX - rect.left) / rect.width * 750;
    let best = null, bestDistance = Infinity;
    for (const point of points) {
      const distance = Math.abs(sx(point[0]) - px);
      if (distance < bestDistance) { bestDistance = distance; best = point; }
    }
    setHover(best);
  }

  return <div className="plot-wrap">
    <svg className="numeric-plot" viewBox="0 0 750 320" role="img" aria-label={yLabel + ' versus ' + xLabel}
      onMouseMove={onMove} onMouseLeave={() => setHover(null)}>
      <defs><linearGradient id="plotFill" x1="0" x2="0" y1="0" y2="1">
        <stop offset="0%" className="stop-top" /><stop offset="100%" className="stop-bottom" />
      </linearGradient></defs>
      {ticks.map(t => {
        const xv = xmin + t * (xmax - xmin), yv = ymin + t * (ymax - ymin);
        return <g key={t}>
          <path className="plot-grid" d={`M105 ${sy(yv)}H720 M${sx(xv)} 34V244`} />
          <text x={sx(xv)} y="267" textAnchor="middle">{format(xv)}</text>
          <text x="96" y={sy(yv) + 4} textAnchor="end">{format(yv)}</text>
        </g>;
      })}
      <path className="plot-axis" d="M105 34V244H720" />
      {monotonic && points.length > 1 && <>
        <path className="plot-area" d={`${path} L${sx(points.at(-1)[0])} 244 L${sx(points[0][0])} 244 Z`} fill="url(#plotFill)" />
        <path className="plot-line" d={path} pathLength="1" />
      </>}
      {points.length <= 400 && points.map(([px, py], i) => <circle key={i} className="plot-point" cx={sx(px)} cy={sy(py)} r={points.length > 150 ? 2 : 3.5} />)}
      {points.length > 400 && !monotonic && points.map(([px, py], i) => <circle key={i} className="plot-point" cx={sx(px)} cy={sy(py)} r={1.6} />)}
      {hover && <g className="plot-hover">
        <path d={`M${sx(hover[0])} 34V244`} />
        <circle cx={sx(hover[0])} cy={sy(hover[1])} r="6" />
      </g>}
      <text x="412" y="302" textAnchor="middle" className="axis-label">{xLabel}</text>
      <text transform="translate(18 139) rotate(-90)" textAnchor="middle" className="axis-label">{yLabel}</text>
    </svg>
    {hover && <div className="plot-tooltip" style={{ left: `${sx(hover[0]) / 750 * 100}%`, top: `${sy(hover[1]) / 320 * 100}%` }}>
      <span>{xLabel}: <strong>{format(hover[0])}</strong></span><span>{yLabel}: <strong>{format(hover[1])}</strong></span>
    </div>}
  </div>;
}
