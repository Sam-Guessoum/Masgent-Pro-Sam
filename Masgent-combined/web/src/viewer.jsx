import React, { useEffect, useMemo, useRef, useState } from 'react';
import { Icon } from './ui.jsx';

const initialView = { tilt: 0.49, turn: -0.58, zoom: 1 };
const edges = Array.from({ length: 8 }, (_, i) => [1, 2, 4].filter(bit => !(i & bit)).map(bit => [i, i | bit])).flat();
const reducedMotion = () => window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
const MAX_ATOMS = 1600;

const colors = ['#1b72e7', '#ed724a', '#16a384', '#9765d9', '#ce476c', '#e2a234', '#4097a3'];
const atomColors = { H: '#dfe6ef', C: '#526076', N: '#3b6fe0', O: '#ef4f4a', F: '#7cd36b', Na: '#a66ee8', Mg: '#5fcf5a', Al: '#8fb3d6', Si: '#e3b47a', P: '#f39a3c', S: '#e9c63a', Cl: '#3fbf6a', K: '#9a5be0', Ca: '#55c27a', Ti: '#9aa3ad', Fe: '#e0703f', Co: '#e98aa3', Ni: '#5fbf8e', Cu: '#d0844b', Zn: '#8189c8', Ga: '#c69a92', As: '#bd82e3', Se: '#d8913a', Sr: '#2fa7a0', Mo: '#5ab4b5', Te: '#c27a3d', Pb: '#5a6b86', La: '#5cc3e8', Sc: '#c9c9c9', Cr: '#8a9bd6', Mn: '#a079c7' };
export const atomColor = (symbol, number = 0) => atomColors[symbol] || colors[number % colors.length];

// Covalent radii in Å (Cordero et al., Dalton Trans. 2008). Used for bond detection and, at true
// relative scale, for ball sizes. Atoms are always drawn in Å, the same units as the lattice.
const covalent = { H: .31, He: .28, Li: 1.28, Be: .96, B: .84, C: .76, N: .71, O: .66, F: .57, Ne: .58, Na: 1.66, Mg: 1.41, Al: 1.21, Si: 1.11, P: 1.07, S: 1.05, Cl: 1.02, Ar: 1.06,
  K: 2.03, Ca: 1.76, Sc: 1.7, Ti: 1.6, V: 1.53, Cr: 1.39, Mn: 1.39, Fe: 1.32, Co: 1.26, Ni: 1.24, Cu: 1.32, Zn: 1.22, Ga: 1.22, Ge: 1.2, As: 1.19, Se: 1.2, Br: 1.2, Kr: 1.16,
  Rb: 2.2, Sr: 1.95, Y: 1.9, Zr: 1.75, Nb: 1.64, Mo: 1.54, Tc: 1.47, Ru: 1.46, Rh: 1.42, Pd: 1.39, Ag: 1.45, Cd: 1.44, In: 1.42, Sn: 1.39, Sb: 1.39, Te: 1.38, I: 1.39, Xe: 1.4,
  Cs: 2.44, Ba: 2.15, La: 2.07, Ce: 2.04, Pr: 2.03, Nd: 2.01, Pm: 1.99, Sm: 1.98, Eu: 1.98, Gd: 1.96, Tb: 1.94, Dy: 1.92, Ho: 1.92, Er: 1.89, Tm: 1.9, Yb: 1.87, Lu: 1.87,
  Hf: 1.75, Ta: 1.7, W: 1.62, Re: 1.51, Os: 1.44, Ir: 1.41, Pt: 1.36, Au: 1.36, Hg: 1.32, Tl: 1.45, Pb: 1.46, Bi: 1.48, Po: 1.4, At: 1.5, Rn: 1.5,
  Fr: 2.6, Ra: 2.21, Ac: 2.15, Th: 2.06, Pa: 2, U: 1.96, Np: 1.9, Pu: 1.87, Am: 1.8, Cm: 1.69 };
