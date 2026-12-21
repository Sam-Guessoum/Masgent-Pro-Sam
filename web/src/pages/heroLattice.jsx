import React, { memo, useEffect, useRef, useState } from 'react';
import { atomColor } from '../viewer.jsx';

// Conventional cubic cells in units where the cell spans -1..1 on each axis.
const corners = [-1, 1].flatMap(x => [-1, 1].flatMap(y => [-1, 1].map(z => [x, y, z])));
const faces = [0, 1, 2].flatMap(axis => [-1, 1].map(sign => { const p = [0, 0, 0]; p[axis] = sign; return p; }));
const grid3 = Array.from({ length: 27 }, (_, i) => [i % 3, Math.floor(i / 3) % 3, Math.floor(i / 9)].map(n => n - 1));
const distance = (a, b) => Math.hypot(a[0] - b[0], a[1] - b[1], a[2] - b[2]);

const STRUCTURES = [
  { id: 'nacl', name: 'Rock salt', formula: 'NaCl', group: 'Fm3̄m',
    species: { Na: { name: 'Sodium', site: 'Octahedral cation', size: 7.5 }, Cl: { name: 'Chlorine', site: 'Octahedral anion', size: 10.5 } },
    atoms: grid3.map(p => ({ p, el: (p[0] + p[1] + p[2] + 3) % 2 ? 'Na' : 'Cl' })), bond: 1 },
  { id: 'perovskite', name: 'Perovskite', formula: 'SrTiO₃', group: 'Pm3̄m',
    species: { Sr: { name: 'Strontium', site: 'A-site, 12-fold', size: 11 }, Ti: { name: 'Titanium', site: 'B-site, TiO₆ octahedron', size: 8.5 }, O: { name: 'Oxygen', site: 'Octahedron vertex', size: 7 } },
    atoms: [...corners.map(p => ({ p, el: 'Sr' })), { p: [0, 0, 0], el: 'Ti' }, ...faces.map(p => ({ p, el: 'O' }))],
    bond: 1, bondPairs: ['Ti', 'O'] },
  { id: 'diamond', name: 'Diamond', formula: 'Si', group: 'Fd3̄m',
    species: { Si: { name: 'Silicon', site: 'Tetrahedral, 4 neighbours', size: 8.5 } },
    // fcc sites plus four tetrahedral sites at (¼,¼,¼)-type positions.
    atoms: [...corners, ...faces, [-.5, -.5, -.5], [.5, .5, -.5], [.5, -.5, .5], [-.5, .5, .5]].map(p => ({ p, el: 'Si' })), bond: Math.sqrt(3) / 2 },
  { id: 'bcc', name: 'Body-centred cubic', formula: 'Fe', group: 'Im3̄m',
    species: { Fe: { name: 'Iron', site: '8 nearest neighbours', size: 11 } },
    atoms: [...corners, [0, 0, 0]].map(p => ({ p, el: 'Fe' })), bond: Math.sqrt(3) },
];
STRUCTURES.forEach(s => {
  s.bonds = s.atoms.flatMap((a, i) => s.atoms.slice(i + 1).map((b, k) => [i, i + 1 + k])
    .filter(([, j]) => Math.abs(distance(a.p, s.atoms[j].p) - s.bond) < 1e-6)
    .filter(([, j]) => !s.bondPairs || new Set([a.el, s.atoms[j].el]).size === 2 && s.bondPairs.includes(a.el) && s.bondPairs.includes(s.atoms[j].el)));
});
const EDGES = corners.flatMap((a, i) => corners.slice(i + 1).filter(b => distance(a, b) === 2).map(b => [a, b]));

const SPACING = 52, CAMERA = 480, AUTO_SPEED = 0.28, IDLE_MS = 2200;

function project([x, y, z], yaw, pitch) {
  const [cy, sy, cp, sp] = [Math.cos(yaw), Math.sin(yaw), Math.cos(pitch), Math.sin(pitch)];
  const x1 = x * cy + z * sy, z1 = -x * sy + z * cy;
  const y2 = y * cp - z1 * sp, z2 = y * sp + z1 * cp;
  const s = CAMERA / (CAMERA - z2 * SPACING);
  return { x: x1 * SPACING * s, y: y2 * SPACING * s, z: z2, s };
}

