import React, { useRef, useState } from 'react';

const energies = ['material', 'engine', 'energy_ev_atom', 'dft_energy_ev_atom'];
const timings = ['atom_count', 'engine', 'elapsed_seconds'];
const models = ['SevenNet', 'CHGNet', 'Orb-v3', 'MatterSim', 'DFT (VASP)'];
const colors = ['#35699d', '#c65f24', '#288254', '#ab3c49', '#66549d'];

export function benchmarkRows(input, headers) {
  const [header, ...lines] = input.trim().split(/\r?\n/);
  const cells = line => line.split(',').map(value => value.trim());
  const columns = cells(header);
  if (columns.length !== headers.length || headers.some((h, i) => h !== columns[i])) {
    throw Error('Expected columns: ' + headers.join(', '));
  }
  const rows = lines.filter(line => line.trim());
  if (!rows.length || rows.length > 500) throw Error('Provide between 1 and 500 benchmark measurements.');
  const seen = new Set();
  const references = new Map();
  return rows.map(line => {
    const [key, model, measured, reference] = cells(line);
    const elapsed = headers === timings;
    const group = elapsed ? Number(key) : key;
    const value = Number(measured);
    const baseline = Number(reference);
    if (cells(line).length !== headers.length || !key || !models.includes(model)
      || !measured || !Number.isFinite(value)
      || (elapsed ? !Number.isSafeInteger(group) || group < 1 || value <= 0
        : model === models.at(-1) || !reference || !Number.isFinite(baseline) || !Number.isFinite(value - baseline))) {
      throw Error('Invalid benchmark measurement: ' + line.slice(0, 100));
    }
    const id = JSON.stringify([group, model]);
    if (seen.has(id)) throw Error('Duplicate measurement for ' + key + ' and ' + model + '.');
    seen.add(id);
    if (!elapsed && references.has(group) && references.get(group) !== baseline) {
      throw Error('Use one DFT reference energy for ' + group + '.');
    }
    references.set(group, baseline);
    return { group, model, value: elapsed ? value : value - baseline };
  });
}

function Panel({ rows, runtime }) {
  const groups = [...new Set(rows.map(row => row.group))];
  if (runtime) groups.sort((a, b) => a - b);
  const series = models.filter(model => rows.some(row => row.model === model));
  const plotted = rows.map(row => runtime ? Math.log10(row.value) : row.value);
  const min = runtime ? Math.floor(Math.min(...plotted)) : Math.min(0, ...plotted);
  const max = runtime ? Math.ceil(Math.max(...plotted)) : Math.max(0, ...plotted);
  const low = min === max ? min - 1 : min;
  const high = min === max ? max + 1 : max;
  const y = value => 312 - (value - low) * 252 / (high - low);
  const width = 407 / groups.length;
  const x = group => {
    if (!runtime) return 66 + (groups.indexOf(group) + .5) * width;
    const first = Math.log2(groups[0]), last = Math.log2(groups.at(-1));
    return first === last ? 268 : 77 + (Math.log2(group) - first) * 383 / (last - first);
  };
  const tick = value => runtime ? Number((10 ** value).toPrecision(2)).toExponential() : Number(value.toPrecision(3));
  const yLabel = runtime ? 'Elapsed time (s, log scale)' : 'MLP − DFT energy (eV/atom)';
  return <g>
    <text x="66" y="30" fontSize="17" fontWeight="600">{runtime ? '(b) Runtime scaling' : '(a) Energy difference vs DFT'}</text>
    {[0, .25, .5, .75, 1].map(fraction => {
      const value = low + fraction * (high - low), pos = y(value);
      return <g key={fraction}><path d={`M66 ${pos}H473`} stroke="#d5dce5" />
        <text x="59" y={pos + 4} textAnchor="end">{tick(value)}</text></g>;
    })}
    <path d="M66 60V312H473" fill="none" stroke="#34465a" />
    {!runtime && <path d={`M66 ${y(0)}H473`} stroke="#34465a" strokeDasharray="4 3" />}
    {groups.filter((_, i) => i % Math.ceil(groups.length / 12) === 0 || i === groups.length - 1).map(group =>
      <text key={group} transform={`translate(${x(group)},328) rotate(${runtime ? 0 : -40})`}
        textAnchor={runtime ? 'middle' : 'end'}>{group}</text>)}
    <text x="270" y="382" textAnchor="middle">{runtime ? 'Number of atoms (log scale)' : 'Material'}</text>
    <text transform="translate(17,185) rotate(-90)" textAnchor="middle">{yLabel}</text>
    {series.map((model, index) => {
      const color = colors[models.indexOf(model)];
      const values = rows.filter(row => row.model === model);
      const sorted = runtime ? values.sort((a, b) => a.group - b.group) : values;
      const bar = width * .78 / series.length;
      return <g key={model} fill={color}>
        {runtime && <polyline fill="none" stroke={color} strokeWidth="1.6" strokeDasharray="4 3"
          points={sorted.map(row => `${x(row.group)},${y(Math.log10(row.value))}`).join(' ')} />}
        {sorted.map(row => {
          const tip = <title>{model} · {row.group}: {row.value.toPrecision(5)} {runtime ? 's' : 'eV/atom'}</title>;
          return runtime ? <circle key={row.group} cx={x(row.group)} cy={y(Math.log10(row.value))} r="4">{tip}</circle>
            : <rect key={row.group} x={x(row.group) - width * .39 + bar * index} y={Math.min(y(0), y(row.value))}
              width={bar * .9} height={Math.max(1, Math.abs(y(row.value) - y(0)))}>{tip}</rect>;
        })}
        <rect x={68 + index * 80} y="397" width="8" height="8" />
        <text x={80 + index * 80} y="405" fill="#172b42">{model}</text>
      </g>;
    })}
  </g>;
}

