import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { api } from '../api.js';
import { useWorkspace } from '../context.js';
import { EmptyState, Icon, Skeleton, StatusBadge, useInterval } from '../ui.jsx';
import { CopyButton, Markdown } from '../markdown.jsx';
import { AiKeysPanel } from './apikey.jsx';

const CHAT_KEY = 'masgent-chat';
const MAX_CHARS = 8000;

const STARTERS = [
  { icon: 'cube', title: 'Build structures', prompts: [
    'Generate a 2×2×2 supercell of the fcc Al example structure.',
    'Convert the bundled Si structure from POSCAR to CIF format.',
  ] },
  { icon: 'grain', title: 'Defects & alloys', prompts: [
    'Create a single Al vacancy in a 2×2×2 fcc Al supercell.',
    'Build a special quasirandom structure for a Cu–Au alloy at 50:50 composition.',
  ] },
  { icon: 'file', title: 'VASP inputs', prompts: [
    'Prepare a complete MPRelaxSet input for fcc Al.',
    'Explain the difference between MPRelaxSet and MPStaticSet.',
  ] },
  { icon: 'bolt', title: 'ML potentials', prompts: [
    'Relax fcc Al with CHGNet and report the final energy per atom.',
    'What is an equation-of-state workflow and when should I use it?',
  ] },
];

const prettyTool = id => (id || 'tool').replace(/_/g, ' ').replace(/^\w/, c => c.toUpperCase());
const timeOf = ts => { const d = ts && new Date(ts); return d && !isNaN(d) ? d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }) : ''; };

