import React, { useCallback, useEffect, useRef, useState } from 'react';
import { api } from '../api.js';
import { useWorkspace } from '../context.js';
import { EmptyState, Icon, Skeleton, StatusBadge, useInterval } from '../ui.jsx';

const CHAT_KEY = 'masgent-chat';
const SUGGESTIONS = [
  'Generate a 2×2×2 supercell of the fcc Al example structure.',
  'Create a single Al vacancy in fcc Al and prepare a static INCAR.',
  'What is an equation-of-state workflow and when should I use it?',
  'Explain the difference between MPRelaxSet and MPStaticSet.',
];

export function Assistant() {
  const { reportError, refreshRuns } = useWorkspace();
  const [providers, setProviders] = useState(null);
  const [provider, setProvider] = useState('');
  const [chat, setChat] = useState(null);
  const [text, setText] = useState('');
  const [sending, setSending] = useState(false);
  const [error, setError] = useState('');
  const bottom = useRef(null);

  useEffect(() => {
    api('/assistant/providers').then(data => {
      setProviders(data);
      setProvider(data.providers.find(item => item.configured)?.name || '');
    }).catch(reportError);
    const saved = sessionStorage.getItem(CHAT_KEY);
    if (saved) api('/assistant/sessions/' + encodeURIComponent(saved)).then(setChat).catch(() => sessionStorage.removeItem(CHAT_KEY));
  }, [reportError]);

  const poll = useCallback(() => {
    if (!chat) return;
    api('/assistant/sessions/' + encodeURIComponent(chat.id)).then(next => {
      if (chat.busy && !next.busy) refreshRuns();
      setChat(next);
    }).catch(err => { if (err.status === 404) { sessionStorage.removeItem(CHAT_KEY); setChat(null); } });
  }, [chat, refreshRuns]);
  useInterval(poll, chat?.busy ? 700 : null);
  useEffect(() => { bottom.current?.scrollIntoView({ behavior: 'smooth', block: 'end' }); }, [chat?.turns.length, chat?.turns.at(-1)?.text]);

  async function send(message, approve = false) {
    const content = (message ?? text).trim();
    if (!content) return;
    setSending(true); setError('');
    try {
      let session = chat;
      if (!session) {
        session = await api('/assistant/sessions', { provider });
        sessionStorage.setItem(CHAT_KEY, session.id);
      }
      const next = await api(`/assistant/sessions/${encodeURIComponent(session.id)}/messages`, { text: content, approve });
      setChat(next);
      setText('');
    } catch (err) {
      if (err.status === 401) reportError(err); else setError(err.message);
    } finally { setSending(false); }
  }

  const newChat = () => { sessionStorage.removeItem(CHAT_KEY); setChat(null); setError(''); };
  const last = chat?.turns.at(-1);

  if (!providers) return <div className="card"><Skeleton lines={4} /></div>;
  if (!providers.available) return <div className="card"><EmptyState icon="chat" title="Assistant unavailable">
    <p className="muted">Install <code>pydantic-ai</code> on the server to enable the AI assistant.</p></EmptyState></div>;

  return <div className="assistant">
    <header className="page-head">
      <span className="page-icon"><Icon name="chat" size={22} /></span>
      <div><p className="eyebrow">Natural-language simulations</p><h1>AI assistant</h1>
        <p className="muted">Describe what you need. The assistant proposes a plan; nothing that writes files runs until you approve it.</p></div>
      <div className="assistant-controls">
        <select value={provider} disabled={Boolean(chat)} onChange={event => setProvider(event.target.value)} aria-label="AI provider">
          {providers.providers.map(item => <option key={item.name} value={item.name} disabled={!item.configured}>
            {item.name}{item.configured ? '' : ` — set ${item.key}`}</option>)}
        </select>
        {chat && <button className="btn btn-ghost btn-sm" onClick={newChat}><Icon name="refresh" size={14} /> New chat</button>}
      </div>
    </header>
    {providers.providers.find(item => item.name === provider)?.note && !chat &&
      <p className="alert alert-info"><Icon name="info" size={16} /> {providers.providers.find(item => item.name === provider).note}</p>}

    <section className="chat card">
      <div className="chat-scroll">
        {!chat?.turns.length ? <div className="chat-empty">
          <div className="chat-orb"><Icon name="sparkle" size={28} /></div>
          <h2>How can Masgent help?</h2>
          <div className="suggestions">{SUGGESTIONS.map(item => <button key={item} className="suggestion" disabled={!provider || sending}
            onClick={() => send(item)}>{item}<Icon name="arrowRight" size={14} /></button>)}</div>
        </div> : chat.turns.map((turn, i) => <Message key={i} turn={turn} streaming={chat.busy && i === chat.turns.length - 1} />)}
        <div ref={bottom} />
      </div>
      {last?.plan && !chat.busy && <div className="approve-bar">
        <Icon name="info" size={16} /><span>The assistant proposed a plan. Approve it to let tools run.</span>
        <button className="btn btn-primary btn-sm" onClick={() => send('Yes, proceed with the plan.', true)} disabled={sending}><Icon name="check" size={14} /> Approve plan</button>
      </div>}
      {error && <p className="alert alert-error"><Icon name="alert" size={16} /> {error}</p>}
      <form className="composer" onSubmit={event => { event.preventDefault(); send(); }}>
        <textarea rows={1} value={text} placeholder={provider ? 'Ask about structures, VASP inputs, workflows…' : 'Configure an AI provider to start'}
          disabled={!provider || chat?.busy} onChange={event => setText(event.target.value)} maxLength={8000}
          onKeyDown={event => { if (event.key === 'Enter' && !event.shiftKey) { event.preventDefault(); send(); } }} />
        {chat?.busy ? <button type="button" className="btn btn-danger" onClick={() => api(`/assistant/sessions/${encodeURIComponent(chat.id)}/cancel`, {}).catch(reportError)}>
          <Icon name="stop" size={16} /> Stop</button>
          : <button className="btn btn-primary" disabled={!text.trim() || !provider || sending} aria-label="Send"><Icon name="send" size={16} /></button>}
      </form>
    </section>
  </div>;
}

function Message({ turn, streaming }) {
  const user = turn.role === 'user';
  return <div className={'message ' + (user ? 'from-user' : 'from-assistant')}>
    <span className="avatar">{user ? 'You' : <Icon name="sparkle" size={15} />}</span>
    <div className="bubble">
      {turn.text ? <div className="message-text">{turn.text}{streaming && <span className="caret" />}</div>
        : streaming && !turn.tools.length ? <span className="typing"><span /><span /><span /></span> : null}
      {turn.tools.length > 0 && <ul className="tool-calls">{turn.tools.map((call, i) => <li key={i}>
        <Icon name="bolt" size={13} /><code>{call.tool}</code><StatusBadge status={call.status || 'queued'} />
        {call.run_id && <a href={'#/results/' + encodeURIComponent(call.run_id)}>Open run</a>}
      </li>)}</ul>}
      {turn.error && <p className="alert alert-error"><Icon name="alert" size={14} /> {turn.error}</p>}
    </div>
  </div>;
}
