import React, { useEffect, useRef, useState } from 'react';
import { JMOL_COLORS, JMOL_DEFAULT } from './jmolColors.js';
import { Icon } from './ui.jsx';

// This viewer follows upstream Masgent's structure viewer (aguang5241/Masgent,
// src/masgent/utils/utils.py, visualize_structure): 3Dmol.js, orthographic projection, white
// background, the structure loaded as a CIF, every element drawn as a Jmol-coloured sphere whose
// 3Dmol `scale` is upstream's radius × 0.3, the unit cell, Rotate X/Y/Z (15°), Reset, Save and an
// element legend.

/** Jmol colour of an element, as the upstream legend shows it. */
export const atomColor = symbol => JMOL_COLORS[symbol] || JMOL_DEFAULT;

// Upstream "Default radii" table, copied unchanged.
const ATOM_RADII_REAL = {
  H: 0.46, He: 1.22, Li: 1.57, Be: 1.12, B: 0.81, C: 0.77, N: 0.74, O: 0.74, F: 0.72, Ne: 1.60,
  Na: 1.91, Mg: 1.60, Al: 1.43, Si: 1.18, P: 1.10, S: 1.04, Cl: 0.99, Ar: 1.92, K: 2.35, Ca: 1.97,
  Sc: 1.64, Ti: 1.47, V: 1.35, Cr: 1.29, Mn: 1.37, Fe: 1.26, Co: 1.25, Ni: 1.25, Cu: 1.28, Zn: 1.37,
  Ga: 1.53, Ge: 1.22, As: 1.21, Se: 1.04, Br: 1.14, Kr: 1.98, Rb: 2.50, Sr: 2.15, Y: 1.82, Zr: 1.60,
  Nb: 1.47, Mo: 1.40, Tc: 1.35, Ru: 1.34, Rh: 1.34, Pd: 1.37, Ag: 1.44, Cd: 1.52, In: 1.67, Sn: 1.58,
  Sb: 1.41, Te: 1.37, I: 1.33, Xe: 2.18, Cs: 2.71, Ba: 2.24, La: 1.88, Ce: 1.82, Pr: 1.82, Nd: 1.82,
  Pm: 1.81, Sm: 1.81, Eu: 2.06, Gd: 1.79, Tb: 1.77, Dy: 1.77, Ho: 1.76, Er: 1.75, Tm: 1.00, Yb: 1.94,
  Lu: 1.72, Hf: 1.59, Ta: 1.47, W: 1.41, Re: 1.37, Os: 1.35, Ir: 1.36, Pt: 1.39, Au: 1.44, Hg: 1.55,
  Tl: 1.71, Pb: 1.75, Bi: 1.82, Po: 1.77, At: 0.62, Rn: 0.80, Fr: 1.00, Ra: 2.35, Ac: 2.03, Th: 1.80,
  Pa: 1.63, U: 1.56, Np: 1.56, Pu: 1.64, Am: 1.73, Cm: 0.80, Bk: 0.80, Cf: 0.80, Es: 0.80, Fm: 0.80,
  Md: 0.80, No: 0.80, Lr: 0.80, Rf: 0.80, Db: 0.80, Sg: 0.80, Bh: 0.80, Hs: 0.80, Mt: 0.80, Ds: 0.80,
  Rg: 0.80, Cn: 0.80, Nh: 0.80, Fl: 0.80, Mc: 0.80, Lv: 0.80, Ts: 0.80, Og: 0.80,
};
// "Scale radii for better visualization"
const ATOM_RADII_SCALED = Object.fromEntries(Object.entries(ATOM_RADII_REAL).map(([elem, radius]) => [elem, radius * 0.3]));

let library;
const load3Dmol = () => (library ||= import('3dmol').then(module => module.default?.createViewer ? module.default : module));

function inverse(m) {
  const [a, b, c] = m;
  const d = a[0] * (b[1] * c[2] - b[2] * c[1]) - a[1] * (b[0] * c[2] - b[2] * c[0]) + a[2] * (b[0] * c[1] - b[1] * c[0]);
  if (!d) return null;
  return [
    [(b[1] * c[2] - b[2] * c[1]) / d, (c[1] * a[2] - c[2] * a[1]) / d, (a[1] * b[2] - a[2] * b[1]) / d],
    [(b[2] * c[0] - b[0] * c[2]) / d, (c[2] * a[0] - c[0] * a[2]) / d, (a[2] * b[0] - a[0] * b[2]) / d],
    [(b[0] * c[1] - b[1] * c[0]) / d, (c[0] * a[1] - c[1] * a[0]) / d, (a[0] * b[1] - a[1] * b[0]) / d],
  ];
}