const radiusOf = symbol => covalent[symbol] ?? 1.5;
// Ball radius as a fraction of the covalent radius. Space-filling uses the full radius, so bonded
// atoms touch exactly at their calculated separation; ball & stick shrinks every atom by the same
// factor, which keeps the size ratios between elements unchanged.
const RADIUS_FRACTION = { spacefill: 1, ballstick: 0.42 };
const WIRE_RADIUS = 0.16; // Å, the same for every element: wireframe shows positions, not sizes.
const BOND_RADIUS = 0.12; // Å

/** Atoms inside the cell (plus periodic images sitting on its faces) and the bonds between them. */
function buildModel(structure) {
  const [a, b, c] = structure.lattice;
  const d = a[0] * (b[1] * c[2] - b[2] * c[1]) - a[1] * (b[0] * c[2] - b[2] * c[0]) + a[2] * (b[0] * c[1] - b[1] * c[0]);
  if (!d) return { atoms: structure.sites.map(site => ({ element: site.element, position: site.position })), bonds: [], truncated: false };
  // Fractional coordinates through the inverse of the lattice matrix (rows are lattice vectors).
  const inv = [
    [(b[1] * c[2] - b[2] * c[1]) / d, (c[1] * a[2] - c[2] * a[1]) / d, (a[1] * b[2] - a[2] * b[1]) / d],
    [(b[2] * c[0] - b[0] * c[2]) / d, (c[2] * a[0] - c[0] * a[2]) / d, (a[2] * b[0] - a[0] * b[2]) / d],
    [(b[0] * c[1] - b[1] * c[0]) / d, (c[0] * a[1] - c[1] * a[0]) / d, (a[0] * b[1] - a[1] * b[0]) / d],
  ];
  const toFrac = p => [0, 1, 2].map(i => p[0] * inv[0][i] + p[1] * inv[1][i] + p[2] * inv[2][i]);
  const toCart = f => [0, 1, 2].map(i => f[0] * a[i] + f[1] * b[i] + f[2] * c[i]);
  const eps = 0.02;
  const atoms = [];
  let truncated = false;
  for (const site of structure.sites) {
    const frac = toFrac(site.position).map(x => x - Math.floor(x + 1e-6));
    const options = frac.map(x => (x < eps ? [x, x + 1] : [x]));
    for (const x of options[0]) for (const y of options[1]) for (const z of options[2]) {
      if (atoms.length >= MAX_ATOMS) { truncated = true; continue; }
      atoms.push({ element: site.element, position: toCart([x, y, z]) });
    }
  }
  const bonds = [];
  if (atoms.length <= 900) {
    for (let i = 0; i < atoms.length; i++) for (let j = i + 1; j < atoms.length; j++) {
      const distance = Math.hypot(atoms[i].position[0] - atoms[j].position[0], atoms[i].position[1] - atoms[j].position[1], atoms[i].position[2] - atoms[j].position[2]);
      const limit = (radiusOf(atoms[i].element) + radiusOf(atoms[j].element)) * 1.18 + 0.1;
      if (distance > 0.4 && distance < limit) bonds.push([i, j]);
    }
  }
  return { atoms, bonds: bonds.length > 2500 ? [] : bonds, truncated };
}

const STYLES = [['ballstick', 'Ball & stick'], ['spacefill', 'Space-filling'], ['wire', 'Wireframe']];

function useThemeName() {
  const [theme, setTheme] = useState(() => document.documentElement.dataset.theme || 'light');
  useEffect(() => {
    const observer = new MutationObserver(() => setTheme(document.documentElement.dataset.theme || 'light'));
    observer.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] });
    return () => observer.disconnect();
  }, []);
  return theme;
}

function shade(hex, amount) {
  const value = parseInt(hex.slice(1), 16);
  const channel = shift => Math.max(0, Math.min(255, Math.round(((value >> shift) & 255) * (1 + amount))));
  return `rgb(${channel(16)}, ${channel(8)}, ${channel(0)})`;
}