export function Assistant() {
  const { reportError, refreshRuns, catalog } = useWorkspace();
  const [providers, setProviders] = useState(null);
  const [provider, setProvider] = useState('');
  const [chat, setChat] = useState(null);
  const [text, setText] = useState('');
  const [sending, setSending] = useState(false);
  const [error, setError] = useState('');
  const [pinned, setPinned] = useState(true);
  const [keysOpen, setKeysOpen] = useState(false);
  const [busySince, setBusySince] = useState(null);
  const [, tick] = useState(0);
  const scroller = useRef(null);
  const input = useRef(null);

  const toolTitles = useMemo(() => Object.fromEntries((catalog?.tools || []).map(tool => [tool.id, tool.title])), [catalog]);
  const titleOf = id => toolTitles[id] || prettyTool(id);

  // After a key changes, keep the chosen model if it still works; otherwise prefer a model with the user's own key.
  const loadProviders = useCallback((preferKeyed = false) => api('/assistant/providers').then(data => {
    setProviders(data);
    setProvider(current => {
      const ok = data.providers.filter(item => item.configured);
      const funded = ok.filter(item => !item.out_of_credits);
      if (preferKeyed) return (funded.find(item => item.key) || funded.find(item => item.name === current) || funded[0] || ok[0])?.name || '';
      if (ok.some(item => item.name === current)) return current;
      return (funded[0] || ok[0])?.name || '';
    });
  }).catch(reportError), [reportError]);

  useEffect(() => {
    loadProviders();
    const saved = sessionStorage.getItem(CHAT_KEY);
    if (saved) api('/assistant/sessions/' + encodeURIComponent(saved)).then(setChat).catch(() => sessionStorage.removeItem(CHAT_KEY));
  }, [reportError]);

  const poll = useCallback(() => {
    if (!chat) return;
    api('/assistant/sessions/' + encodeURIComponent(chat.id)).then(next => {
      if (chat.busy && !next.busy) { refreshRuns(); if (next.guide_mode !== chat.guide_mode) loadProviders(); }
      setChat(next);
    }).catch(err => { if (err.status === 404) { sessionStorage.removeItem(CHAT_KEY); setChat(null); } });
  }, [chat, refreshRuns, loadProviders]);
  useInterval(poll, chat?.busy ? 700 : null);
  useInterval(() => tick(n => n + 1), chat?.busy ? 1000 : null);
  useEffect(() => { setBusySince(chat?.busy ? (since => since ?? Date.now()) : null); }, [chat?.busy]);

  // Follow new output only while the reader is at the bottom; otherwise offer a jump button.
  const lastTurn = chat?.turns.at(-1);
  useEffect(() => {
    if (pinned) scroller.current?.scrollTo({ top: scroller.current.scrollHeight, behavior: 'smooth' });
  }, [chat?.turns.length, lastTurn?.text, lastTurn?.tools.length, pinned]);
  const onScroll = () => {
    const el = scroller.current;
    setPinned(el.scrollHeight - el.scrollTop - el.clientHeight < 80);
  };

  useEffect(() => {
    const onKey = event => {
      if (event.key === 'Escape' && chat?.busy) stop();
      if (event.key === '/' && document.activeElement?.tagName !== 'TEXTAREA' && document.activeElement?.tagName !== 'INPUT') {
        event.preventDefault(); input.current?.focus();
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  });

  async function send(message, approve = false) {
    const content = (message ?? text).trim();
    if (!content || sending) return;
    setSending(true); setError(''); setPinned(true);
    try {
      let session = chat;
      if (!session) {
        session = await api('/assistant/sessions', { provider });
        sessionStorage.setItem(CHAT_KEY, session.id);
      }
      const next = await api(`/assistant/sessions/${encodeURIComponent(session.id)}/messages`, { text: content, approve });
      setChat(next);
      if (message === undefined) setText('');
    } catch (err) {
      if (err.status === 401) reportError(err); else setError(err.message);
    } finally { setSending(false); }
  }

  const stop = () => chat && api(`/assistant/sessions/${encodeURIComponent(chat.id)}/cancel`, {}).catch(reportError);
  const draft = (value, select = false) => {
    setText(value);
    requestAnimationFrame(() => {
      const el = input.current;
      if (!el) return;
      el.focus();
      if (select) el.select(); else el.setSelectionRange(value.length, value.length);
    });
  };
  const newChat = () => {
    sessionStorage.removeItem(CHAT_KEY); setChat(null); setError(''); setText('');
    loadProviders(true).finally(() => input.current?.focus());
  };
  const exportChat = () => {
    const body = chat.turns.map(turn => {
      const who = turn.role === 'user' ? '**You**' : '**Masgent**';
      const tools = turn.tools.map(call => `- ${titleOf(call.tool)}: ${call.status || 'queued'}${call.run_id ? ` (run ${call.run_id})` : ''}`).join('\n');
      return [`${who} · ${timeOf(turn.ts)}`, turn.text, tools, turn.error && `> Error: ${turn.error}`].filter(Boolean).join('\n\n');
    }).join('\n\n---\n\n');
    const url = URL.createObjectURL(new Blob([`# Masgent conversation\n\n${body}\n`], { type: 'text/markdown' }));
    Object.assign(document.createElement('a'), { href: url, download: `masgent-chat-${new Date().toISOString().slice(0, 10)}.md` }).click();
    URL.revokeObjectURL(url);
  };

  if (!providers) return <div className="card"><Skeleton lines={4} /></div>;
  if (!providers.available) return <div className="card"><EmptyState icon="chat" title="Assistant unavailable">
    <p className="muted">Install <code>pydantic-ai</code> on the server to enable the AI assistant.</p></EmptyState></div>;

  const busy = Boolean(chat?.busy);
  const turns = chat?.turns || [];
  const lastUser = turns.findLastIndex(turn => turn.role === 'user');
  const lastAssistant = turns.findLastIndex(turn => turn.role !== 'user');
  const runningTool = busy && lastTurn?.tools.findLast(call => ['queued', 'running'].includes(call.status || 'queued'));
  const elapsed = busySince ? Math.max(0, Math.round((Date.now() - busySince) / 1000)) : 0;
  const providerInfo = providers.providers.find(item => item.name === provider);
  const awaitingApproval = lastTurn?.plan && !busy;
  const guideMode = Boolean(chat ? chat.guide_mode : providerInfo?.out_of_credits);
  const keyedReady = providers.providers.some(item => item.key && item.configured && !item.out_of_credits);

  return <div className="assistant">
    <header className="assistant-head">
      <div className="assistant-title">
        <span className="assistant-mark"><Icon name="sparkle" size={20} /></span>
        <div><h1>AI assistant</h1>
          <p className="muted">Describe a task in plain language. The assistant proposes a plan, and nothing that writes files runs until you approve it.</p></div>
      </div>
      <div className="assistant-controls">
        <label className={'provider-pill' + (chat ? ' locked' : '')} title={chat ? 'Start a new chat to change the model' : 'Choose the AI model'}>
          <span className={'provider-dot' + (guideMode ? ' warn' : providerInfo?.configured ? ' on' : '')} />
          <select value={provider} disabled={Boolean(chat)} onChange={event => setProvider(event.target.value)} aria-label="AI model">
            {providers.providers.map(item => <option key={item.name} value={item.name} disabled={!item.configured}>
              {item.name}{!item.configured ? " — add an API key" : item.out_of_credits ? ' — out of credits' : ''}</option>)}
          </select>
        </label>
        <button className={'btn btn-ghost btn-sm' + (keysOpen ? ' active' : '')} onClick={() => setKeysOpen(!keysOpen)} aria-expanded={keysOpen}>
          <Icon name="gauge" size={14} /> API keys</button>
        {turns.length > 0 && <button className="btn btn-ghost btn-sm" onClick={exportChat} title="Download as Markdown"><Icon name="download" size={14} /> Export</button>}
        {chat && <button className="btn btn-ghost btn-sm" onClick={newChat} disabled={busy}><Icon name="refresh" size={14} /> New chat</button>}
      </div>
    </header>

    {keysOpen && <section className="card keys-drawer">
      <div className="section-head"><h2>AI model keys</h2>
        <button type="button" className="icon-btn" onClick={() => setKeysOpen(false)} aria-label="Close API keys"><Icon name="close" size={16} /></button></div>
      <p className="muted small">Add a key to use that provider's models in the assistant. {chat ? 'New keys apply when you start a new chat.' : ''}</p>
      <AiKeysPanel onChange={() => loadProviders(true)} />
    </section>}

    {guideMode && <div className="guide-banner" role="status">
      <span className="guide-banner-icon"><Icon name="alert" size={18} /></span>
      <div><strong>{(chat?.provider || provider).split(' (')[0]} is out of credits</strong>
        <p>The assistant is in <b>guide mode</b>: it points you to the right tool and its form, but it cannot reason about your
          system or run jobs. {keyedReady ? 'A model with your own key is ready.' : 'Add an API key for any provider to get full AI answers.'}</p></div>
      <div className="guide-banner-actions">
        {keyedReady && chat ? <button className="btn btn-primary btn-sm" onClick={newChat} disabled={busy}><Icon name="refresh" size={14} /> New chat with your key</button>
          : !keysOpen && <button className="btn btn-primary btn-sm" onClick={() => setKeysOpen(true)}><Icon name="gauge" size={14} /> Add an API key</button>}
      </div>
    </div>}

    <section className="chat card">
      {providerInfo?.note && !chat && !guideMode && <p className="chat-note"><Icon name="info" size={14} /> {providerInfo.note}</p>}
      <div className="chat-scroll" ref={scroller} onScroll={onScroll} aria-live="polite">
        {!turns.length ? <div className="chat-empty">
          <div className="chat-orb"><Icon name="sparkle" size={28} /></div>
          <h2>What would you like to work on?</h2>
          <p className="muted">Pick a starting point below to edit it, or write your own request.</p>
          <div className="starter-grid">{STARTERS.map(group => <div key={group.title} className="starter">
            <h3><Icon name={group.icon} size={16} /> {group.title}</h3>
            {group.prompts.map(prompt => <button key={prompt} type="button" className="suggestion" disabled={!provider}
              onClick={() => draft(prompt)}>{prompt}<Icon name="arrowRight" size={14} /></button>)}
          </div>)}</div>
        </div> : turns.map((turn, i) => <Message key={i} turn={turn} titleOf={titleOf}
          streaming={busy && i === turns.length - 1}
          onEdit={!busy && i === lastUser ? () => draft(turn.text, true) : null}
          onRetry={!busy && i === lastAssistant && lastUser >= 0 && lastUser < i ? () => send(turns[lastUser].text) : null}>
          {awaitingApproval && i === turns.length - 1 && <div className="plan-card">
            <div className="plan-card-head"><Icon name="check" size={16} /><div>
              <strong>Plan ready for review</strong>
              <span>No files are written and no calculations start until you approve.</span></div></div>
            <div className="plan-card-actions">
              <button className="btn btn-primary btn-sm" onClick={() => send('Yes, proceed with the plan.', true)} disabled={sending}>
                <Icon name="play" size={14} /> Approve and run</button>
              <button className="btn btn-ghost btn-sm" onClick={() => draft('Please revise the plan: ')}>Request changes</button>
            </div>
          </div>}
        </Message>)}
      </div>
      {!pinned && turns.length > 0 && <button type="button" className="jump-latest" onClick={() => setPinned(true)}>
        <Icon name="arrowRight" size={14} /> Latest</button>}

      {error && <p className="alert alert-error"><Icon name="alert" size={16} /> {error}</p>}
      <form className="composer" onSubmit={event => { event.preventDefault(); send(); }}>
        {busy && <div className="composer-status">
          <span className="status-spinner" />
          <span>{runningTool ? <>Running <b>{titleOf(runningTool.tool)}</b></> : lastTurn?.text ? 'Writing a reply' : 'Thinking'}…</span>
          <span className="composer-elapsed">{elapsed}s</span>
          <button type="button" className="btn btn-ghost btn-sm" onClick={stop}><Icon name="stop" size={12} /> Stop <kbd>Esc</kbd></button>
        </div>}
        <div className={'composer-box' + (busy ? ' is-busy' : '')}>
          <textarea ref={input} rows={1} value={text} maxLength={MAX_CHARS} disabled={!provider}
            placeholder={!provider ? 'Configure an AI model on the server to start' : awaitingApproval ? 'Reply to adjust the plan, or approve it above' : 'Ask about structures, VASP inputs, workflows or ML potentials…'}
            onChange={event => setText(event.target.value)}
            onKeyDown={event => { if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) { event.preventDefault(); if (!busy) send(); } }} />
          <button className="btn btn-primary composer-send" disabled={!text.trim() || !provider || sending || busy} aria-label="Send message">
            {sending ? <span className="status-spinner light" /> : <Icon name="send" size={16} />}</button>
        </div>
        <div className="composer-foot">
          <span><kbd>Enter</kbd> to send · <kbd>Shift</kbd>+<kbd>Enter</kbd> for a new line · <kbd>/</kbd> to focus</span>
          {text.length > MAX_CHARS * 0.85 && <span className={text.length >= MAX_CHARS ? 'over' : ''}>{text.length.toLocaleString()} / {MAX_CHARS.toLocaleString()}</span>}
        </div>
      </form>
    </section>
  </div>;
}

function Message({ turn, streaming, titleOf, onEdit, onRetry, children }) {
  const user = turn.role === 'user';
  const done = turn.tools.filter(call => call.status === 'succeeded').length;
  return <article className={'message ' + (user ? 'from-user' : 'from-assistant')}>
    <span className="avatar" aria-hidden="true">{user ? 'You' : <Icon name="sparkle" size={15} />}</span>
    <div className="message-body">
      <div className="message-meta"><b>{user ? 'You' : 'Masgent'}</b>
        {turn.guide && <span className="guide-tag" title="Answered from the tool catalogue because the AI model is out of credits">Guide mode</span>}
        <time>{timeOf(turn.ts)}</time></div>
      <div className="bubble">
        {turn.text ? (user ? <div className="message-text">{turn.text}</div>
          : <div className="message-md"><Markdown text={turn.text} />{streaming && <span className="caret" />}</div>)
          : streaming && !turn.tools.length ? <span className="typing" aria-label="Assistant is thinking"><span /><span /><span /></span> : null}
        {turn.tools.length > 0 && <div className="tool-timeline">
          <div className="tool-timeline-head"><Icon name="bolt" size={13} /> Tool activity <span>{done}/{turn.tools.length} complete</span></div>
          <ol>{turn.tools.map((call, i) => {
            const status = call.status || 'queued';
            return <li key={i} className={'tool-step ' + status}>
              <span className="tool-step-dot">{status === 'succeeded' ? <Icon name="check" size={11} /> : status === 'failed' ? <Icon name="close" size={11} /> : null}</span>
              <span className="tool-step-name">{titleOf(call.tool)}<code>{call.tool}</code></span>
              <StatusBadge status={status} />
              {call.run_id && <a href={'#/results/' + encodeURIComponent(call.run_id)}>View results <Icon name="arrowRight" size={12} /></a>}
            </li>;
          })}</ol>
        </div>}
        {turn.error && <p className="alert alert-error"><Icon name="alert" size={14} /> {turn.error}</p>}
        {children}
      </div>
      {!streaming && (turn.text || onRetry) && <div className="message-actions">
        {turn.text && <CopyButton text={turn.text} label="Copy message" />}
        {onEdit && <button type="button" className="icon-btn" onClick={onEdit} aria-label="Edit and resend" title="Edit and resend"><Icon name="file" size={14} /></button>}
        {onRetry && <button type="button" className="icon-btn" onClick={onRetry} aria-label="Ask again" title="Ask again"><Icon name="refresh" size={14} /></button>}
      </div>}
    </div>
  </article>;
}