const norm = v => Math.hypot(...v);
const angle = (u, v) => Math.acos(Math.max(-1, Math.min(1, (u[0] * v[0] + u[1] * v[1] + u[2] * v[2]) / (norm(u) * norm(v))))) * 180 / Math.PI;

/** The structure as a P1 CIF, as pymatgen's structure.to(fmt='cif') writes it for upstream. */
function cellOf(structure) {
  const [a, b, c] = structure.lattice;
  return { lengths: structure.lengths || [norm(a), norm(b), norm(c)], angles: structure.angles || [angle(b, c), angle(a, c), angle(a, b)] };
}

function fractional(structure) {
  const inv = inverse(structure.lattice);
  return structure.sites.map(({ position: p }) => inv ? [0, 1, 2].map(i => p[0] * inv[0][i] + p[1] * inv[1][i] + p[2] * inv[2][i]) : p);
}

export function structureToCif(structure) {
  const { lengths, angles } = cellOf(structure);
  const fracs = fractional(structure);
  const counts = {};
  const rows = structure.sites.map((site, index) => {
    const frac = fracs[index];
    counts[site.element] = (counts[site.element] || 0) + 1;
    return `  ${site.element}  ${site.element}${counts[site.element] - 1}  1  ${frac.map(x => x.toFixed(8)).join('  ')}  1`;
  });
  const f = n => n.toFixed(8);
  return [
    `data_${(structure.formula || 'structure').replace(/\s+/g, '')}`,
    "_symmetry_space_group_name_H-M   'P 1'",
    `_cell_length_a   ${f(lengths[0])}`, `_cell_length_b   ${f(lengths[1])}`, `_cell_length_c   ${f(lengths[2])}`,
    `_cell_angle_alpha   ${f(angles[0])}`, `_cell_angle_beta   ${f(angles[1])}`, `_cell_angle_gamma   ${f(angles[2])}`,
    '_symmetry_Int_Tables_number   1',
    'loop_', ' _symmetry_equiv_pos_site_id', ' _symmetry_equiv_pos_as_xyz', "  1  'x, y, z'",
    'loop_', ' _atom_site_type_symbol', ' _atom_site_label', ' _atom_site_symmetry_multiplicity',
    ' _atom_site_fract_x', ' _atom_site_fract_y', ' _atom_site_fract_z', ' _atom_site_occupancy',
    ...rows, '',
  ].join('\n');
}

// ---- Labels: the one addition to upstream; off by default so the default view stays identical ----

const MAX_LABELS = 60;

/** Builds the scene with upstream's model and styling, plus element labels when asked. */
function drawScene(viewer, structure, { labels }) {
  viewer.removeAllLabels(); viewer.removeAllModels();
  const model = viewer.addModel(structureToCif(structure), 'cif');
  // Apply custom radii
  Object.entries(ATOM_RADII_SCALED).forEach(([elem, radius]) => {
    viewer.setStyle({ elem }, { sphere: { scale: radius, colorscheme: 'Jmol' } });
  });
  viewer.addUnitCell(model);
  const atoms = model.selectedAtoms();
  const labelled = labels && atoms.length <= MAX_LABELS;
  if (labelled) {
    for (const atom of atoms) {
      viewer.addLabel(atom.elem, { position: { x: atom.x, y: atom.y, z: atom.z }, inFront: true, fontSize: 12, fontColor: 'black',
        backgroundColor: 'white', backgroundOpacity: 0.75, borderThickness: 0, alignment: 'centerLeft', screenOffset: { x: 8, y: 0 } });
    }
  }
  return { model, shown: atoms.length, labelled };
}

