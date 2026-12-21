import React, { useEffect, useState } from 'react';
import { EmptyState, Icon, Modal, Skeleton, useToast } from './ui.jsx';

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

    {zoomed && <Modal title={zoomed.split('/').pop()} onClose={() => setZoomed('')} wide>
      <img className="zoomed-plot" src={`${base}/plot/${encoded(zoomed)}`} alt={zoomed.split('/').pop()} />
    </Modal>}
  </div>;
}