export function MlpBenchmark() {
  const [energyCsv, setEnergyCsv] = useState('');
  const [timingCsv, setTimingCsv] = useState('');
  const [charts, setCharts] = useState(null);
  const [error, setError] = useState('');
  const svg = useRef(null);
  function generate(event) {
    event.preventDefault();
    setError('');
    try {
      setCharts({ energy: benchmarkRows(energyCsv, energies), runtime: benchmarkRows(timingCsv, timings) });
    } catch (failure) {
      setError(failure.message);
    }
  }
  function download() {
    const markup = new XMLSerializer().serializeToString(svg.current);
    const url = URL.createObjectURL(new Blob([markup], { type: 'image/svg+xml' }));
    const link = document.createElement('a');
    link.href = url;
    link.download = 'masgent-mlp-benchmark.svg';
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
  return <details className="card inset">
    <summary>MLP benchmark against DFT</summary>
    <p>Generate the two Figure 11 panels from measured energies and runtimes. Use matching structures for the energy comparison. Enter one measurement per engine and material or atom count.</p>
    <form onSubmit={generate}>
      <label>Energy CSV<textarea rows="4" required value={energyCsv} onChange={event => setEnergyCsv(event.target.value)}
        placeholder={energies.join(',')} /></label>
      <label>Runtime CSV<textarea rows="4" required value={timingCsv} onChange={event => setTimingCsv(event.target.value)}
        placeholder={timings.join(',')} /></label>
      <button className="btn btn-primary">Generate benchmark plots</button>
    </form>
    {error && <p className="error" role="alert">{error}</p>}
    {charts && <figure>
      <svg ref={svg} xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1000 425" width="100%" role="img"
        aria-label="MLP energy differences and runtime scaling benchmarks" fontFamily="system-ui" fontSize="11" fill="#172b42">
        <rect width="1000" height="425" fill="white" />
        <Panel rows={charts.energy} />
        <g transform="translate(500,0)"><Panel rows={charts.runtime} runtime /></g>
      </svg>
      <button className="btn btn-ghost" onClick={download}>Download SVG</button>
    </figure>}
  </details>;
}
