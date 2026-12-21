import React, { useState } from 'react';
import { Icon } from './ui.jsx';

// A small, safe Markdown renderer for assistant replies. It builds React elements only (never raw HTML),
// covering what chat models usually emit: headings, paragraphs, lists, block quotes, fenced code,
// tables, bold, italics, inline code and http(s) links.

const INLINE = /(`[^`\n]+`)|(\*\*[^*\n]+\*\*|__[^_\n]+__)|(\*[^*\s][^*\n]*\*|_[^_\s][^_\n]*_)|(\[[^\]\n]+\]\([^)\s]+\))|(https?:\/\/[^\s<>()]+[^\s<>().,;:!?'"])/g;

function inline(text, keyBase = '') {
  const out = [];
  const pattern = new RegExp(INLINE.source, 'g'); // per call: nested calls must not share lastIndex
  let last = 0, match, n = 0;
  while ((match = pattern.exec(text))) {
    if (match.index > last) out.push(text.slice(last, match.index));
    const [token] = match, key = keyBase + ':' + n++;
    if (match[1]) out.push(<code key={key}>{token.slice(1, -1)}</code>);
    else if (match[2]) out.push(<strong key={key}>{inline(token.slice(2, -2), key)}</strong>);
    else if (match[3]) out.push(<em key={key}>{inline(token.slice(1, -1), key)}</em>);
    else if (match[4]) {
      const [, label, href] = token.match(/^\[([^\]]+)\]\(([^)]+)\)$/);
      out.push(/^(https?:|#\/)/.test(href) ? <a key={key} href={href} target={href.startsWith('#') ? undefined : '_blank'} rel="noreferrer noopener">{inline(label, key)}</a> : token);
    } else out.push(<a key={key} href={token} target="_blank" rel="noreferrer noopener">{token}</a>);
    last = match.index + token.length;
  }
  if (last < text.length) out.push(text.slice(last));
  return out;
}

export function CopyButton({ text, label = 'Copy', className = '' }) {
  const [done, setDone] = useState(false);
  return <button type="button" className={'icon-btn ' + className} aria-label={label} title={done ? 'Copied' : label}
    onClick={() => navigator.clipboard?.writeText(text).then(() => { setDone(true); setTimeout(() => setDone(false), 1400); })}>
    <Icon name={done ? 'check' : 'copy'} size={14} />{className.includes('labelled') && <span>{done ? 'Copied' : label}</span>}
  </button>;
}

function CodeBlock({ lang, code }) {
  return <div className="md-code">
    <div className="md-code-head"><span>{lang || 'text'}</span><CopyButton text={code} label="Copy" className="labelled" /></div>
    <pre><code>{code}</code></pre>
  </div>;
}

const splitRow = row => row.trim().replace(/^\||\|$/g, '').split('|').map(cell => cell.trim());

export function Markdown({ text }) {
  const lines = text.replace(/\r\n?/g, '\n').split('\n');
  const blocks = [];
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    const fence = line.match(/^\s*```\s*([\w+-]*)/);
    if (fence) {
      const body = [];
      i++;
      while (i < lines.length && !/^\s*```/.test(lines[i])) body.push(lines[i++]);
      i++;
      blocks.push(<CodeBlock key={blocks.length} lang={fence[1]} code={body.join('\n')} />);
      continue;
    }
    if (!line.trim()) { i++; continue; }
    const heading = line.match(/^(#{1,4})\s+(.*)/);
    if (heading) {
      const Tag = 'h' + Math.min(6, heading[1].length + 2);
      blocks.push(<Tag key={blocks.length}>{inline(heading[2], 'h' + i)}</Tag>);
      i++; continue;
    }
    if (/^\s*([-*_])\s*\1\s*\1[\s\1]*$/.test(line)) { blocks.push(<hr key={blocks.length} />); i++; continue; }
    if (/^\s*\|.*\|\s*$/.test(line) && /^\s*\|?[\s:-]+\|[\s|:-]*$/.test(lines[i + 1] || '')) {
      const head = splitRow(line), rows = [];
      i += 2;
      while (i < lines.length && /^\s*\|.*\|\s*$/.test(lines[i])) rows.push(splitRow(lines[i++]));
      blocks.push(<div key={blocks.length} className="md-table"><table>
        <thead><tr>{head.map((cell, c) => <th key={c}>{inline(cell, 'th' + c)}</th>)}</tr></thead>
        <tbody>{rows.map((row, r) => <tr key={r}>{row.map((cell, c) => <td key={c}>{inline(cell, `td${r}.${c}`)}</td>)}</tr>)}</tbody>
      </table></div>);
      continue;
    }
    if (/^\s*>/.test(line)) {
      const body = [];
      while (i < lines.length && /^\s*>/.test(lines[i])) body.push(lines[i++].replace(/^\s*>\s?/, ''));
      blocks.push(<blockquote key={blocks.length}><Markdown text={body.join('\n')} /></blockquote>);
      continue;
    }
    const listItem = /^(\s*)([-*+]|\d+[.)])\s+(.*)/;
    if (listItem.test(line)) {
      const ordered = /\d/.test(line.match(listItem)[2]);
      const items = [];
      while (i < lines.length && (listItem.test(lines[i]) || (/^\s{2,}\S/.test(lines[i]) && items.length))) {
        const m = lines[i].match(listItem);
        if (m) items.push(m[3]); else items[items.length - 1] += ' ' + lines[i].trim();
        i++;
      }
      const Tag = ordered ? 'ol' : 'ul';
      blocks.push(<Tag key={blocks.length}>{items.map((item, n) => <li key={n}>{inline(item, `li${i}.${n}`)}</li>)}</Tag>);
      continue;
    }
    const para = [lines[i++]]; // always consume at least one line, so unmatched markup cannot stall the loop
    while (i < lines.length && lines[i].trim() && !/^\s*(```|#{1,4}\s|>|\|)/.test(lines[i]) && !listItem.test(lines[i])) para.push(lines[i++]);
    blocks.push(<p key={blocks.length}>{para.flatMap((row, n) => n ? [<br key={'br' + n} />, ...inline(row, `p${i}.${n}`)] : inline(row, `p${i}.${n}`))}</p>);
  }
  return <div className="md">{blocks}</div>;
}
