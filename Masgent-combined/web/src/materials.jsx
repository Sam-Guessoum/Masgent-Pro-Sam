import React, { useEffect, useState } from 'react';
import { Icon, EmptyState, Skeleton } from './ui.jsx';
import { ApiKeyForm } from './pages/apikey.jsx';
import { CrystalCanvas, atomColor } from './viewer.jsx';
import { elementProps } from './elementProps.js';

const elementData = 'H:Hydrogen|He:Helium|Li:Lithium|Be:Beryllium|B:Boron|C:Carbon|N:Nitrogen|O:Oxygen|F:Fluorine|Ne:Neon|Na:Sodium|Mg:Magnesium|Al:Aluminum|Si:Silicon|P:Phosphorus|S:Sulfur|Cl:Chlorine|Ar:Argon|K:Potassium|Ca:Calcium|Sc:Scandium|Ti:Titanium|V:Vanadium|Cr:Chromium|Mn:Manganese|Fe:Iron|Co:Cobalt|Ni:Nickel|Cu:Copper|Zn:Zinc|Ga:Gallium|Ge:Germanium|As:Arsenic|Se:Selenium|Br:Bromine|Kr:Krypton|Rb:Rubidium|Sr:Strontium|Y:Yttrium|Zr:Zirconium|Nb:Niobium|Mo:Molybdenum|Tc:Technetium|Ru:Ruthenium|Rh:Rhodium|Pd:Palladium|Ag:Silver|Cd:Cadmium|In:Indium|Sn:Tin|Sb:Antimony|Te:Tellurium|I:Iodine|Xe:Xenon|Cs:Cesium|Ba:Barium|La:Lanthanum|Ce:Cerium|Pr:Praseodymium|Nd:Neodymium|Pm:Promethium|Sm:Samarium|Eu:Europium|Gd:Gadolinium|Tb:Terbium|Dy:Dysprosium|Ho:Holmium|Er:Erbium|Tm:Thulium|Yb:Ytterbium|Lu:Lutetium|Hf:Hafnium|Ta:Tantalum|W:Tungsten|Re:Rhenium|Os:Osmium|Ir:Iridium|Pt:Platinum|Au:Gold|Hg:Mercury|Tl:Thallium|Pb:Lead|Bi:Bismuth|Po:Polonium|At:Astatine|Rn:Radon|Fr:Francium|Ra:Radium|Ac:Actinium|Th:Thorium|Pa:Protactinium|U:Uranium|Np:Neptunium|Pu:Plutonium|Am:Americium|Cm:Curium|Bk:Berkelium|Cf:Californium|Es:Einsteinium|Fm:Fermium|Md:Mendelevium|No:Nobelium|Lr:Lawrencium|Rf:Rutherfordium|Db:Dubnium|Sg:Seaborgium|Bh:Bohrium|Hs:Hassium|Mt:Meitnerium|Ds:Darmstadtium|Rg:Roentgenium|Cn:Copernicium|Nh:Nihonium|Fl:Flerovium|Mc:Moscovium|Lv:Livermorium|Ts:Tennessine|Og:Oganesson';
const elements = Object.fromEntries(elementData.split('|').map((entry, index) => {
  const [symbol, name] = entry.split(':');
  return [symbol, { symbol, name, number: index + 1 }];
}));
const periods = [
  'H . . . . . . . . . . . . . . . . He',
  'Li Be . . . . . . . . . . B C N O F Ne',
  'Na Mg . . . . . . . . . . Al Si P S Cl Ar',
  'K Ca Sc Ti V Cr Mn Fe Co Ni Cu Zn Ga Ge As Se Br Kr',
  'Rb Sr Y Zr Nb Mo Tc Ru Rh Pd Ag Cd In Sn Sb Te I Xe',
  'Cs Ba Ln Hf Ta W Re Os Ir Pt Au Hg Tl Pb Bi Po At Rn',
  'Fr Ra An Rf Db Sg Bh Hs Mt Ds Rg Cn Nh Fl Mc Lv Ts Og',
  '. . . La Ce Pr Nd Pm Sm Eu Gd Tb Dy Ho Er Tm Yb Lu',
  '. . . Ac Th Pa U Np Pu Am Cm Bk Cf Es Fm Md No Lr',
];
const families = {
  'Alkali metal': 'Li Na K Rb Cs Fr',
  'Alkaline earth': 'Be Mg Ca Sr Ba Ra',
  'Metalloid': 'B Si Ge As Sb Te',
  'Nonmetal': 'H C N O P S Se',
  'Halogen': 'F Cl Br I At Ts',
  'Noble gas': 'He Ne Ar Kr Xe Rn Og',
  'Post-transition': 'Al Ga In Sn Tl Pb Bi Po Nh Fl Mc Lv',
};

