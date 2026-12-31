import React, { useEffect, useRef } from 'react';

/* Element colours (Jmol) used for a few of the drifting atoms, so the field reads as matter, not confetti. */
const ELEMENTS = ['#ff0d0d', '#f0c8a0', '#bfc2c7', '#e06633', '#3050f8', '#ffff30', '#7d80b0', '#ab5cf2'];
const LINK = 132;          // px: atoms closer than this are bonded
const POINTER = 190;       // px: reach of the cursor

/**
 * Full-screen animated atomic network behind the sign-in page.
 * Atoms drift with depth parallax, bond to near neighbours and lean towards the cursor.
 * Colours come from the theme tokens and follow theme changes; reduced motion draws one still frame.
 */
export function LoginScene() {
  const ref = useRef(null);

  useEffect(() => {
    const canvas = ref.current;
    const ctx = canvas.getContext('2d');
    const still = matchMedia('(prefers-reduced-motion: reduce)').matches;
    let width = 0, height = 0, dpr = 1, frame = 0, atoms = [], palette = {};
    const pointer = { x: -9999, y: -9999, active: false };

    function readPalette() {
      const css = getComputedStyle(document.documentElement);
      const dark = document.documentElement.dataset.theme === 'dark';
      palette = {
        dark,
        a: css.getPropertyValue('--accent').trim() || '#2f54c8',
        b: css.getPropertyValue('--accent-2').trim() || '#1d7c8c',
        line: dark ? '150, 172, 240' : '47, 84, 200',
        lineAlpha: dark ? .22 : .16,
      };
    }

    function seed() {
      const count = Math.min(120, Math.max(36, Math.round(width * height / 13000)));
      atoms = Array.from({ length: count }, (_, i) => {
        const z = .35 + Math.random() * .65;                     // depth: far atoms are small, dim and slow
        const element = Math.random() < .22 ? ELEMENTS[i % ELEMENTS.length] : null;
        return { x: Math.random() * width, y: Math.random() * height, z,
          vx: (Math.random() - .5) * .28 * z, vy: (Math.random() - .5) * .28 * z,
          r: (element ? 2.6 : 1.7) + z * (element ? 2.6 : 1.6), element, phase: Math.random() * Math.PI * 2 };
      });
    }

    function resize() {
      dpr = Math.min(window.devicePixelRatio || 1, 2);
      width = canvas.clientWidth; height = canvas.clientHeight;
      canvas.width = Math.round(width * dpr); canvas.height = Math.round(height * dpr);
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      seed();
    }

    function step(t) {
      ctx.clearRect(0, 0, width, height);
      for (const atom of atoms) {
        if (!still) {
          atom.x += atom.vx; atom.y += atom.vy;
          if (pointer.active) {                                     // gentle pull towards the cursor
            const dx = pointer.x - atom.x, dy = pointer.y - atom.y, d = Math.hypot(dx, dy);
            if (d < POINTER && d > 1) { atom.x += dx / d * .35 * atom.z; atom.y += dy / d * .35 * atom.z; }
          }
          if (atom.x < -20) atom.x = width + 20; else if (atom.x > width + 20) atom.x = -20;
          if (atom.y < -20) atom.y = height + 20; else if (atom.y > height + 20) atom.y = -20;
        }
      }
      // bonds
      ctx.lineWidth = 1;
      for (let i = 0; i < atoms.length; i++) {
        const a = atoms[i];
        for (let j = i + 1; j < atoms.length; j++) {
          const b = atoms[j], dx = a.x - b.x, dy = a.y - b.y;
          if (Math.abs(dx) > LINK || Math.abs(dy) > LINK) continue;
          const d = Math.hypot(dx, dy);
          if (d >= LINK) continue;
          ctx.strokeStyle = `rgba(${palette.line}, ${(1 - d / LINK) * palette.lineAlpha * Math.min(a.z, b.z) * 1.6})`;
          ctx.beginPath(); ctx.moveTo(a.x, a.y); ctx.lineTo(b.x, b.y); ctx.stroke();
        }
        if (pointer.active) {
          const d = Math.hypot(a.x - pointer.x, a.y - pointer.y);
          if (d < POINTER) {
            ctx.strokeStyle = `rgba(${palette.line}, ${(1 - d / POINTER) * palette.lineAlpha * 2.2})`;
            ctx.beginPath(); ctx.moveTo(a.x, a.y); ctx.lineTo(pointer.x, pointer.y); ctx.stroke();
          }
        }
      }
      // atoms
      for (const atom of atoms) {
        const pulse = still ? 1 : 1 + Math.sin(t / 1400 + atom.phase) * .08;
        const r = atom.r * pulse;
        const colour = atom.element || (atom.z > .7 ? palette.a : palette.b);
        const g = ctx.createRadialGradient(atom.x - r * .35, atom.y - r * .35, r * .1, atom.x, atom.y, r);
        g.addColorStop(0, palette.dark ? 'rgba(255,255,255,.9)' : 'rgba(255,255,255,.95)');
        g.addColorStop(.35, colour); g.addColorStop(1, colour);
        ctx.globalAlpha = (palette.dark ? .55 : .45) * atom.z + (atom.element ? .2 : 0);
        if (atom.element && atom.z > .6) { ctx.shadowColor = colour; ctx.shadowBlur = 12; }
        ctx.fillStyle = g; ctx.beginPath(); ctx.arc(atom.x, atom.y, r, 0, Math.PI * 2); ctx.fill();
        ctx.shadowBlur = 0;
      }
      ctx.globalAlpha = 1;
      if (!still) frame = requestAnimationFrame(step);
    }

    const onMove = event => { const box = canvas.getBoundingClientRect(); pointer.x = event.clientX - box.left; pointer.y = event.clientY - box.top; pointer.active = true; };
    const onLeave = () => { pointer.active = false; };
    const onVisibility = () => { cancelAnimationFrame(frame); if (!document.hidden && !still) frame = requestAnimationFrame(step); };
    const themeWatch = new MutationObserver(() => { readPalette(); if (still) step(0); });
    const sizeWatch = new ResizeObserver(() => { resize(); if (still) step(0); });

    readPalette(); resize();
    themeWatch.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] });
    sizeWatch.observe(canvas);
    window.addEventListener('pointermove', onMove, { passive: true });
    document.addEventListener('pointerleave', onLeave);
    document.addEventListener('visibilitychange', onVisibility);
    frame = requestAnimationFrame(step);
    return () => {
      cancelAnimationFrame(frame); themeWatch.disconnect(); sizeWatch.disconnect();
      window.removeEventListener('pointermove', onMove); document.removeEventListener('pointerleave', onLeave);
      document.removeEventListener('visibilitychange', onVisibility);
    };
  }, []);

  return <canvas ref={ref} className="login-scene" aria-hidden="true" />;
}
