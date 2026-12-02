import React, { useEffect, useRef, useState } from 'react';
import { controlTowerService as service } from './services/controlTowerService.js';
import NetworkMap from './NetworkMap.jsx';
import ActionsPage from './ActionsPage.jsx';
import AddEmailDialog from './AddEmailDialog.jsx';
import ServiceState from './ServiceState.jsx';
import towerIcon from './assets/control-tower.svg';

const START = service.start;

const TABS = ['Live inbox', 'How it was processed', 'Network & impact', 'Actions', 'Ask the Tower'];
const SPEEDS = [1, 5, 20, 60];
const categories = ['Network notice', 'Customer status', 'Customs request', 'Contract question', 'Phishing', 'Injection', 'Spoofed authority', 'Noise', 'Unprocessed'];
const trustOptions = ['Trusted', 'Ignored', 'Suspicious', 'Unprocessed'];
const pillClass = (value) => `pill ${String(value).toLowerCase().replace(/\s+/g, '-')}`;
const clamp = (value, min, max) => Math.min(Math.max(value, min), max);
const formatHour = (hour) => {
  const date = new Date(START + hour * 3600000);
  return new Intl.DateTimeFormat('en-GB', { timeZone: 'Asia/Kuala_Lumpur', day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit', hour12: false }).format(date) + ' MYT';
};

function SourceChip({ code, onOpen }) {
  return <button className="source-chip" onClick={() => onOpen(code)} title={`Open source ${code}`}>{code} <span aria-hidden="true">↗</span></button>;
}

function SourceModal({ source, emails, onClose }) {
  const email = emails.find((item) => item.id === source);
  const info = service.getPassage(source) || (email ? { title: `${email.id} · ${email.subject}`, status: `${email.sender} · ${formatHour(email.hour)}`, text: email.body } : { title: source, status: 'Source unavailable', text: 'No source passage is available for this scenario.' });
  return <div className="modal-backdrop" onMouseDown={onClose}>
    <section className="modal source-modal" role="dialog" aria-modal="true" aria-label="Source passage" onMouseDown={(event) => event.stopPropagation()}>
      <div className="modal-head"><div><div className="eyebrow">SCENARIO SOURCE SUMMARY</div><h2>{info.title}</h2><span className="subtle">{info.status}</span></div><button className="icon-button" onClick={onClose} aria-label="Close source">×</button></div>
      <div className="passage-box">{info.text}</div>
      <p className="subtle">Stored scenario summary. Verified document retrieval is unavailable.</p>
    </section>
  </div>;
}

function FilterDialog({ title, groups, selected, setSelected, onClose }) {
  return <div className="modal-backdrop" onMouseDown={onClose}>
    <section className="modal filter-modal" role="dialog" aria-modal="true" aria-label={title} onMouseDown={(event) => event.stopPropagation()}>
      <div className="modal-head"><div><h2>{title}</h2><span className="subtle">Choose any combination. No selection shows everything.</span></div><button className="icon-button" onClick={onClose} aria-label="Close filters">×</button></div>
      {groups.map((group) => <div className="filter-group" key={group.label}><div className="eyebrow">{group.label}</div><div className="chip-row">{group.options.map((option) => <button key={option} className={`filter-chip ${selected.includes(option) ? 'active' : ''}`} aria-pressed={selected.includes(option)} onClick={() => setSelected(selected.includes(option) ? selected.filter((item) => item !== option) : [...selected, option])}>{selected.includes(option) ? '✓ ' : ''}{option}</button>)}</div></div>)}
      <div className="modal-actions"><button className="button outline" onClick={() => setSelected([])}>Reset</button><button className="button red" onClick={onClose}>Show results</button></div>
    </section>
  </div>;
}

function Inbox({ emails, hour, setHour, playing, setPlaying, speed, setSpeed, onOpenEmail, onAdd, policy }) {
  const [filters, setFilters] = useState([]);
  const [filterOpen, setFilterOpen] = useState(false);
  const [jump, setJump] = useState('');
  const arrived = emails.filter((email) => email.hour <= hour + 0.001);
  const chosenCategories = filters.filter((filter) => categories.includes(filter));
  const chosenTrust = filters.filter((filter) => trustOptions.includes(filter));
  const shown = arrived.filter((email) => (!chosenCategories.length || chosenCategories.includes(email.category)) && (!chosenTrust.length || chosenTrust.includes(email.trust)));
  return <>
    <div className="page-heading"><div><h1>Live inbox <span className="heading-count">· {arrived.length} arrived</span></h1><p>Scenario assessments are identified. Other messages remain unprocessed.</p></div><button className="button red" onClick={onAdd}>+ Add emails</button></div>
    {policy.received && <div className="card policy-strip"><strong>PUM-4 policy update · received at hour 5</strong><span>{policy.approvalState}. {policy.active ? 'Updated scenario rules active.' : 'Previous rules remain active.'} The original hour-5 memo is not bundled.</span></div>}
    <section className="card playback"><div className="playback-top"><div className="play-controls"><button className="round-button dark" onClick={() => setPlaying(!playing)} aria-label={playing ? 'Pause replay' : 'Play replay'}>{playing ? 'Ⅱ' : '▶'}</button><strong>{playing ? 'Playing' : 'Paused'}</strong><span className="subtle">{formatHour(hour)}</span></div><div className="speed-controls"><span className="eyebrow">SPEED</span>{SPEEDS.map((value) => <button className={speed === value ? 'active' : ''} key={value} onClick={() => setSpeed(value)}>{value}×</button>)}</div></div><input className="time-range" type="range" min="0" max="96" step="0.05" value={hour} onChange={(event) => { setPlaying(false); setHour(Number(event.target.value)); }} aria-label="Replay hour" /><div className="range-labels"><span>Hour 0</span><span>24</span><span>48</span><span>72</span><span>Hour 96</span></div><div className="jump-row"><span>Jump to hour</span><input type="number" min="0" max="96" value={jump} onChange={(event) => setJump(event.target.value)} placeholder="0–96" aria-label="Jump to hour" /><button className="button dark" onClick={() => { if (jump !== '') { setPlaying(false); setHour(clamp(Number(jump), 0, 96)); } }}>Go</button><span className="subtle">Scenario messages: {emails.length} messages loaded</span></div></section>
    <div className="toolbar"><button className="button outline" onClick={() => setFilterOpen(true)}>☷ &nbsp; Filters {filters.length ? `(${filters.length})` : ''}</button><span className="subtle">Showing {shown.length} of {arrived.length} arrived emails</span>{filters.map((filter) => <button className="active-filter" key={filter} onClick={() => setFilters(filters.filter((value) => value !== filter))}>{filter} ×</button>)}{filters.length > 0 && <button className="text-button" onClick={() => setFilters([])}>Clear all</button>}</div>
    <div className="email-list">{shown.length ? [...shown].sort((a, b) => b.hour - a.hour).map((email) => <button className={`email-card ${email.trust.toLowerCase()}`} key={email.id} onClick={() => onOpenEmail(email.id)}><div className="email-meta"><span className="email-id">{email.id}</span><span>Hour {email.hour.toFixed(1)} · {email.time} MYT</span><span className="grow" /><span className={pillClass(email.urgency)}>{email.urgency}</span></div><div className="email-title"><strong>{email.subject}</strong><span className="arrow">↗</span></div><div className="email-sender">{email.from} · {email.sender}</div><p>{email.body.length > 175 ? email.body.slice(0, 175) + '…' : email.body}</p><div className="email-tags"><span className="pill demo-origin">{email.interpretation === 'demo' ? 'Scenario assessment' : 'Unprocessed raw email'}</span><span className={pillClass(email.category)}>{email.category}</span><span className={pillClass(email.trust)}>{email.trust}</span>{email.rumour && <span className="pill rumour">Rumour · Ignored for planning</span>}{email.entities.slice(0, 3).map((entity) => <span className="entity-chip" key={entity}>{entity}</span>)}</div><div className="email-reason"><strong>Why:</strong> {email.reason}</div></button>) : <div className="empty-state">No emails match the selected time and filters.</div>}</div>
    {filterOpen && <FilterDialog title="Filter the inbox" groups={[{ label: 'Category', options: categories }, { label: 'Trust verdict', options: trustOptions }]} selected={filters} setSelected={setFilters} onClose={() => setFilterOpen(false)} />}
  </>;
}

function Processing({ emails, selectedId, setSelectedId, onSource, decisions }) {
  const [menu, setMenu] = useState(false);
  const sorted = [...emails].sort((a, b) => b.hour - a.hour);
  const email = emails.find((item) => item.id === selectedId) || sorted[0];
  const currentIndex = sorted.findIndex((item) => item.id === email?.id);
  if (!email) return <div className="empty-state">Select an email from the inbox.</div>;
  const result = service.getProcessing(email, decisions);
  const steps = result.data?.steps || [];
  return <><div className="page-heading"><div><h1>How it was processed</h1><p>Inspect the original message and any available scenario assessment.</p></div><div className="processing-nav"><button className="button outline" disabled={currentIndex >= sorted.length - 1} onClick={() => setSelectedId(sorted[currentIndex + 1].id)}>← Older</button><button className="button outline" disabled={currentIndex <= 0} onClick={() => setSelectedId(sorted[currentIndex - 1].id)}>Newer →</button></div></div>
    <div className="processing-grid"><aside className="card processing-sidebar"><button className="button dark full" onClick={() => setMenu(!menu)}>Select an email ▾</button>{menu && <div className="email-picker">{sorted.map((item) => <button key={item.id} className={item.id === email.id ? 'current' : ''} onClick={() => { setSelectedId(item.id); setMenu(false); }}>{item.id} · {item.subject}</button>)}</div>}<div className="section-title">Original email</div><div className="raw-header"><strong>{email.id} · {email.subject}</strong><span>From: {email.sender}</span><span>Email date: {email.time === 'Unknown' ? 'Not provided' : formatHour(email.hour)}</span></div><div className="email-body">{email.body}</div><div className="stacked-tags"><span className="pill demo-origin">{email.interpretation === 'demo' ? 'Scenario assessment' : 'Unprocessed raw email'}</span><span className={pillClass(email.category)}>{email.category}</span><span className={pillClass(email.trust)}>{email.trust}</span>{email.rumour && <span className="pill rumour">Rumour · Ignored for planning</span>}<span className={pillClass(email.urgency)}>{email.urgency}</span></div><div className="notice"><strong>{email.interpretation === 'demo' ? 'Scenario trust reason' : 'Processing status'}</strong><br />{email.reason}</div></aside>
    <main className="processing-main"><div className="card"><div className="section-title">Decision trace - scenario assessment</div>{result.state === 'demo' ? <div className="trace-list">{steps.map(([title, body, source], index) => <div className="trace-step" key={title}><span className="trace-number">{index + 1}</span><div><strong>{title}</strong><p>{body}</p><SourceChip code={source} onOpen={onSource} /></div></div>)}</div> : <ServiceState result={result} />}</div><div className="card outcome"><div className="eyebrow">{result.state === 'demo' ? 'SCENARIO RESULT' : 'NO PROCESSING RESULT'}</div><h2>{result.data?.title || 'Awaiting backend processing'}</h2><p>{result.data?.action || 'No trust verdict, notice event, action, or plan update has been produced for this email.'}</p>{result.data?.securityNote && <p className="demo-note">{result.data.securityNote}</p>}{result.state === 'demo' && <div className="chip-row">{email.entities.map((entity) => <span className="entity-chip" key={entity}>{entity}</span>)}</div>}</div></main></div>
  </>;
}

function ChatContent({ messages, onSend, onSource, compact = false }) {
  const [draft, setDraft] = useState('');
  const suggestions = ['Why was S0202 routed this way?', 'Who can lift a customs hold?', 'May S1760 wait 8 hours at SIN?', 'Which documents are outdated?'];
  const send = (value) => { if (value.trim()) { onSend(value.trim()); setDraft(''); } };
  return <><div className="chat-messages"><div className="chat-message assistant"><span className="eyebrow">ASK THE TOWER · SCENARIO</span><p>Ask about rules, shipments, accounts, or notices. Example answers show how sources will appear.</p></div>{messages.map((message) => <div className={`chat-message ${message.role}`} key={message.id}>{message.role === 'assistant' && <span className="eyebrow">SCENARIO ANSWER</span>}<p>{message.text}</p>{message.sources?.length > 0 && <div className="chip-row">{message.sources.map((source) => <SourceChip code={source} onOpen={onSource} key={source} />)}</div>}</div>)}</div>{!compact && <div className="suggestions">{suggestions.map((suggestion) => <button key={suggestion} onClick={() => send(suggestion)}>{suggestion} ↗</button>)}</div>}<form className="chat-compose" onSubmit={(event) => { event.preventDefault(); send(draft); }}><input aria-label="Ask a question" placeholder="Ask about rules, shipments or notices" value={draft} onChange={(event) => setDraft(event.target.value)} /><button className="button red">Send</button></form></>;
}

function AskTower({ messages, onSend, onSource, policy }) {
  const sources = messages.filter((message) => message.role === 'assistant').at(-1)?.sources || [];
  return <><div className="page-heading"><div><h1 className="icon-heading"><img src={towerIcon} alt="" />Ask the Tower</h1><p>Answers use the active scenario rule and show their stored source summaries.</p></div></div><div className="ask-grid"><section className="card ask-chat"><ChatContent messages={messages} onSend={onSend} onSource={onSource} /></section><aside className="ask-side"><section className="card"><div className="section-title">Scenario source summaries · latest answer</div>{sources.length ? sources.map((source) => <div className="passage-preview" key={source}><span className="eyebrow">{source} · {'STORED SUMMARY'}</span><p>{service.getPassage(source)?.text || 'Open the source to inspect the original message or rule.'}</p><SourceChip code={source} onOpen={onSource} /></div>) : <p className="demo-note">No matching stored passage for this answer.</p>}</section><section className="card"><div className="section-title">Document versions and approval</div><div className="version-row"><span className="pill trusted">Scenario active</span><span>{policy.source}</span></div><p className="demo-note">A verified document-version index is unavailable.</p><p className="demo-note">PUM-4: {policy.approvalState}. Active free-request budget: {policy.freeRequests}. The original hour-5 memo is not bundled.</p></section></aside></div></>;
}

function FloatingChat({ messages, onSend, onSource, onFullPage }) {
  const [open, setOpen] = useState(false);
  const [position, setPosition] = useState(null);
  const drag = useRef(null);
  useEffect(() => {
    if (!open) return undefined;
    const move = (event) => { if (!drag.current) return; setPosition({ x: clamp(event.clientX - drag.current.dx, 8, Math.max(8, window.innerWidth - 408)), y: clamp(event.clientY - drag.current.dy, 8, Math.max(8, window.innerHeight - 72)) }); };
    const stop = () => { drag.current = null; };
    window.addEventListener('pointermove', move); window.addEventListener('pointerup', stop);
    return () => { window.removeEventListener('pointermove', move); window.removeEventListener('pointerup', stop); };
  }, [open]);
  if (!open) return <button className="chat-bubble" aria-label="Open Ask the Tower" title="Open Ask the Tower" onClick={() => setOpen(true)}><img src={towerIcon} alt="" /></button>;
  return <section className="floating-chat" role="dialog" aria-label="Ask the Tower" style={position ? { left: position.x, top: position.y, right: 'auto', bottom: 'auto' } : undefined}><div className="floating-head" onPointerDown={(event) => { if (event.target.closest('button')) return; const rect = event.currentTarget.parentElement.getBoundingClientRect(); drag.current = { dx: event.clientX - rect.left, dy: event.clientY - rect.top }; }}><strong className="chat-header-title"><img src={towerIcon} alt="" /> Ask the Tower</strong><span className="grow" /><button onClick={onFullPage} title="Open full page" aria-label="Open full page">↗</button><button onClick={() => setOpen(false)} title="Minimise" aria-label="Minimise">−</button></div><ChatContent messages={messages} onSend={onSend} onSource={onSource} compact /></section>;
}

export default function App() {
  const [tab, setTab] = useState(0);
  const [hour, setHour] = useState(14);
  const [playing, setPlaying] = useState(false);
  const [speed, setSpeed] = useState(5);
  const [networkHour, setNetworkHour] = useState(14);
  const [networkPlaying, setNetworkPlaying] = useState(false);
  const [emails, setEmails] = useState(() => service.loadEmails());
  const [selectedId, setSelectedId] = useState('N010');
  const [addOpen, setAddOpen] = useState(false);
  const [source, setSource] = useState(null);
  const [questions, setQuestions] = useState([]);
  const [decisions, setDecisions] = useState(() => service.readDecisions());
  const [toast, setToast] = useState('');
  const policy = service.getPolicy(hour, decisions);
  const messages = questions.flatMap((item) => [{ id: `${item.id}-user`, role: 'user', text: item.text }, { id: `${item.id}-answer`, role: 'assistant', ...item.answer }]);
  useEffect(() => { service.saveDecisions(decisions); }, [decisions]);
  useEffect(() => {
    if (!playing) return undefined;
    let previous = performance.now();
    const timer = setInterval(() => { const now = performance.now(); const elapsed = now - previous; previous = now; setHour((current) => { const next = Math.min(96, current + elapsed / 1000 * speed / 60); if (next >= 96) setPlaying(false); return next; }); }, 100);
    return () => clearInterval(timer);
  }, [playing, speed]);
  useEffect(() => {
    if (!networkPlaying) return undefined;
    let previous = performance.now();
    const timer = setInterval(() => { const now = performance.now(); const elapsed = now - previous; previous = now; setNetworkHour((current) => Math.min(96, current + elapsed / 1000)); }, 100);
    return () => clearInterval(timer);
  }, [networkPlaying]);
  useEffect(() => { if (networkHour >= 96 && networkPlaying) setNetworkPlaying(false); }, [networkHour, networkPlaying]);
  useEffect(() => { if (!toast) return undefined; const timer = setTimeout(() => setToast(''), 4500); return () => clearTimeout(timer); }, [toast]);
  const openEmail = (id) => { setSelectedId(id); setTab(1); window.scrollTo({ top: 0, behavior: 'smooth' }); };
  const sendQuestion = (question) => setQuestions((current) => [...current, { id: crypto.randomUUID(), text: question, answer: service.getAnswer(question, policy) }]);
  const processEmails = (queue) => { const next = queue.map((item, index) => service.stageRawEmail(item, emails.length + index)); setEmails((old) => [...old, ...next]); if (next.length) setHour(Math.max(hour, ...next.map((email) => email.hour))); setTab(0); setToast(`${next.length} raw ${next.length === 1 ? 'email' : 'emails'} staged locally. No classification or replanning ran.`); };
  return <div className="app"><header className="app-header"><div className="brand"><span className="brand-slash" /><strong>Control Tower</strong></div><nav aria-label="Main navigation">{TABS.map((name, index) => <button key={name} className={tab === index ? 'current' : ''} onClick={() => setTab(index)}>{name}</button>)}</nav><div className="header-hour">Hour {Math.floor(tab === 2 ? networkHour : hour)} · {formatHour(tab === 2 ? networkHour : hour)}</div><button className="button red export-button" disabled title="A validated backend plan, approvals, and events are required before export">Export plan</button></header>
    <main className="page-content">{tab === 0 && <Inbox emails={emails} hour={hour} setHour={setHour} playing={playing} setPlaying={setPlaying} speed={speed} setSpeed={setSpeed} onOpenEmail={openEmail} onAdd={() => setAddOpen(true)} policy={policy} />}{tab === 1 && <Processing emails={emails} selectedId={selectedId} setSelectedId={setSelectedId} onSource={setSource} decisions={decisions} />}{tab === 2 && <NetworkMap hour={networkHour} setHour={setNetworkHour} playing={networkPlaying} setPlaying={setNetworkPlaying} onEmail={openEmail} />}{tab === 3 && <ActionsPage onSource={setSource} hour={hour} decisions={decisions} setDecisions={setDecisions} policy={policy} />}{tab === 4 && <AskTower messages={messages} onSend={sendQuestion} onSource={setSource} policy={policy} />}</main>
    {tab !== 4 && <FloatingChat messages={messages} onSend={sendQuestion} onSource={setSource} onFullPage={() => setTab(4)} />}{addOpen && <AddEmailDialog onClose={() => setAddOpen(false)} onProcess={processEmails} />}{source && <SourceModal source={source} emails={emails} onClose={() => setSource(null)} />}{toast && <div className="toast" role="status">{toast}<button onClick={() => setToast('')} aria-label="Dismiss notification">×</button></div>}<footer className="app-footer">DHL Control Tower - Scenario mode</footer>
  </div>;
}