function family(symbol, row) {
  if (row === 7) return 'Lanthanide';
  if (row === 8) return 'Actinide';
  return Object.keys(families).find(name => families[name].split(' ').includes(symbol)) || 'Transition metal';
}

const SUPERSCRIPT = { 0: '⁰', 1: '¹', 2: '²', 3: '³', 4: '⁴', 5: '⁵', 6: '⁶', 7: '⁷', 8: '⁸', 9: '⁹' };
// "[Ar] 3d6 4s2" -> "[Ar] 3d⁶ 4s²"
const configText = config => config.replace(/([spdf])(\d+)/g, (_, orbital, count) => orbital + [...count].map(d => SUPERSCRIPT[d]).join(''));
const signed = value => (value > 0 ? '+' : value < 0 ? '−' : '') + Math.abs(value);
const fixed = (value, digits) => Number(value).toFixed(digits).replace(/\.?0+$/, '');

function stateAtRoomTemperature({ mp, bp }) {
  if (bp != null && bp < 298.15) return 'Gas';
  if (mp != null && mp > 298.15) return 'Solid';
  if (mp != null && bp != null) return 'Liquid';
  return null;
}

/** The element under the pointer (or last one touched) with its properties; stays put after the pointer leaves. */
function ElementReadout({ element }) {
  if (!element) return <div className="element-readout" aria-live="polite">
    <span className="muted">Point at an element to see its properties. Click elements to filter crystals that contain all of them.</span>
  </div>;
  const props = elementProps[element.symbol] || {};
  const kelvin = value => value == null ? null : `${fixed(value, 1)} K`;
  const rows = [
    ['Atomic mass', props.m != null && `${fixed(props.m, 4)} u`],
    ['Electronegativity', props.x != null && `${props.x} (Pauling)`],
    ['Oxidation states', props.ox?.length && props.ox.map(signed).join(', ')],
    ['Atomic radius', props.r != null && `${props.r.toFixed(2)} Å`],
    ['Density', props.d != null && `${fixed(props.d, 3)} g/cm³`],
    ['Melting point', kelvin(props.mp)],
    ['Boiling point', kelvin(props.bp)],
    ['State at 25 °C', stateAtRoomTemperature(props)],
  ];
  const position = [props.b && `${props.b}-block`, props.g && `Group ${props.g}`, props.p && `Period ${props.p}`].filter(Boolean).join(' · ');
  return <div className="element-readout" aria-live="polite">
    <strong>{element.symbol}</strong>
    <div className="readout-body">
      <div className="readout-title"><b>{element.name}</b>{props.c && <span className="readout-config">{configText(props.c)}</span>}</div>
      <small>#{element.number} · {element.category}{position && ' · ' + position}</small>
      <dl className="readout-props">
        {rows.map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value || '—'}</dd></div>)}
      </dl>
    </div>
  </div>;
}

const catalogs = {
  all: 'All sources', bundled: 'Example crystals', mp: 'Materials Project', oqmd: 'OQMD',
  aflow: 'AFLOW', alexandria: 'Alexandria PBE', nomad: 'NOMAD',
};
const catalogLinks = {
  mp: 'https://next-gen.materialsproject.org/', oqmd: 'https://oqmd.org/materials/',
  aflow: 'https://www.aflowlib.org/', alexandria: 'https://alexandria.icams.rub.de/datasets.html',
  nomad: 'https://nomad-lab.eu/select-gui?destination=home',
};

