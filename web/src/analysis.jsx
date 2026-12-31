import React, { useEffect, useState } from 'react';
import { EmptyState, Icon, Modal, Skeleton, StatusBadge, useInterval, useToast } from './ui.jsx';
import { ImageViewer } from './imageViewer.jsx';

const encoded = name => name.split('/').map(encodeURIComponent).join('/');

/** True when a run has DOS & band results whose graphs can be analyzed. */
export const hasGraphAnalysis = run => run.files.some(file => /(?:^|\/)band_gap\.json$/.test(file));

/** Written analysis of the DOS & band structure and transport graphs of a run. */
export function GraphAnalysis({ run, api, onError }) {
  const [analysis, setAnalysis] = useState(null);
  const [error, setError] = useState('');
  const [zoomed, setZoomed] = useState('');
  const toast = useToast();
  const base = `./api/runs/${encodeURIComponent(run.run_id)}`;

  useEffect(() => {
    let active = true;
    api(`/runs/${encodeURIComponent(run.run_id)}/analysis`).then(data => { if (active) setAnalysis(data); }).catch(err => {
      if (!active) return;
      if (err.status === 401) onError(err); else setError(err.message);
    });
    return () => { active = false; };
  }, [run.run_id]);

  if (error) return <EmptyState icon="alert" title="No analysis available"><p className="muted">{error}</p></EmptyState>;
  if (!analysis) return <Skeleton lines={6} />;

  const copy = () => navigator.clipboard?.writeText(analysis.markdown).then(() => toast('Analysis copied.', { tone: 'success' }));
  return <div className="graph-analysis">
    <div className="analysis-summary">
      <div className="analysis-summary-head">
        <h3><Icon name="sparkle" size={16} /> {analysis.formula ? `${analysis.formula}: ` : ''}{analysis.headline}</h3>
        <div className="analysis-actions">
          <button className="btn btn-ghost btn-sm" onClick={copy}><Icon name="copy" size={14} /> Copy</button>
          {analysis.report_file && <a className="btn btn-ghost btn-sm" href={`${base}/files/${encoded(analysis.report_file)}`}>
            <Icon name="download" size={14} /> Report (.md)</a>}
        </div>
      </div>
      {analysis.summary.length > 1 && <ul>{analysis.summary.slice(1).map(line => <li key={line}>{line}</li>)}</ul>}
    </div>

    {analysis.sections.map(section => <section key={section.id} className="analysis-section">
      <h4>{section.title}</h4>
      <div className={'analysis-body' + (section.figure ? ' with-figure' : '')}>
        {section.figure && <figure className="analysis-figure">
          <button type="button" className="plot-button" onClick={() => setZoomed(section.figure)} aria-label={'Enlarge ' + section.title}>
            <img src={`${base}/plot/${encoded(section.figure)}`} alt={section.title} loading="lazy" />
          </button>
          {section.figures.length > 1 && <figcaption className="analysis-thumbs">
            {section.figures.filter(file => file !== section.figure).map(file =>
              <button key={file} type="button" className="link-quiet" onClick={() => setZoomed(file)}>
                {file.split('/').pop().replace(/\.png$/i, '').replaceAll('_', ' ')}</button>)}
          </figcaption>}
        </figure>}
        <div className="analysis-text">
          {section.points.length > 0 && <ul className="analysis-points">{section.points.map(point => <li key={point}>{point}</li>)}</ul>}
          {section.facts.length > 0 && <dl className="kv analysis-facts">{section.facts.map(([key, value]) =>
            <div key={key}><dt>{key}</dt><dd>{value}</dd></div>)}</dl>}
          {section.warnings.map(warning => <div key={warning} className="alert alert-info analysis-note">
            <Icon name="info" size={16} /><span>{warning}</span></div>)}
        </div>
      </div>
    </section>)}

    {analysis.caveats.length > 0 && <section className="analysis-section">
      <h4>Limits of the model</h4>
      <ul className="analysis-points muted">{analysis.caveats.map(line => <li key={line}>{line}</li>)}</ul>
      <p className="muted small">{analysis.source}</p>
    </section>}

    {zoomed && (() => {
      // Every figure of the analysis, in section order, so the viewer can step through them.
      const figures = [...new Set(analysis.sections.flatMap(section => [section.figure, ...(section.figures || [])]).filter(Boolean))];
      if (!figures.includes(zoomed)) figures.unshift(zoomed);
      return <ImageViewer index={figures.indexOf(zoomed)} onIndex={i => setZoomed(figures[i])} onClose={() => setZoomed('')}
        images={figures.map(file => ({ src: `${base}/plot/${encoded(file)}`, name: file.split('/').pop(), download: `${base}/files/${encoded(file)}` }))} />;
    })()}
  </div>;
}