export function CrystalCanvas({ structure, onStats }) {
  const host = useRef(null);
  const viewerRef = useRef(null);
  const libRef = useRef(null);
  const baseView = useRef(null);
  const [legend, setLegend] = useState([]);
  const [error, setError] = useState('');
  const [showLabels, setShowLabels] = useState(false);
  const [note, setNote] = useState('');
  const options = useRef({ labels: false });
  options.current = { labels: showLabels };

  const render = (keepView) => {
    const viewer = viewerRef.current, $3Dmol = libRef.current;
    if (!viewer || !$3Dmol) return;
    const view = keepView ? viewer.getView() : null;
    const scene = drawScene(viewer, structure, options.current);
    if (view) viewer.setView(view); else viewer.zoomTo();
    viewer.render();
    setNote(options.current.labels && !scene.labelled ? `Labels are shown for up to ${MAX_LABELS} atoms.` : '');
    onStats?.({ shown: scene.shown, truncated: false });
    return scene;
  };

  useEffect(() => {
    let alive = true, observer;
    setError('');
    load3Dmol().then($3Dmol => {
      if (!alive || !host.current) return;
      host.current.innerHTML = '';
      libRef.current = $3Dmol;
      const viewer = $3Dmol.createViewer(host.current, { backgroundColor: 'white' });
      viewerRef.current = viewer;
      viewer.setProjection('orthographic');
      const scene = render(false);
      baseView.current = viewer.getView();
      // Build legend from Jmol colors of displayed elements
      const atoms = scene.model.selectedAtoms();
      const elements = [...new Set(atoms.map(atom => atom.elem))].sort();
      setLegend(elements.map(el => [el, '#' + ($3Dmol.elementColors.Jmol[el] || 0xAAAAAA).toString(16).padStart(6, '0')]));
      observer = new ResizeObserver(() => { viewer.resize(); viewer.render(); });
      observer.observe(host.current);
    }).catch(failure => { if (alive) setError(`3D viewer could not start: ${failure.message}`); });
    return () => {
      alive = false;
      observer?.disconnect();
      viewerRef.current?.clear?.();
      viewerRef.current = null;
    };
  }, [structure]);

  const firstToggle = useRef(true);
  useEffect(() => {
    if (firstToggle.current) { firstToggle.current = false; return; }
    render(true);
  }, [showLabels]);

  const withViewer = action => () => { const viewer = viewerRef.current; if (viewer) { action(viewer); viewer.render(); } };
  const rotate = axis => withViewer(viewer => viewer.rotate(15, axis));
  const resetView = withViewer(viewer => { if (baseView.current) viewer.setView(baseView.current); viewer.zoomTo(); });
  const save = withViewer(viewer => {
    // Upstream saves the canvas at devicePixelRatio (or 2×) resolution.
    const canvas = viewer.getCanvas();
    const width = canvas.width, height = canvas.height;
    const scale = window.devicePixelRatio || 2;
    canvas.width = width * scale; canvas.height = height * scale;
    viewer.render();
    const link = document.createElement('a');
    link.href = canvas.toDataURL('image/png');
    link.download = `${structure.formula || 'structure'}_structure.png`;
    document.body.appendChild(link); link.click(); document.body.removeChild(link);
    canvas.width = width; canvas.height = height;
  });

  return <>
    <div className="crystal-stage masgent-viewer">
      <div ref={host} className="masgent-viewer-canvas" role="img"
        aria-label={`3D ${structure.formula} crystal structure (3Dmol.js). Drag to rotate, scroll to zoom.`} />
      {error && <p className="alert alert-error masgent-viewer-error" role="alert">{error}</p>}
      <div className="mv-overlay mv-title">Masgent Structure Viewer (Powered by 3Dmol.js)</div>
      {legend.length > 0 && <div className="mv-overlay mv-legend">
        <strong>Elements</strong>
        {legend.map(([el, hex]) => <div key={el} className="mv-legend-item"><span className="mv-color-box" style={{ background: hex }} />{el}</div>)}
      </div>}
      <div className="mv-overlay mv-instructions"><strong>Instructions:</strong><br />* Drag to rotate<br />* Scroll to zoom</div>
    </div>
    <div className="mv-toolbar" role="toolbar" aria-label="Structure viewer controls">
      <div className="mv-group" role="group" aria-label="Rotate 15°">
        {['x', 'y', 'z'].map(axis => <button key={axis} type="button" className="mv-btn" onClick={rotate(axis)} title={`Rotate 15° about the ${axis} axis`}>
          <Icon name="rotate" size={14} /> Rotate {axis.toUpperCase()}</button>)}
      </div>
      <div className="mv-group">
        <button type="button" className="mv-btn" onClick={resetView} title="Back to the starting view"><Icon name="restore" size={14} /> Reset</button>
        <button type="button" className="mv-btn" onClick={save} title="Download the view as a PNG image"><Icon name="camera" size={14} /> Save</button>
      </div>
      <button type="button" className="mv-btn mv-toggle" aria-pressed={showLabels} onClick={() => setShowLabels(value => !value)}
        title="Show the element symbol next to each atom"><span className="mv-check" aria-hidden="true" /> Labels</button>
    </div>
    {note && <p className="muted small">{note}</p>}
  </>;
}
