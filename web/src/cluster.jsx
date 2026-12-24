import React, { useCallback, useEffect, useRef, useState } from 'react';
import { api } from './api.js';
import { useWorkspace } from './context.js';
import { Icon, formatDate, formatDuration, useInterval } from './ui.jsx';

/** Pieces shared by the AIMD form and the job queue. */

const STATUS = {
  draft: ['Ready to submit', 'info'], submitting: ['Submitting', 'info'], submitted: ['Submitted', 'success'],
  failed: ['Not submitted', 'danger'], unknown: ['Check the cluster', 'warning'], cancelled: ['Cancelled', 'muted'],
};
const LIVE = {
  pending: ['Waiting in queue', 'warning'], running: ['Running', 'info'], analysing: ['Analysing', 'info'],
  finished: ['Finished', 'success'], failed: ['Needs attention', 'danger'], paused: ['NEB done, next stage not started', 'warning'],
};
const RUN_STATE = { pending: 'Waiting', running: 'Running', complete: 'Done', failed: 'Failed', stopped: 'Stopped', waiting: 'Not started' };

/** The Slurm state once the queue has been read, and the submission state before that. */
export function JobBadge({ job }) {
  const [label, tone] = job.status !== 'cancelled' && (job.status === 'submitted' || job.live) && LIVE[job.live?.state]
    || STATUS[job.status] || [job.status, 'muted'];
  const moving = job.status === 'submitting' || ['running', 'analysing'].includes(job.live?.state);
  return <span className={'badge badge-' + tone}>{moving && <span className="pulse-dot" aria-hidden="true" />}{label}</span>;
}