const DOS_BAND_TOOLS = ['generate_vasp_workflow_of_dos_band', 'run_vasp_workflow_of_dos_band', 'analyze_vasp_workflow_of_dos_band'];
export const isDosBandTool = id => DOS_BAND_TOOLS.includes(id);
const active = status => ['queued', 'running'].includes(status);

/** Live result of a DOS & band run on the tool page: status, the next step, and the analysis of the same run in place. */
export function DosBandRunPanel({ runId, api, catalog, onError, onRunsChanged }) {
  const [currentId, setCurrentId] = useState(runId);
  const [run, setRun] = useState(null);
  const [showAnalysis, setShowAnalysis] = useState(false);
  const [starting, setStarting] = useState(false);
  const toast = useToast();
  useEffect(() => { setCurrentId(runId); setRun(null); setShowAnalysis(false); }, [runId]);

  const load = () => api('/runs/' + encodeURIComponent(currentId)).then(setRun).catch(onError);
  useEffect(() => { load(); }, [currentId]);
  useInterval(load, !run || active(run.status) ? 2000 : null);
  const wasActive = React.useRef(false);
  useEffect(() => {
    if (!run) return;
    if (wasActive.current && !active(run.status)) onRunsChanged?.();
    wasActive.current = active(run.status);
  }, [run?.status]);

  if (!run) return <section className="card run-panel"><Skeleton lines={3} /></section>;
  const vaspTool = catalog.tools.find(item => item.id === 'run_vasp_workflow_of_dos_band');
  const generated = run.tool === 'generate_vasp_workflow_of_dos_band' && run.status === 'succeeded';
  const analyzable = run.status === 'succeeded' && hasGraphAnalysis(run);

  async function runVasp() {
    setStarting(true);
    try {
      const data = await api('/runs', { tool: vaspTool.id, label: `${run.label || run.title} · local VASP`,
        params: { dos_band_dir: { run: run.run_id }, mpi_ranks: 8 } });
      toast('VASP started on this machine. This card follows it; the analysis button appears when it finishes.', { tone: 'success' });
      onRunsChanged?.();
      setCurrentId(data.run_id);
      setRun(null);
    } catch (error) { onError(error); } finally { setStarting(false); }
  }

  const tone = run.status === 'failed' ? 'alert-error' : run.status === 'succeeded' ? 'alert-success' : 'alert-info';
  return <section className="card run-panel slide-in" aria-live="polite">
    <div className="run-panel-head">
      <div>
        <p className="eyebrow">This run</p>
        <h3>{run.label || run.title}</h3>
      </div>
      <StatusBadge status={run.status} />
    </div>
    {active(run.status) && <div className="progress-block">
      <div className="progress"><span /></div>
      <p className="muted">{run.status === 'queued' ? 'Waiting in queue…'
        : run.tool === 'run_vasp_workflow_of_dos_band' ? 'VASP is running the workflow stages; BoltzTraP2 transport can take 20–45 minutes. You can leave this page — the run continues in the Results library.'
        : 'Running…'}</p>
    </div>}
    {run.message && <div className={'alert ' + tone}><Icon name={run.status === 'failed' ? 'alert' : run.status === 'succeeded' ? 'check' : 'info'} size={16} />
      <span>{run.message}</span></div>}
    <div className="action-bar">
      {generated && vaspTool && <button className="btn btn-primary btn-sm" onClick={runVasp} disabled={starting || Boolean(vaspTool.unavailable)}
        title={vaspTool.unavailable || 'Run this workflow with VASP on this machine, then show its analysis here'}>
        {starting ? <span className="spinner spinner-light" /> : <Icon name="play" size={14} />} Run VASP &amp; show analysis</button>}
      {analyzable && <button className={'btn btn-sm ' + (showAnalysis ? 'btn-ghost' : 'btn-primary')} aria-expanded={showAnalysis}
        onClick={() => setShowAnalysis(!showAnalysis)}>
        <Icon name="sparkle" size={14} /> {showAnalysis ? 'Hide DOS & band analysis' : 'Show DOS & band analysis'}</button>}
      <a className="btn btn-ghost btn-sm" href={'#/results/' + encodeURIComponent(run.run_id)}><Icon name="folder" size={14} /> Open in Results library</a>
    </div>
    {generated && vaspTool?.unavailable && <p className="muted small">{vaspTool.unavailable}</p>}
    {showAnalysis && analyzable && <div className="run-panel-analysis"><GraphAnalysis run={run} api={api} onError={onError} /></div>}
  </section>;
}