export function MaterialsExplorer({ api, onError, useMaterial }) {
  const [entries, setEntries] = useState([]);
  const [selected, setSelected] = useState([]);
  const [query, setQuery] = useState('');
  const [active, setActive] = useState(null);
  const [loading, setLoading] = useState(true);
  const [source, setSource] = useState('bundled');
  const [hovered, setHovered] = useState(null);
  useEffect(() => {
    let current = true;
    api('/structures').then(items => {
      if (current) setEntries(items.map((item, index) => ({ ...item, index })));
    }).catch(error => { if (current) onError(error); })
      .finally(() => { if (current) setLoading(false); });
    return () => { current = false; };
  }, []);

  const matching = entries.filter(entry => selected.every(symbol => entry.elements.includes(symbol)) &&
    [entry.name, entry.formula].some(value => value.toLowerCase().includes(query.trim().toLowerCase())));
  const chosen = matching.find(entry => entry.index === active) || matching[0];
  const toggle = symbol => setSelected(current => current.includes(symbol)
    ? current.filter(item => item !== symbol) : [...current, symbol]);
  const present = new Set(entries.flatMap(entry => entry.elements));

  return <div className="stack-lg">
    <header className="page-head">
      <span className="page-icon"><Icon name="atom" size={22} /></span>
      <div><p className="eyebrow">Crystal databases</p><h1>Materials explorer</h1>
        <p className="muted">Search crystal databases, inspect structures in 3D, and carry your selection into a calculation.</p></div>
    </header>
    <section className="card elements-panel" aria-label="Periodic table">
      <div className="explorer-toolbar">
        <div className="source-tabs" role="tablist" aria-label="Catalog">
          {Object.entries(catalogs).map(([id, label]) => <button key={id} role="tab" aria-selected={source === id}
            onClick={() => { setSource(id); setQuery(''); }}>{label}</button>)}
        </div>
        <div className="explorer-search">
          <div className="input-icon"><Icon name="search" size={16} />
            <input type="search" aria-label="Search" placeholder={source !== 'bundled' ? 'Formula (e.g. LiFePO4) or record ID' : 'Filter by formula or name'} value={query}
              onChange={event => setQuery(event.target.value)} /></div>
          <button className="btn btn-ghost btn-sm" disabled={!query && !selected.length}
            onClick={() => { setSelected([]); setQuery(''); }}>Clear filters</button>
        </div>
      </div>
      <div className="periodic-scroll"><div className="periodic-table">
        {periods.flatMap((period, row) => period.split(' ').map((symbol, column) => {
          const element = elements[symbol];
          if (!element && symbol === '.') return <span key={row + ':' + column} aria-hidden="true" />;
          if (!element) return <span key={symbol} className="series-marker" title={symbol === 'Ln' ? 'Lanthanides' : 'Actinides'}>{symbol === 'Ln' ? '57–71' : '89–103'}</span>;
          const category = family(symbol, row);
          const dim = source === 'bundled' && !present.has(symbol);
          return <button key={symbol} className={'element-tile ' + category.toLowerCase().replaceAll(' ', '-') + (dim ? ' dim' : '')}
            type="button" title={element.name + ' · ' + category} aria-label={element.name + ' (' + symbol + ')'}
            aria-pressed={selected.includes(symbol)} onClick={() => toggle(symbol)}
            onMouseEnter={() => setHovered({ ...element, category })} onFocus={() => setHovered({ ...element, category })}>
            <small>{element.number}</small><strong>{symbol}</strong>
          </button>;
        }))}
        <ElementReadout element={hovered} />
      </div></div>
      <div className="family-legend" aria-label="Element categories">
        {[...Object.keys(families), 'Transition metal', 'Lanthanide', 'Actinide'].map(name =>
          <span key={name} className={name.toLowerCase().replaceAll(' ', '-')}><i />{name}</span>)}
      </div>
      {selected.length > 0 && <div className="element-filters" aria-label="Selected elements">
        {selected.map(symbol => <button key={symbol} onClick={() => toggle(symbol)}
          aria-label={'Remove ' + elements[symbol].name}>{symbol} <Icon name="close" size={12} /></button>)}
      </div>}
    </section>
    {source === 'all' ? <AllSources api={api} onError={onError} query={query} selected={selected} useMaterial={useMaterial} /> :
    source !== 'bundled' ? <OnlineCatalog key={source} source={source} api={api} onError={onError} query={query} selected={selected} useMaterial={useMaterial} /> :
    <div className="materials-layout">
      <section className="card material-list">
        <h2>Example crystals <span className="count">{matching.length}</span></h2>
        {loading && <Skeleton lines={5} />}
        {!loading && !matching.length && <EmptyState icon="search" title="No matches"><p className="muted">No bundled structures match these filters.</p></EmptyState>}
        <div className="material-rows">{matching.map(entry => <button key={entry.index} className="material-row"
          aria-pressed={chosen?.index === entry.index} onClick={() => setActive(entry.index)}>
          <strong>{entry.formula}</strong><span>{entry.name}</span>
        </button>)}</div>
        {chosen && <button className="btn btn-primary btn-block use-material" onClick={() => useMaterial(chosen.name)}>
          <Icon name="play" size={14} /> Use {chosen.formula} in a tool</button>}
      </section>
      {chosen && <CrystalPreview key={chosen.index} endpoint={'/structures/' + chosen.index} api={api} onError={onError} />}
    </div>}
  </div>;
}