function mixColor(colorA, colorB, amount) {
  const parse = value => {
    if (value.startsWith('#')) { const n = parseInt(value.slice(1, 7), 16); return [(n >> 16) & 255, (n >> 8) & 255, n & 255]; }
    return (value.match(/\d+/g) || [128, 128, 128]).slice(0, 3).map(Number);
  };
  const [r1, g1, b1] = parse(colorA), [r2, g2, b2] = parse(colorB);
  return `rgb(${Math.round(r1 + (r2 - r1) * amount)}, ${Math.round(g1 + (g2 - g1) * amount)}, ${Math.round(b1 + (b2 - b1) * amount)})`;
}

export function CrystalCanvas({ structure, onStats }) {
  const ref = useRef(null);
  const drag = useRef(null);
  const [view, setView] = useState(initialView);
  const [showCell, setShowCell] = useState(true);
  const [showLabels, setShowLabels] = useState(true);
  const [showBonds, setShowBonds] = useState(true);
  const [style, setStyle] = useState('ballstick');
  const [spin, setSpin] = useState(() => !reducedMotion());
  const theme = useThemeName();
  const model = useMemo(() => buildModel(structure), [structure]);
  useEffect(() => { onStats?.({ bonds: model.bonds.length, shown: model.atoms.length, truncated: model.truncated }); }, [model]);
  const zoom = multiplier => setView(current => ({ ...current, zoom: Math.max(.35, Math.min(5, current.zoom * multiplier)) }));

  useEffect(() => {
    if (!spin) return undefined;
    let frame, last = performance.now();
    const step = now => {
      const dt = Math.min(64, now - last); last = now;
      if (!drag.current) setView(current => ({ ...current, turn: current.turn + dt * 0.00035 }));
      frame = requestAnimationFrame(step);
    };
    frame = requestAnimationFrame(step);
    return () => cancelAnimationFrame(frame);
  }, [spin]);

  useEffect(() => {
    const canvas = ref.current;
    const onWheel = event => { event.preventDefault(); zoom(event.deltaY < 0 ? 1.1 : 1 / 1.1); };
    canvas.addEventListener('wheel', onWheel, { passive: false });
    return () => canvas.removeEventListener('wheel', onWheel);
  }, []);

  useEffect(() => {
    const canvas = ref.current;
    const context = canvas.getContext('2d');
    if (!context) return undefined;
    const styles = getComputedStyle(document.documentElement);
    const css = (name, fallback) => styles.getPropertyValue(name).trim() || fallback;
    const cellColor = css('--cell-line', '#6b82a8'), rimColor = css('--atom-rim', '#344156'), textColor = css('--text', '#172033');
    const bondColor = css('--bond-line', '#808892'), haloColor = css('--label-halo', 'rgba(255,255,255,.85)');
    const corners = Array.from({ length: 8 }, (_, i) => [0, 1, 2].map(axis =>
      structure.lattice.reduce((sum, vector, n) => sum + ((i >>> n) & 1) * vector[axis], 0)));
    const center = corners[7].map(value => value / 2);
    const radius = Math.max(...corners.map(point => Math.hypot(...point.map((value, i) => value - center[i]))), 1);
    const labelled = model.atoms.length <= 48;
    const redraw = () => {
      const { width, height } = canvas.getBoundingClientRect();
      if (!width || !height) return;
      const dpr = window.devicePixelRatio || 1;
      canvas.width = Math.round(width * dpr);
      canvas.height = Math.round(height * dpr);
      context.setTransform(dpr, 0, 0, dpr, 0, 0);
      context.clearRect(0, 0, width, height);
      const scale = Math.min(width, height) * .46 * view.zoom / radius;
      const cosX = Math.cos(view.tilt), sinX = Math.sin(view.tilt);
      const cosY = Math.cos(view.turn), sinY = Math.sin(view.turn);
      const project = point => {
        const [x, y, z] = point.map((value, i) => value - center[i]);
        const horizontal = x * cosY + z * sinY;
        const depth = z * cosY - x * sinY;
        return [width / 2 + scale * horizontal, height / 2 - scale * (y * cosX - depth * sinX), y * sinX + depth * cosX];
      };
      const projected = corners.map(project);
      const atoms = model.atoms.map(atom => ({ ...atom, screen: project(atom.position) }));
      const depths = atoms.map(atom => atom.screen[2]);
      const near = Math.max(...depths, 1), far = Math.min(...depths, -1);
      // Same Å-to-pixel scale as the lattice, with no clamping or depth resizing, so every atom keeps
      // its true size relative to the cell and to the other elements.
      const ballRadius = atom => {
        const angstrom = style === 'wire' ? WIRE_RADIUS : radiusOf(atom.element) * RADIUS_FRACTION[style];
        return Math.max(0.75, scale * angstrom);
      };
      const draw = [];
      if (showCell) for (const [i, j] of edges) draw.push({ depth: (projected[i][2] + projected[j][2]) / 2 - 1e3, cell: [projected[i], projected[j]] });
      if (showBonds && style !== 'spacefill') {
        for (const [i, j] of model.bonds) draw.push({ depth: (atoms[i].screen[2] + atoms[j].screen[2]) / 2, bond: [atoms[i], atoms[j]] });
      }
      for (const atom of atoms) draw.push({ depth: atom.screen[2], atom });
      draw.sort((p, q) => p.depth - q.depth);
      context.lineCap = 'round';
      for (const item of draw) {
        if (item.cell) {
          const [p, q] = item.cell;
          context.beginPath(); context.strokeStyle = cellColor; context.lineWidth = 1.1; context.setLineDash([5, 4]);
          context.moveTo(p[0], p[1]); context.lineTo(q[0], q[1]); context.stroke(); context.setLineDash([]);
        } else if (item.bond) {
          const [p, q] = item.bond;
          const [px, py] = p.screen, [qx, qy] = q.screen;
          const mx = (px + qx) / 2, my = (py + qy) / 2;
          const thickness = Math.max(1, scale * BOND_RADIUS);
          context.lineWidth = thickness + 1.6; context.strokeStyle = rimColor; context.globalAlpha = .55;
          context.beginPath(); context.moveTo(px, py); context.lineTo(qx, qy); context.stroke();
          context.globalAlpha = 1; context.lineWidth = thickness;
          for (const [from, to, atom] of [[[px, py], [mx, my], p], [[mx, my], [qx, qy], q]]) {
            const base = atomColor(atom.element);
            context.strokeStyle = style === 'wire' ? base : mixColor(base, bondColor, .55);
            context.beginPath(); context.moveTo(from[0], from[1]); context.lineTo(to[0], to[1]); context.stroke();
          }
        } else {
          const { element, screen: [x, y, z] } = item.atom;
          const size = ballRadius(item.atom);
          const fog = (z - far) / (near - far || 1);
          const light = context.createRadialGradient(x - size * .32, y - size * .4, size * .05, x, y, size);
          light.addColorStop(0, '#ffffff');
          light.addColorStop(.32, atomColor(element));
          light.addColorStop(1, shade(atomColor(element), -0.4));
          context.beginPath();
          context.globalAlpha = 0.6 + fog * 0.4;
          context.strokeStyle = rimColor; context.lineWidth = .7; context.fillStyle = light;
          context.arc(x, y, size, 0, Math.PI * 2); context.fill(); context.stroke();
          context.globalAlpha = 1;
          if (showLabels && labelled) {
            context.font = `600 ${Math.max(10, Math.min(16, size * .9 + 6))}px system-ui, sans-serif`;
            context.textBaseline = 'middle';
            context.lineWidth = 3.5; context.strokeStyle = haloColor; context.fillStyle = textColor;
            context.strokeText(element, x + size + 3, y); context.fillText(element, x + size + 3, y);
          }
        }
      }
      // Axes triad (a, b, c) in the lower-left corner.
      const origin = [38, height - 34];
      const base = project(center);
      context.font = '700 11px system-ui, sans-serif'; context.textAlign = 'center';
      structure.lattice.forEach((vector, i) => {
        const length = Math.hypot(...vector) || 1;
        const tip = project(center.map((value, k) => value + vector[k] / length * radius * .5));
        const dx = tip[0] - base[0], dy = tip[1] - base[1];
        const k = 24 / Math.max(Math.hypot(dx, dy), 24);
        const ex = origin[0] + dx * k, ey = origin[1] + dy * k;
        context.strokeStyle = ['#e5534b', '#2fa86f', '#3b7ddd'][i]; context.fillStyle = context.strokeStyle; context.lineWidth = 2;
        context.beginPath(); context.moveTo(origin[0], origin[1]); context.lineTo(ex, ey); context.stroke();
        context.fillText('abc'[i], ex + (ex - origin[0]) * .25, ey + (ey - origin[1]) * .25 + 3);
      });
      context.textAlign = 'start';
    };
    const observer = new ResizeObserver(redraw);
    observer.observe(canvas);
    redraw();
    return () => observer.disconnect();
  }, [structure, model, view, showCell, showLabels, showBonds, style, theme]);

  function snapshot() {
    ref.current.toBlob(blob => {
      if (!blob) return;
      const url = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = url;
      link.download = `${structure.formula}_structure.png`;
      link.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    });
  }

  return <>
    <div className="crystal-stage">
      <canvas ref={ref} tabIndex={0} aria-label={`Interactive ${structure.formula} crystal with ${model.atoms.length} atoms and ${model.bonds.length} bonds. Drag or use arrow keys to rotate, scroll to zoom.`}
        onPointerDown={event => { event.currentTarget.setPointerCapture(event.pointerId); drag.current = [event.clientX, event.clientY]; }}
        onPointerMove={event => {
          if (!drag.current) return;
          const [x, y] = drag.current;
          drag.current = [event.clientX, event.clientY];
          setView(current => ({ ...current, tilt: current.tilt + (event.clientY - y) * .012, turn: current.turn + (event.clientX - x) * .012 }));
        }}
        onLostPointerCapture={() => { drag.current = null; }}
        onKeyDown={event => {
          const movement = { ArrowLeft: [0, -.16], ArrowRight: [0, .16], ArrowUp: [-.16, 0], ArrowDown: [.16, 0] }[event.key];
          if (event.key === '+' || event.key === '=') zoom(1.2);
          if (event.key === '-') zoom(1 / 1.2);
          if (!movement) return;
          event.preventDefault();
          setView(current => ({ ...current, tilt: current.tilt + movement[0], turn: current.turn + movement[1] }));
        }}
      />
      <div className="stage-overlay">
        <button type="button" className="stage-button" aria-label="Zoom in" title="Zoom in" onClick={() => zoom(1.2)}>+</button>
        <button type="button" className="stage-button" aria-label="Zoom out" title="Zoom out" onClick={() => zoom(1 / 1.2)}>−</button>
      </div>
    </div>
    <div className="viewer-toolbar">
      <div className="segmented small" role="radiogroup" aria-label="Display style">
        {STYLES.map(([id, label]) => <button key={id} type="button" role="radio" aria-checked={style === id} onClick={() => setStyle(id)}>{label}</button>)}
      </div>
      <button type="button" aria-pressed={showBonds} onClick={() => setShowBonds(!showBonds)} disabled={style === 'spacefill'}>Bonds</button>
      <button type="button" aria-pressed={showLabels} onClick={() => setShowLabels(!showLabels)}>Labels</button>
      <button type="button" aria-pressed={showCell} onClick={() => setShowCell(!showCell)}><Icon name="cube" size={14} /> Cell</button>
      <button type="button" aria-pressed={spin} onClick={() => setSpin(!spin)}><Icon name="rotate" size={14} /> Rotate</button>
    </div>
    <div className="viewer-toolbar">
      <span className="atom-size" title="Covalent radii (Cordero 2008), drawn in Å on the same scale as the lattice">
        {style === 'wire' ? 'Atom positions only' : style === 'spacefill' ? 'True scale · covalent radii' : 'True ratios · 0.42 × covalent radii'}</span>
      <button type="button" onClick={() => setView(initialView)}><Icon name="restore" size={14} /> Reset</button>
      <button type="button" onClick={snapshot}><Icon name="camera" size={14} /> PNG</button>
    </div>
  </>;
}
