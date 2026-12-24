import React, { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { Icon } from './ui.jsx';

const MIN_ZOOM = 0.1, MAX_ZOOM = 10, STEP = 1.25;
const clamp = (value, low, high) => Math.min(high, Math.max(low, value));

/**
 * Full-screen figure viewer. Rendered into <body> so it is always centred on the screen, whatever
 * the page layout. The figure opens fitted to the window; zoom with the buttons, the mouse wheel
 * (towards the cursor), double-click, + / - / 0 / 1 or a pinch; drag to pan; arrows switch figure.
 *
 * images: [{ src, name, download? }]
 */
export function ImageViewer({ images, index, onIndex, onClose }) {
  const image = images[index];
  const stage = useRef(null);
  const dialog = useRef(null);
  const pointers = useRef(new Map());
  const gesture = useRef(null);
  const [natural, setNatural] = useState(null);       // { w, h } of the loaded image
  const [view, setView] = useState({ scale: 1, x: 0, y: 0 });
  const [fitScale, setFitScale] = useState(1);
  const [animate, setAnimate] = useState(true);
  const [dragging, setDragging] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const [failed, setFailed] = useState(false);

  const fit = useCallback(() => {
    const box = stage.current?.getBoundingClientRect();
    if (!box || !natural) return 1;
    return Math.min((box.width - 48) / natural.w, (box.height - 48) / natural.h, 1.5);
  }, [natural]);

  const reset = useCallback((smooth = true) => {
    const scale = fit();
    setFitScale(scale);
    setAnimate(smooth);
    setView({ scale, x: 0, y: 0 });
  }, [fit]);

  // New figure: wait for it to load, then fit it.
  useEffect(() => { setNatural(null); setLoaded(false); setFailed(false); }, [image?.src]);
  useLayoutEffect(() => { if (natural) reset(false); }, [natural, reset]);
  useEffect(() => {
    const onResize = () => { if (natural) reset(false); };
    window.addEventListener('resize', onResize);
    return () => window.removeEventListener('resize', onResize);
  }, [natural, reset]);

  /** Zoom to `next` keeping the point (px, py), relative to the stage centre, fixed on screen. */
  const zoomTo = useCallback((next, px = 0, py = 0, smooth = true) => {
    setAnimate(smooth);
    setView(current => {
      const scale = clamp(next, Math.min(MIN_ZOOM, fitScale), MAX_ZOOM);
      const k = scale / current.scale;
      return { scale, x: px - (px - current.x) * k, y: py - (py - current.y) * k };
    });
  }, [fitScale]);
  const zoomBy = (factor, smooth = true) => zoomTo(view.scale * factor, 0, 0, smooth);

  const relative = event => {
    const box = stage.current.getBoundingClientRect();
    return [event.clientX - box.left - box.width / 2, event.clientY - box.top - box.height / 2];
  };

  // Wheel zoom towards the cursor (non-passive, so the page does not scroll).
  useEffect(() => {
    const element = stage.current;
    if (!element) return undefined;
    const onWheel = event => {
      event.preventDefault();
      const [px, py] = relative(event);
      const factor = Math.exp(-event.deltaY * (event.ctrlKey ? 0.01 : 0.0022));
      setAnimate(false);
      setView(current => {
        const scale = clamp(current.scale * factor, Math.min(MIN_ZOOM, fitScale), MAX_ZOOM);
        const k = scale / current.scale;
        return { scale, x: px - (px - current.x) * k, y: py - (py - current.y) * k };
      });
    };
    element.addEventListener('wheel', onWheel, { passive: false });
    return () => element.removeEventListener('wheel', onWheel);
  }, [fitScale]);

  // Keyboard, focus and page scroll lock.
  useEffect(() => {
    const previous = document.activeElement;
    dialog.current?.focus();
    const overflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    return () => { document.body.style.overflow = overflow; previous?.focus?.(); };
  }, []);
  const onKeyDown = event => {
    const keys = {
      Escape: onClose, '+': () => zoomBy(STEP), '=': () => zoomBy(STEP), '-': () => zoomBy(1 / STEP), _: () => zoomBy(1 / STEP),
      0: () => reset(), 1: () => zoomTo(1),
      ArrowLeft: () => images.length > 1 && onIndex((index - 1 + images.length) % images.length),
      ArrowRight: () => images.length > 1 && onIndex((index + 1) % images.length),
    };
    const action = keys[event.key];
    if (action) { event.preventDefault(); action(); }
    if (event.key === 'Tab') {
      const items = [...dialog.current.querySelectorAll('button, a[href]')];
      const first = items[0], last = items[items.length - 1];
      if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
      else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
    }
  };

  // Drag to pan, two fingers to pinch.
  const onPointerDown = event => {
    if (event.button !== 0 && event.pointerType === 'mouse') return;
    event.currentTarget.setPointerCapture(event.pointerId);
    pointers.current.set(event.pointerId, [event.clientX, event.clientY]);
    const points = [...pointers.current.values()];
    gesture.current = points.length === 2
      ? { pinch: Math.hypot(points[0][0] - points[1][0], points[0][1] - points[1][1]), scale: view.scale, x: view.x, y: view.y }
      : { start: [event.clientX, event.clientY], x: view.x, y: view.y };
    setDragging(true); setAnimate(false);
  };
  const onPointerMove = event => {
    if (!pointers.current.has(event.pointerId) || !gesture.current) return;
    pointers.current.set(event.pointerId, [event.clientX, event.clientY]);
    const points = [...pointers.current.values()], g = gesture.current;
    if (g.pinch && points.length === 2) {
      const distance = Math.hypot(points[0][0] - points[1][0], points[0][1] - points[1][1]);
      const scale = clamp(g.scale * distance / g.pinch, Math.min(MIN_ZOOM, fitScale), MAX_ZOOM);
      setView({ scale, x: g.x * scale / g.scale, y: g.y * scale / g.scale });
    } else if (g.start) {
      setView(current => ({ ...current, x: g.x + event.clientX - g.start[0], y: g.y + event.clientY - g.start[1] }));
    }
  };
  const onPointerUp = event => {
    pointers.current.delete(event.pointerId);
    if (pointers.current.size === 0) { gesture.current = null; setDragging(false); }
    else { const [[x, y]] = [...pointers.current.values()]; gesture.current = { start: [x, y], x: view.x, y: view.y }; }
  };
  const onDoubleClick = event => {
    const [px, py] = relative(event);
    if (view.scale > fitScale * 1.05) reset(); else zoomTo(Math.max(fitScale * 2.5, 1), px, py);
  };

  const percent = Math.round(view.scale * 100);
  const zoomed = view.scale > fitScale * 1.01;
  const step = delta => onIndex((index + delta + images.length) % images.length);

  return createPortal(<div className="iv-backdrop" onMouseDown={event => { if (event.target === event.currentTarget) onClose(); }}>
    <div className="iv" role="dialog" aria-modal="true" aria-label={`Figure viewer: ${image.name}`} tabIndex={-1} ref={dialog} onKeyDown={onKeyDown}>
      <header className="iv-bar">
        <div className="iv-title">
          <Icon name="camera" size={16} />
          <strong title={image.name}>{image.name}</strong>
          {images.length > 1 && <span className="iv-count">{index + 1} / {images.length}</span>}
          {natural && <span className="iv-meta">{natural.w} × {natural.h} px</span>}
        </div>
        <div className="iv-tools" role="toolbar" aria-label="Zoom">
          <button type="button" className="iv-btn" onClick={() => zoomBy(1 / STEP)} title="Zoom out (−)" aria-label="Zoom out" disabled={!loaded}><span aria-hidden="true">−</span></button>
          <button type="button" className="iv-zoom" onClick={() => zoomTo(1)} title="Actual size (1)" disabled={!loaded}>{percent}%</button>
          <button type="button" className="iv-btn" onClick={() => zoomBy(STEP)} title="Zoom in (+)" aria-label="Zoom in" disabled={!loaded}><span aria-hidden="true">+</span></button>
          <span className="iv-sep" aria-hidden="true" />
          <button type="button" className="iv-btn iv-text" onClick={() => reset()} title="Fit to window (0)" disabled={!loaded}>Fit</button>
          <button type="button" className="iv-btn iv-text" onClick={() => zoomTo(1)} title="Actual size (1)" disabled={!loaded}>1:1</button>
          <span className="iv-sep" aria-hidden="true" />
          {image.download && <a className="iv-btn" href={image.download} download={image.name} title="Download" aria-label="Download"><Icon name="download" size={16} /></a>}
          <button type="button" className="iv-btn iv-close" onClick={onClose} title="Close (Esc)" aria-label="Close"><Icon name="close" size={16} /></button>
        </div>
      </header>

      <div ref={stage} className={'iv-stage' + (zoomed ? ' is-zoomed' : '') + (dragging ? ' is-dragging' : '')}
        onPointerDown={onPointerDown} onPointerMove={onPointerMove} onPointerUp={onPointerUp} onPointerCancel={onPointerUp} onDoubleClick={onDoubleClick}>
        {!loaded && !failed && <span className="spinner spinner-lg iv-spinner" aria-label="Loading figure" />}
        {failed && <p className="iv-error">This figure could not be loaded.</p>}
        <img key={image.src} src={image.src} alt={image.name} draggable={false}
          className={'iv-img' + (loaded ? ' is-loaded' : '') + (animate ? ' is-animated' : '')}
          style={natural ? { width: natural.w, height: natural.h, transform: `translate(-50%, -50%) translate(${view.x}px, ${view.y}px) scale(${view.scale})` } : undefined}
          onLoad={event => { setNatural({ w: event.currentTarget.naturalWidth, h: event.currentTarget.naturalHeight }); setLoaded(true); }}
          onError={() => setFailed(true)} />
        {images.length > 1 && <>
          <button type="button" className="iv-nav iv-prev" onClick={() => step(-1)} aria-label="Previous figure" title="Previous (←)"><Icon name="chevron" size={20} /></button>
          <button type="button" className="iv-nav iv-next" onClick={() => step(1)} aria-label="Next figure" title="Next (→)"><Icon name="chevron" size={20} /></button>
        </>}
      </div>

      <footer className="iv-hint">Scroll or pinch to zoom · drag to move · double-click to zoom in or fit · <kbd>+</kbd> <kbd>−</kbd> <kbd>0</kbd> <kbd>1</kbd>{images.length > 1 && <> · <kbd>←</kbd> <kbd>→</kbd> switch figure</>} · <kbd>Esc</kbd> close</footer>
    </div>
  </div>, document.body);
}