function OnlineCatalog({ source, api, onError, query, selected, useMaterial }) {
  const [request, setRequest] = useState(null);
  const [response, setResponse] = useState(null);
  const [chosen, setChosen] = useState('');
  const [cursors, setCursors] = useState({});
  const [status, setStatus] = useState(source === 'mp' ? null : true);
  const [error, setError] = useState('');
  const root = source === 'mp' ? '/materials-project' : '/catalogs/' + source;
  useEffect(() => {
    if (source !== 'mp') return;
    api('/materials-project/status').then(data => setStatus(data.configured)).catch(onError);
  }, []);
  useEffect(() => {
    if (!request) return;
    let active = true;
    const params = new URLSearchParams(request);
    api(root + '/search?' + params).then(data => {
      if (!active) return;
      setResponse(data);
      if (data.cursor) setCursors(current => ({ ...current, [request.page + 1]: data.cursor }));
      setChosen(data.items[0]?.material_id || '');
    }).catch(error => {
      if (!active) return;
      if (error.status === 401) onError(error);
      else setError(error.message);
    });
    return () => { active = false; };
  }, [request]);

  function search(page, newSearch = false) {
    setError('');
    if (newSearch) setCursors({});
    setResponse(null);
    setChosen('');
    setRequest(newSearch ? { query: query.trim(), elements: selected.join(','), page, cursor: '' } :
      { ...request, page, cursor: cursors[page] || '' });
  }
  const canSearch = Boolean(query.trim() || selected.length);

  return <div className="materials-layout">
    <section className="card material-list">
      <h2>{catalogs[source]}</h2>
      <a className="catalog-source" href={catalogLinks[source]} target="_blank" rel="noreferrer">Source and citation ↗</a>
      {source === 'mp' && status !== null && <ApiKeyForm compact onChange={next => setStatus(next.configured)} />}
      {source !== 'mp' && <p className="open-catalog-note"><Icon name="check" size={13} />
        <span><b>Open database · no API key needed.</b> {catalogs[source]} is publicly searchable through the OPTIMADE standard.</span></p>}
      {status === true && <form onSubmit={event => { event.preventDefault(); if (canSearch) search(0, true); }}>
        <button className="btn btn-primary btn-block" disabled={!canSearch || (request && !response && !error)}>
          <Icon name="search" size={14} /> {canSearch ? `Search ${catalogs[source]}` : 'Type a formula or pick elements'}</button>
      </form>}
      {request && !response && !error && <Skeleton lines={5} />}
      {error && <p className="alert alert-error" role="alert"><Icon name="alert" size={16} /> {error}</p>}
      {response && <p className="muted small">{Number.isFinite(response.total) ? response.total.toLocaleString() + ' matches' : `Page ${request.page + 1} · ${response.items.length} records`}</p>}
      {response && !response.items.length && <EmptyState icon="search" title="No records found" />}
      <div className="material-rows">{response?.items.map(item => <button key={item.material_id} className="material-row"
        aria-pressed={item.material_id === chosen} onClick={() => setChosen(item.material_id)}>
        <strong>{item.formula_pretty}</strong><span>{item.material_id}</span>
      </button>)}</div>
      {chosen && <button className="btn btn-primary btn-block use-material" onClick={() => useMaterial(source + ':' + chosen)}>
        <Icon name="play" size={14} /> Use {chosen} in a tool</button>}
      {response && <div className="pager">
        <button type="button" className="btn btn-ghost btn-sm" disabled={request.page === 0} onClick={() => search(request.page - 1)}>Previous</button>
        <span className="muted small">Page {request.page + 1}</span>
        <button type="button" className="btn btn-ghost btn-sm" disabled={(typeof response.more === 'boolean' ? !response.more : (request.page + 1) * 25 >= response.total) || request.page >= 10000}
          onClick={() => search(request.page + 1)}>Next</button>
      </div>}
    </section>
    {chosen ? <CrystalPreview key={chosen} endpoint={root + '/structure' + (source === 'mp' ? '/' : '?id=') + encodeURIComponent(chosen)}
      api={api} onError={onError} /> : <section className="card crystal-panel placeholder-panel">
      <EmptyState icon="atom" title="No crystal selected"><p className="muted">Search the catalog, then pick a record to preview it in 3D.</p></EmptyState></section>}
  </div>;
}