/** The SVG and its animation loop. Memoised so hover-label updates never re-render the reordered atoms. */
const LatticeCanvas = memo(function LatticeCanvas({ structure, hoveredRef, onHover }) {
  const svg = useRef(null);
  const view = useRef({ yaw: 0.65, pitch: -0.42, vYaw: AUTO_SPEED, vPitch: 0, drag: null, lastInput: -Infinity });

  useEffect(() => {
    const root = svg.current, atomLayer = root.querySelector('.lattice-atoms');
    const circles = [...atomLayer.children];
    const bonds = [...root.querySelectorAll('.lattice-bonds line')];
    const edges = [...root.querySelectorAll('.lattice-cell line')];
    const still = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    const v = view.current;
    let frame, last = performance.now();

    const draw = now => {
      const dt = Math.min(0.05, (now - last) / 1000); last = now;
      if (!v.drag) {
        const idle = now - v.lastInput > IDLE_MS;
        const target = idle && !still ? AUTO_SPEED : 0;
        v.vYaw += (target - v.vYaw) * Math.min(1, dt * (idle ? 1.2 : 3));
        v.vPitch *= Math.exp(-dt * 3);
        v.yaw += v.vYaw * dt;
        v.pitch = Math.max(-1.3, Math.min(1.3, v.pitch + v.vPitch * dt));
      }
      const pts = structure.atoms.map(a => project(a.p, v.yaw, v.pitch));
      const hovered = hoveredRef.current;
      pts.forEach((pt, i) => {
        const c = circles[i], size = structure.species[structure.atoms[i].el].size;
        c.setAttribute('cx', pt.x.toFixed(2)); c.setAttribute('cy', pt.y.toFixed(2));
        c.setAttribute('r', (size * pt.s * (hovered === i ? 1.25 : 1)).toFixed(2));
        c.classList.toggle('is-hovered', hovered === i);
        c.style.opacity = hovered != null && hovered !== i ? 0.45 : 0.62 + 0.38 * (pt.z + 1.75) / 3.5;
      });
      [...pts.keys()].sort((a, b) => pts[a].z - pts[b].z).forEach(i => atomLayer.appendChild(circles[i]));
      structure.bonds.forEach(([a, b], i) => {
        const l = bonds[i];
        l.setAttribute('x1', pts[a].x); l.setAttribute('y1', pts[a].y);
        l.setAttribute('x2', pts[b].x); l.setAttribute('y2', pts[b].y);
        const touched = hovered === a || hovered === b;
        l.style.opacity = touched ? 0.95 : 0.22 + 0.4 * ((pts[a].z + pts[b].z) / 2 + 1.75) / 3.5;
        l.classList.toggle('is-hovered', touched);
      });
      EDGES.forEach(([a, b], i) => {
        const p = project(a, v.yaw, v.pitch), q = project(b, v.yaw, v.pitch), l = edges[i];
        l.setAttribute('x1', p.x); l.setAttribute('y1', p.y); l.setAttribute('x2', q.x); l.setAttribute('y2', q.y);
      });
      frame = requestAnimationFrame(draw);
    };
    frame = requestAnimationFrame(draw);
    return () => cancelAnimationFrame(frame);
  }, [structure, hoveredRef]);

  const v = view.current;
  const onPointerDown = event => {
    event.currentTarget.setPointerCapture(event.pointerId);
    v.drag = { x: event.clientX, y: event.clientY, t: performance.now() };
    v.vYaw = v.vPitch = 0; v.lastInput = performance.now();
  };
  const onPointerMove = event => {
    if (!v.drag) return;
    const now = performance.now(), dt = Math.max(1, now - v.drag.t) / 1000;
    const dx = (event.clientX - v.drag.x) * 0.012, dy = (event.clientY - v.drag.y) * 0.012;
    v.yaw += dx; v.pitch = Math.max(-1.3, Math.min(1.3, v.pitch - dy));
    v.vYaw = dx / dt * 0.6; v.vPitch = -dy / dt * 0.6;
    v.drag = { x: event.clientX, y: event.clientY, t: now }; v.lastInput = now;
  };
  const endDrag = () => { v.drag = null; v.lastInput = performance.now(); };
  const onKeyDown = event => {
    const step = { ArrowLeft: [-0.15, 0], ArrowRight: [0.15, 0], ArrowUp: [0, 0.15], ArrowDown: [0, -0.15] }[event.key];
    if (!step) return;
    event.preventDefault();
    v.yaw += step[0]; v.pitch = Math.max(-1.3, Math.min(1.3, v.pitch + step[1])); v.vYaw = 0; v.lastInput = performance.now();
  };

  return <svg ref={svg} className="lattice" viewBox="-120 -120 240 240" tabIndex={0}
    aria-label={`${structure.name} ${structure.formula} crystal. Drag or use the arrow keys to rotate.`}
    onPointerDown={onPointerDown} onPointerMove={onPointerMove} onPointerUp={endDrag} onPointerCancel={endDrag}
    onKeyDown={onKeyDown} onPointerLeave={() => onHover(null)}>
    <defs>
      {Object.keys(structure.species).map(el => <radialGradient key={el} id={'hero-atom-' + el} cx="35%" cy="30%" r="72%">
        <stop offset="0" stopColor="#fff" stopOpacity=".95" />
        <stop offset=".42" stopColor={atomColor(el)} />
        <stop offset="1" style={{ stopColor: `color-mix(in srgb, ${atomColor(el)} 50%, #000)` }} />
      </radialGradient>)}
    </defs>
    <g className="lattice-cell">{EDGES.map((_, i) => <line key={i} />)}</g>
    <g className="lattice-bonds">{structure.bonds.map((_, i) => <line key={i} />)}</g>
    <g className="lattice-atoms">{structure.atoms.map((atom, i) => <circle key={i} fill={`url(#hero-atom-${atom.el})`}
      onPointerEnter={() => onHover(i)} onPointerLeave={() => onHover(null)} />)}</g>
  </svg>;
});

