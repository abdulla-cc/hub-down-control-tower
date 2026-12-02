import React, { useEffect, useRef, useState } from 'react';

export default function AddEmailDialog({ onClose, onProcess, live = false }) {
  const [tab, setTab] = useState('upload');
  const [queue, setQueue] = useState([]);
  const [form, setForm] = useState({ from: '', subject: '', date: '', body: '' });
  useEffect(() => { const onKey = (event) => { if (event.key === 'Escape') onClose(); }; window.addEventListener('keydown', onKey); return () => window.removeEventListener('keydown', onKey); }, [onClose]);
  const [readState, setReadState] = useState('idle');
  const [error, setError] = useState('');
  const [processing, setProcessing] = useState(false);
  const fileInput = useRef(null);

  const addFiles = async (files) => {
    const chosen = [...files].filter((file) => file.name.toLowerCase().endsWith('.eml'));
    if (!chosen.length) { setError('Choose one or more .eml files.'); setReadState('error'); return; }
    setReadState('loading'); setError('');
    try {
      const next = await Promise.all(chosen.map(async (file) => ({ id: crypto.randomUUID(), file: file.name, raw: await file.text() })));
      setQueue((old) => [...old, ...next]);
      setReadState('idle');
    } catch {
      setError('A file could not be read. Try adding it again.');
      setReadState('error');
    }
  };
  const addPasted = () => {
    if (!form.from.trim() || !form.subject.trim() || !form.body.trim()) return;
    const raw = `From: ${form.from}\n${form.date ? `Date: ${form.date}\n` : ''}Subject: ${form.subject}\n\n${form.body}`;
    setQueue((old) => [...old, { id: crypto.randomUUID(), file: `Pasted: ${form.subject}`, raw }]);
    setForm({ from: '', subject: '', date: '', body: '' });
  };

  return <div className="modal-backdrop" onMouseDown={onClose}>
    <section className="modal add-modal" role="dialog" aria-modal="true" aria-label="Add emails" onMouseDown={(event) => event.stopPropagation()}>
      <div className="modal-head"><div><div className="eyebrow">{live ? 'EMAIL INGEST' : 'LOCAL MESSAGE STAGING'}</div><h2>Add emails to the inbox</h2><span className="subtle">{live ? 'Messages are sent to the connected processing service. Wait for the job to complete.' : 'Raw messages are staged in this browser. They are not verified, classified, or sent to a planner.'}</span></div><button className="icon-button" onClick={onClose} aria-label="Close">×</button></div>
      <div className="segmented"><button className={tab === 'upload' ? 'selected' : ''} onClick={() => setTab('upload')}>Upload .eml files</button><button className={tab === 'paste' ? 'selected' : ''} onClick={() => setTab('paste')}>Paste an email</button></div>
      {tab === 'upload' ? <div className="drop-zone" onDragOver={(event) => event.preventDefault()} onDrop={(event) => { event.preventDefault(); addFiles(event.dataTransfer.files); }}><span className="drop-icon">⇧</span><strong>Drop one or more .eml files here</strong><span className="subtle">You can also choose multiple files at once.</span><button className="button dark" onClick={() => fileInput.current?.click()}>Choose files</button><input ref={fileInput} type="file" accept=".eml,message/rfc822" multiple hidden onChange={(event) => addFiles(event.target.files)} /></div> : <div className="paste-form"><div className="field-row"><label>From<input value={form.from} onChange={(event) => setForm({ ...form, from: event.target.value })} placeholder="sender@example.com" /></label><label>Subject<input value={form.subject} onChange={(event) => setForm({ ...form, subject: event.target.value })} placeholder="Network notice" /></label></div><label>Date header<input value={form.date} onChange={(event) => setForm({ ...form, date: event.target.value })} placeholder="Tue, 01 Dec 2026 15:00:00 +0800" /></label><label>Body<textarea rows="4" value={form.body} onChange={(event) => setForm({ ...form, body: event.target.value })} placeholder="Paste the email text here" /></label><button className="button outline" disabled={!form.from.trim() || !form.subject.trim() || !form.body.trim()} onClick={addPasted}>+ Add to the list</button></div>}
      {readState === 'loading' && <p className="notice" role="status">Reading selected files locally…</p>}
      {(readState === 'error' || error) && <p className="notice" role="alert">{error}</p>}
      <div className="queue"><div className="section-title">{queue.length} {queue.length === 1 ? 'email' : 'emails'} {live ? 'ready to process' : 'ready to stage'}</div>{queue.length ? queue.map((item, index) => <div className="queue-row" key={item.id}><span className="queue-number">{index + 1}</span><span className="grow"><strong>{item.file}</strong><small>{item.raw.match(/^From:\s*(.*)$/im)?.[1] || 'Unknown sender'}</small></span><button className="icon-button" onClick={() => setQueue(queue.filter((entry) => entry.id !== item.id))} aria-label={`Remove ${item.file}`}>×</button></div>) : <p className="subtle">No emails selected yet.</p>}</div>
      <div className="modal-actions"><button className="button outline" onClick={onClose}>Cancel</button><button className="button red" disabled={!queue.length || readState === 'loading' || processing} onClick={async () => { setProcessing(true); setError(''); try { await onProcess(queue); onClose(); } catch (reason) { setError(reason.message); } finally { setProcessing(false); } }}>{processing ? 'Processing...' : live ? 'Process emails' : 'Add to inbox'}</button></div>
    </section>
  </div>;
}