const rowsPerPage = 25;
const maxBatches = 5;

function AllSources({ api, onError, query, selected, useMaterial }) {
  const [request, setRequest] = useState(null);
  const [response, setResponse] = useState(null);
  const [error, setError] = useState('');
  const [page, setPage] = useState(0);
  const [chosen, setChosen] = useState('');
  useEffect(() => {
    if (!request) return;
    let active = true;
    let timer;
    async function poll(retry) {
      const params = new URLSearchParams({ query: request.query, elements: request.elements, pages: request.pages });
      if (retry) params.set('retry', '1');
      try {
        const data = await api('/catalogs/all/search?' + params);
        if (!active) return;
        setResponse(data);
        if (data.pending) timer = setTimeout(() => poll(false), 2000);
      } catch (error) {
        if (!active) return;
        if (error.status === 401) onError(error);
        else setError(error.message);
      }
    }
    poll(true);
    return () => { active = false; clearTimeout(timer); };
  }, [request]);

  function search() {
    setError('');
    setResponse(null);
    setPage(0);
    setChosen('');
    setRequest({ query: query.trim(), elements: selected.join(','), pages: 1 });
  }

  // The choice names a source record, so it survives regrouping as slow catalogs answer.
  const key = record => record.source + ':' + record.id;
  const items = response?.items || [];
  const item = items.find(entry => entry.records.some(record => key(record) === chosen));
  const record = item?.records.find(entry => key(entry) === chosen);
  const lastPage = Math.max(0, Math.ceil(items.length / rowsPerPage) - 1);
  const shownPage = Math.min(page, lastPage);
  const moreSources = response?.sources.filter(source => source.more) || [];
  const canLoadMore = moreSources.some(source => !source.full) && request.pages < maxBatches;
  const duplicates = response ? response.records - items.length : 0;
  const waiting = response?.sources.filter(source => source.pending).map(source => catalogs[source.id]) || [];
  const failed = response?.sources.filter(source => source.message && !source.skipped && !source.pending)
    .map(source => catalogs[source.id]) || [];
  const endpoint = record && (record.source === 'bundled' ? '/structures/' + record.index
    : record.source === 'mp' ? '/materials-project/structure/' + encodeURIComponent(record.id)
      : '/catalogs/' + record.source + '/structure?id=' + encodeURIComponent(record.id));

  const canSearch = Boolean(query.trim() || selected.length);

  return <div className="materials-layout">
    <section className="card material-list">
      <h2>All sources</h2>
      <p className="muted small">Records with the same formula and crystal structure are combined. Magnetic order is not compared.</p>
      <form onSubmit={event => { event.preventDefault(); if (canSearch) search(); }}>
        <button className="btn btn-primary btn-block" disabled={!canSearch}>
          <Icon name="search" size={14} /> {canSearch ? 'Search all sources' : 'Type a formula or pick elements'}</button>
      </form>
      {error && <p className="alert alert-error" role="alert"><Icon name="alert" size={16} /> {error}</p>}
      {request && !response && !error && <Skeleton lines={5} />}
      {response && <>
        <p className="muted small" role="status">{items.length.toLocaleString()} unique {items.length === 1 ? 'material' : 'materials'} · {duplicates.toLocaleString()} {duplicates === 1 ? 'duplicate' : 'duplicates'} combined</p>
        {waiting.length > 0 && <p className="muted small">Still searching {waiting.join(', ')}…</p>}
        {failed.length > 0 && <p className="muted small">{failed.join(', ')} did not answer.{' '}
          {!response.pending && <button type="button" className="link-button" onClick={() => setRequest({ ...request })}>Retry</button>}</p>}
        {!items.length && !response.pending && <EmptyState icon="search" title="No records found" />}
      </>}
      <div className="material-rows">{items.slice(shownPage * rowsPerPage, (shownPage + 1) * rowsPerPage).map(entry => <button key={key(entry.records[0])}
        className="material-row merged-row" aria-pressed={entry === item} onClick={() => setChosen(key(entry.records[0]))}>
        <span className="merged-name"><strong>{entry.formula}</strong><span>{entry.spacegroup || 'Not compared'}</span></span>
        <span className="chips merged-sources">{[...new Set(entry.records.map(record => record.source))].map(source =>
          <span key={source} className="chip">{catalogs[source]}</span>)}</span>
      </button>)}</div>
      {items.length > 0 && <div className="pager">
        <button type="button" className="btn btn-ghost btn-sm" disabled={shownPage === 0} onClick={() => setPage(shownPage - 1)}>Previous</button>
        <span className="muted small">Page {shownPage + 1} of {lastPage + 1}</span>
        <button type="button" className="btn btn-ghost btn-sm" disabled={shownPage === lastPage} onClick={() => setPage(shownPage + 1)}>Next</button>
      </div>}
      {canLoadMore && <button className="btn btn-ghost btn-block" disabled={response.pending}
        onClick={() => setRequest({ ...request, pages: request.pages + 1 })}>Load more records</button>}
      {response && !canLoadMore && moreSources.length > 0 && !response.pending &&
        <p className="muted small">The limit per catalog was reached. Narrow the search to see the rest.</p>}
    </section>
    {record ? <div className="merged-detail">
      <section className="card record-choice">
        <label>Source record ({item.records.length})<select value={chosen} onChange={event => setChosen(event.target.value)}>
          {item.records.map(entry => <option key={key(entry)} value={key(entry)}>{catalogs[entry.source]} · {entry.id}</option>)}
        </select></label>
        {catalogLinks[record.source] && <a className="catalog-source" href={catalogLinks[record.source]} target="_blank" rel="noreferrer">Source and citation ↗</a>}
        <button className="btn btn-primary btn-block use-material"
          onClick={() => useMaterial(record.source === 'bundled' ? record.id : chosen)}>
          <Icon name="play" size={14} /> Use {record.id} in a tool</button>
      </section>
      <CrystalPreview key={endpoint} endpoint={endpoint} api={api} onError={onError} />
    </div> : <section className="card crystal-panel placeholder-panel">
      <EmptyState icon="atom" title="No crystal selected"><p className="muted">Search all sources, then pick a material to preview it in 3D.</p></EmptyState></section>}
  </div>;
}

