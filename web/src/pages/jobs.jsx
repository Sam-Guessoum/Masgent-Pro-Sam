import React, { useCallback, useEffect, useState } from 'react';
import { api } from '../api.js';
import { ConnectForm, JobBadge, JobProgress, formatWhen, useClusterQueue } from '../cluster.jsx';
import { useWorkspace } from '../context.js';
import { EmptyState, Icon, Skeleton, StatusBadge, formatDate, formatDuration, navigate, runEstimate, useToast } from '../ui.jsx';
import { JobReview, canDelete, jobPath } from './clusterjob.jsx';

/** Every job in one place: cluster jobs sent from Masgent, other Slurm jobs, and runs on this server. */
export function JobsPage({ jobId }) {
  return jobId ? <JobDetail jobId={jobId} /> : <Queue />;
}

function Queue() {
  const { runs, reportError } = useWorkspace();
  const toast = useToast();
  const { queue, loading, refresh } = useClusterQueue();
  async function remove(job) {
    if (!window.confirm(`Delete “${job.name}”? It was never submitted.`)) return;
    try {
      const result = await api(jobPath(job, '/delete'), {});
      toast(result.note ? `${job.name} deleted. ${result.note}` : `${job.name} deleted.`, { tone: result.note ? 'warning' : 'success' });
      refresh();
    } catch (err) { reportError(err); }
  }
  const active = runs.filter(run => ['queued', 'running'].includes(run.status));

  return <div className="stack-lg">
    <header className="page-head">
      <span className="page-icon"><Icon name="clock" size={22} /></span>
      <div><p className="eyebrow">Workspace</p><h1>Job queue</h1>
        <p className="muted">Status and expected completion of your cluster jobs and the runs on this server.</p></div>
    </header>

    <section className="card stack">
      <div className="section-head"><h2>Cluster jobs</h2>
        {queue?.connected && <button className="btn btn-ghost btn-sm" onClick={refresh} disabled={loading}>
          {loading ? <span className="spinner" /> : <Icon name="refresh" size={14} />} Refresh</button>}</div>
      {!queue ? <Skeleton /> : <>
        {queue.error && <p className="alert alert-warning" role="alert"><Icon name="alert" size={16} /> {queue.error}</p>}
        {queue.connected ? <p className="muted">Connected to {queue.host} as {queue.username}. Updates every 30 seconds while this page is open.</p>
          : <section className="card inset stack">
            <p className="muted">{queue.items.some(job => job.live) ? 'Not connected. The progress below is from the last check.' : 'Connect to read the Slurm queue.'}</p>
            <ConnectForm host={queue.host} onConnected={refresh} /></section>}
        {queue.items.length ? <ul className="queue-list">{queue.items.map(job => <li key={job.id} className="queue-item">
          <div className="aimd-review-head"><div><h3>{job.name}</h3><span className="chip">{job.workflow === 'neb' ? 'NEB' : 'AIMD'}</span><JobBadge job={job} /></div>
            <div className="form-actions">
              {canDelete(job) && <button className="btn btn-ghost btn-sm btn-danger-text" onClick={() => remove(job)}><Icon name="trash" size={14} /> Delete</button>}
              <a className="btn btn-ghost btn-sm" href={'#/jobs/' + job.id}>Details</a></div></div>
          <small className="muted">{job.submitted ? `Submitted ${formatDate(job.submitted)}` : `Created ${formatDate(job.created)}`}
            {job.array_job_id ? ` · Slurm ${job.live?.array_job_id || job.array_job_id}` : job.slurm_ids?.length ? ` · Slurm ${job.slurm_ids.join(', ')}` : ''}{job.username ? ` · ${job.username}` : ''}</small>
          {job.live && job.status !== 'cancelled' ? (job.live.state === 'finished' ? null : <JobProgress live={job.live} />) : job.message && <p className="muted">{job.message}</p>}
        </li>)}</ul> : <EmptyState icon="send" title="No cluster jobs yet">
          <div className="form-actions"><a className="btn btn-primary btn-sm" href="#/tools/workflows/generate_vasp_workflow_of_aimd">Create an AIMD job</a>
            <a className="btn btn-ghost btn-sm" href="#/tools/workflows/generate_vasp_workflow_of_neb">Create an NEB job</a></div></EmptyState>}
      </>}
    </section>

    {queue?.connected && <section className="card stack">
      <h2>Your other Slurm jobs</h2>
      {queue.others.length ? <div className="queue-table"><table className="calculation-table">
        <thead><tr>{['Job', 'Name', 'Status', 'Partition', 'Nodes / CPUs', 'Elapsed', 'Time limit ends'].map(name => <th key={name} scope="col">{name}</th>)}</tr></thead>
        <tbody>{queue.others.map(job => <tr key={job.id + job.state}>
          <td>{job.id}{job.tasks > 1 ? ` (${job.tasks} tasks)` : ''}</td><td>{job.name}</td>
          <td>{job.state.replaceAll('_', ' ')}{job.reason && job.state === 'pending' ? `: ${job.reason}` : ''}</td><td>{job.partition}</td>
          <td>{job.nodes} / {job.cpus}</td><td>{job.state === 'pending' ? '—' : formatDuration(job.elapsed)}</td>
          <td>{job.limit_end ? formatWhen(job.limit_end) : job.state === 'pending' ? 'Start not planned yet' : 'No limit'}</td></tr>)}</tbody>
      </table></div> : <p className="muted">{queue.error ? 'Not available until the queue can be read.' : 'None in the queue.'}</p>}
    </section>}

    <section className="card stack">
      <div className="section-head"><h2>Runs on this server</h2><a href="#/results" className="link-quiet">Results library</a></div>
      {active.length ? <ul className="recent-list queue-runs">{active.map(run => <li key={run.run_id}><a href={'#/results/' + encodeURIComponent(run.run_id)}>
        <span className="recent-title">{run.label || run.tool_title}<small>{runEstimate(run, runs)}</small></span>
        <StatusBadge status={run.status} /></a></li>)}</ul> : <p className="muted">Nothing is running or queued.</p>}
    </section>
  </div>;
}

function JobDetail({ jobId }) {
  const { reportError } = useWorkspace();
  const [job, setJob] = useState(null);
  const [cluster, setCluster] = useState(null);
  const load = useCallback(() => Promise.all([api(jobPath({ id: jobId })), api('/cluster')])
    .then(([next, { defaults, workflow, ...state }]) => { setJob(next); setCluster(state); })
    .catch(err => { reportError(err); if (err.status === 404) navigate('jobs'); }), [jobId, reportError]);
  useEffect(() => { load(); }, [load]);
  return <section className="card">{job ? <JobReview job={job} setJob={setJob} cluster={cluster} setCluster={setCluster}
    onFinished={() => {}} back={() => navigate('jobs')} backLabel="Back to the job queue" /> : <Skeleton lines={5} />}</section>;
}