export function formatWhen(value) {
  const date = new Date(value);
  const day = offset => new Date(Date.now() + offset * 864e5).toDateString();
  const time = date.toLocaleTimeString(undefined, { timeStyle: 'short' });
  if (date.toDateString() === day(0)) return `today, ${time}`;
  if (date.toDateString() === day(1)) return `tomorrow, ${time}`;
  return date.toLocaleString(undefined, { weekday: 'short', month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' });
}

/** Live queue while connected; the last saved progress otherwise. */
export function useClusterQueue(enabled = true) {
  const { reportError } = useWorkspace();
  const [queue, setQueue] = useState(null);
  const [loading, setLoading] = useState(false);
  const pending = useRef(false);
  const refresh = useCallback(async () => {
    if (pending.current) return;
    pending.current = true; setLoading(true);
    try { setQueue(await api('/cluster/queue')); } catch (err) { reportError(err); }
    finally { pending.current = false; setLoading(false); }
  }, [reportError]);
  useEffect(() => { if (enabled) refresh(); }, [enabled, refresh]);
  useInterval(() => { if (!document.hidden) refresh(); }, enabled && queue?.connected ? 30000 : null);
  return { queue, loading, refresh };
}

/** One sentence for when the whole job should be done, and what that is based on. */
function expected(live) {
  if (live.state === 'finished') return ['Finished', ''];
  if (live.state === 'failed') return ['No completion time', live.note];
  if (live.state === 'analysing') return ['Analysis still to finish', 'The MD runs have ended. The analysis job is queued or running, and is limited to one hour once it starts.'];
  if (live.basis === 'measured') {
    return [formatWhen(live.finish), live.restarts
      ? `Based on the measured time per MD step. It needs about ${live.restarts} more ${live.restarts === 1 ? 'segment' : 'segments'} after this one; waiting in the queue between segments adds to this.`
      : 'Based on the measured time per MD step.'];
  }
  if (live.basis === 'limit') {
    return [`Time limit ends ${formatWhen(live.finish)}`,
      'This is the Slurm limit for the current segment, not an estimate. An estimate appears after the first few MD steps; unfinished runs continue in a new segment.'];
  }
  const longest = Math.max(0, ...live.runs.map(run => run.remaining_seconds || 0));
  return ['Not known yet', longest ? `Slurm has not given a start time for every run. The longest needs about ${formatDuration(longest)} once it starts.`
    : 'Slurm has not given a start time yet. An estimate appears once the job is running.'];
}

/** Stages of an NEB job, its barrier once known, and when the current Slurm job's time limit ends. */
function NebProgress({ live, cancelled }) {
  const { results = {} } = live;
  const when = cancelled ? CANCELLED : live.state === 'finished' ? ['Finished', '']
    : live.state === 'paused' || live.state === 'failed' ? ['No completion time', live.note]
    : live.finish ? [`Time limit ends ${formatWhen(live.finish)}`, `For the current stage (${live.current}). Relaxations and the NEB stop when they converge, usually well before this, so it is a limit, not an estimate.`]
    : ['Not known yet', 'Slurm has not given a start time yet.'];
  const facts = [
    ['Forward barrier', results.forward_barrier_eV, value => `${value.toFixed(3)} eV`],
    ['Reverse barrier', results.reverse_barrier_eV, value => `${value.toFixed(3)} eV`],
    ['Endpoint energy difference', results.endpoint_delta_eV, value => `${value.toFixed(3)} eV`],
    ['Attempt frequency (Vineyard)', results.vineyard_prefactor_Hz, value => `${value.toExponential(2)} Hz`],
    ['Saddle imaginary mode', results.saddle_imaginary_frequency_THz, value => `${value.toFixed(2)} THz`],
  ].filter(([, value]) => typeof value === 'number');
  return <div className="job-live">
    <div><small>{live.state === 'finished' ? 'Status' : 'Expected completion'}</small><strong>{when[0]}</strong>{when[1] && <p className="muted">{when[1]}</p>}</div>
    {facts.length > 0 && <dl className="kv">{facts.map(([label, value, format]) => <div key={label}><dt>{label}</dt><dd>{format(value)}</dd></div>)}</dl>}
    <ul className="job-runs">{live.stages.map(stage => {
      const detail = [stage.job_id && `Slurm ${stage.job_id}`, stage.note,
        stage.state === 'pending' && stage.start && `expected start: ${formatWhen(stage.start)}`,
        typeof stage.steps === 'number' && `${stage.steps} ionic steps${stage.limit_steps ? ` (stops at ${stage.limit_steps} if not converged)` : ''}`,
        stage.state === 'running' && stage.finish && `time limit ends ${formatWhen(stage.finish)}`].filter(Boolean).join(' · ');
      return <li key={stage.key} className={'stage-' + stage.state}>
        <span><strong>{stage.label}</strong> {RUN_STATE[stage.state]}</span>
        {detail && <small>{detail}</small>}
      </li>;
    })}</ul>
    <small className="muted">Checked {formatDate(live.checked)}</small>
  </div>;
}

const CANCELLED = ['Cancelled', 'Its Slurm jobs were cancelled. The states below are from the last check before that.'];

export function JobProgress({ live, cancelled }) {
  if (live.stages) return <NebProgress live={live} cancelled={cancelled} />;
  const [when, why] = cancelled ? CANCELLED : expected(live);
  return <div className="job-live">
    <div><small>Expected completion</small><strong>{when}</strong>{why && <p className="muted">{why}</p>}</div>
    <ul className="job-runs">{live.runs.map(run => {
      const percent = Math.floor(run.steps / run.target * 100);
      const detail = [run.note, run.state === 'pending' && run.start && `expected start: ${formatWhen(run.start)}`,
        run.state === 'running' && (run.seconds_per_step ? `${run.seconds_per_step} s per step` : 'Starting; no speed measured yet'),
        run.basis === 'measured' && `expected finish: ${formatWhen(run.finish)}`].filter(Boolean).join(' · ');
      return <li key={run.temperature}>
        <span><strong>{run.temperature} K</strong> {RUN_STATE[run.state]}</span>
        <progress max={run.target} value={run.steps} aria-label={`${run.temperature} K progress`} />
        <span>{run.steps.toLocaleString()} / {run.target.toLocaleString()} steps ({percent}%)</span>
        {detail && <small>{detail}</small>}
      </li>;
    })}</ul>
    <small className="muted">Checked {formatDate(live.checked)}</small>
  </div>;
}

export function Labelled({ label, hint, optional, children }) {
  return <label className="field"><span className="field-label">{label}{optional && <span className="optional">optional</span>}</span>
    {children}{hint && <small className="field-hint">{hint}</small>}</label>;
}

export function ConnectForm({ host, onConnected }) {
  const { reportError } = useWorkspace();
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [code, setCode] = useState('');
  const [prompt, setPrompt] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  async function connect(event) {
    event.preventDefault();
    setBusy(true); setError('');
    try { onConnected(await api('/cluster/connect', { username: username.trim(), password, code })); }
    catch (err) {
      if (err.status === 401) reportError(err);
      setError(err.message); setCode('');
      if (err.prompt) setPrompt(err.prompt); else setPassword('');
    } finally { setBusy(false); }
  }

  return <form className="stack" onSubmit={connect}>
    <div><h3>Connect to {host}</h3>
      <p className="muted">Use your cluster login. Your password opens this connection only and is not saved. It closes when you sign out or after 30 idle minutes.</p></div>
    <div className="form-grid">
      <Labelled label="Username"><input type="text" required autoComplete="username" spellCheck={false} value={username} onChange={event => setUsername(event.target.value)} /></Labelled>
      <Labelled label="Password"><input type="password" required autoComplete="current-password" value={password} onChange={event => setPassword(event.target.value)} /></Labelled>
      {prompt && <Labelled label="Second step" hint={prompt}><input type="text" required autoComplete="one-time-code" value={code} onChange={event => setCode(event.target.value)} /></Labelled>}
    </div>
    {error && <p className="alert alert-error" role="alert"><Icon name="alert" size={16} /> {error}</p>}
    <div><button className="btn btn-primary" disabled={busy}>{busy ? <><span className="spinner spinner-light" /> Connecting…</> : 'Connect'}</button></div>
  </form>;
}