export function CrystalPreview({ endpoint, api, onError }) {
  const [structure, setStructure] = useState(null);
  const [error, setError] = useState('');
  const [stats, setStats] = useState(null);
  useEffect(() => {
    let current = true;
    api(endpoint).then(data => { if (current) setStructure(data); }).catch(error => {
      if (!current) return;
      if (error.status === 401) onError(error);
      else setError(error.message);
    });
    return () => { current = false; };
  }, [endpoint]);
  const counts = structure ? structure.sites.reduce((acc, site) => ({ ...acc, [site.element]: (acc[site.element] || 0) + 1 }), {}) : {};
  const volume = structure ? Math.abs(det(structure.lattice)) : 0;
  return <section className="card crystal-panel fade-in">
    <h2>{structure ? <>{structure.formula} <span className="muted">crystal structure</span></> : 'Crystal structure'}</h2>
    {error && <p className="alert alert-error" role="alert"><Icon name="alert" size={16} /> {error}</p>}
    {!structure && !error && <div className="crystal-loading"><span className="spinner spinner-lg" /><p className="muted">Loading crystal structure…</p></div>}
    {structure && <>
      <CrystalCanvas structure={structure} onStats={setStats} />
      <div className="crystal-legend">
        {Object.entries(counts).map(([symbol, count]) => <span key={symbol}>
          <i className="swatch" style={{ background: atomColor(symbol) }} />{symbol} · {elements[symbol]?.name || symbol} <small>×{count}</small>
        </span>)}
      </div>
      {stats?.truncated && <p className="muted small">Large structure: only the first atoms are drawn in the viewer.</p>}
      <dl className="crystal-metrics">
        <div><dt>Sites</dt><dd>{structure.sites.length}</dd></div>
        <div><dt>a / b / c (Å)</dt><dd>{structure.lengths.map(n => n.toFixed(3)).join(' / ')}</dd></div>
        <div><dt>α / β / γ (°)</dt><dd>{structure.angles.map(n => n.toFixed(2)).join(' / ')}</dd></div>
        <div><dt>Volume (Å³)</dt><dd>{volume.toFixed(2)}</dd></div>
        <div><dt>Density (atoms/Å³)</dt><dd>{volume ? (structure.sites.length / volume).toFixed(4) : '—'}</dd></div>
        {stats && <div><dt>Bonds drawn</dt><dd>{stats.bonds}</dd></div>}
      </dl>
    </>}
  </section>;
}

function det(m) {
  return m[0][0] * (m[1][1] * m[2][2] - m[1][2] * m[2][1]) - m[0][1] * (m[1][0] * m[2][2] - m[1][2] * m[2][0]) + m[0][2] * (m[1][0] * m[2][1] - m[1][1] * m[2][0]);
}