/** Interactive crystal showcase for the dashboard hero. */
export function HeroLattice() {
  const [index, setIndex] = useState(0);
  const [hovered, setHovered] = useState(null);
  const [touched, setTouched] = useState(false);
  const hoveredRef = useRef(null);
  const structure = STRUCTURES[index];
  const onHover = useRef(i => { hoveredRef.current = i; setHovered(i); }).current;
  const atom = hovered != null ? structure.atoms[hovered] : null;
  const info = atom && structure.species[atom.el];
  const neighbours = hovered != null ? structure.bonds.filter(b => b.includes(hovered)).length : 0;

  return <div className="hero-lattice" onPointerDown={() => setTouched(true)}>
    <div className="hero-lattice-stage">
      <LatticeCanvas key={structure.id} structure={structure} hoveredRef={hoveredRef} onHover={onHover} />
      <div className={'hero-lattice-tip' + (info ? ' show' : '')} aria-live="polite">
        {info && <>
          <span className="hero-lattice-swatch" style={{ background: atomColor(atom.el) }} />
          <span><b>{atom.el}</b> {info.name}<small>{info.site}{neighbours ? ` · ${neighbours} bond${neighbours > 1 ? 's' : ''} shown` : ''}</small></span>
        </>}
      </div>
      <span className={'hero-lattice-hint' + (touched ? ' hide' : '')}>Drag to rotate</span>
    </div>
    <div className="hero-lattice-caption">
      <div>
        <strong>{structure.formula}</strong> <span>{structure.name}</span> <small>{structure.group}</small>
      </div>
      <div className="hero-lattice-legend">
        {Object.entries(structure.species).map(([el, s]) => <span key={el} title={s.name}>
          <i style={{ background: atomColor(el) }} />{el}</span>)}
      </div>
    </div>
    <div className="hero-lattice-switch" role="tablist" aria-label="Crystal structure">
      {STRUCTURES.map((s, i) => <button key={s.id} type="button" role="tab" aria-selected={i === index}
        onClick={() => { setIndex(i); onHover(null); }}>{s.formula}</button>)}
    </div>
  </div>;
}
