import React, { useState } from 'react';
import { controlTowerService as service } from './services/controlTowerService.js';
import ServiceState from './ServiceState.jsx';

const ACTION_TYPES = ['Re-route', 'Hold', 'Escalation', 'Customer message'];
const APPROVAL_FILTERS = ['Needs approval', 'No approval needed'];

function SourceChip({ code, onOpen }) {
  return <button className="source-chip" onClick={() => onOpen(code)} title={`Open source ${code}`}>{code} <span aria-hidden="true">↗</span></button>;
}

function ActionCard({ action, onSource, onDecide, resolved = false }) {
  const outcome = action.decision === 'Accepted' && action.id === 'PUM4' ? 'Accepted — scenario approval recorded' : action.decision === 'Accepted' && action.approval ? 'Accepted — approval request pending' : action.decision || action.status;
  return <article className={`action-card ${resolved ? 'resolved-card' : ''}`}>
    <div className="chip-row"><span className="pill dark">{action.type}</span><span className={`pill ${action.decision === 'Rejected' ? 'rejected' : action.decision === 'Accepted' ? 'accepted' : action.status.toLowerCase().replaceAll(' ', '-')}`}>{outcome}</span><span className="subtle">{action.level}</span><span className="subtle">{action.owner}</span></div>
    <h2>{action.title}</h2><p>{action.why}</p>
    <div className="action-bottom"><div><span className="eyebrow">COST</span><strong className="awaiting-cost">Awaiting planner</strong></div><div><span className="eyebrow">APPROVAL REQUESTS - SCENARIO</span><strong>{action.id === 'PUM4' ? 'Daniel policy approval' : action.approval ? `${action.approval} needed` : 'None'}</strong></div><div className="chip-row grow">{action.sources.map((source) => <SourceChip code={source} onOpen={onSource} key={source} />)}</div>{!resolved && !action.disabled && <div className="action-buttons"><button className="button outline" onClick={() => onDecide(action.id, 'Rejected')}>Reject</button><button className="button red" onClick={() => onDecide(action.id, 'Accepted')}>Accept</button></div>}</div>
    {action.disabled && <div className="approval-pending-note">No planner result or publish action is available.</div>}
    {resolved && action.decision === 'Accepted' && action.approval > 0 && <div className="approval-pending-note">No approval was requested or granted. This local decision awaits an approval workflow.</div>}
    {resolved && action.id === 'PUM4' && action.decision === 'Accepted' && <div className="approval-pending-note">Scenario policy values changed locally. Daniel Ooi has not been contacted or authenticated.</div>}
    {resolved && action.id === 'SEC_E03' && action.decision === 'Accepted' && <div className="approval-pending-note">Recommendation accepted locally. No report was sent to the Hub Security Desk.</div>}
  </article>;
}

function ActionFilters({ selected, onChange, onClose }) {
  const toggle = (item) => onChange(selected.includes(item) ? selected.filter((value) => value !== item) : [...selected, item]);
  return <div className="modal-backdrop" onMouseDown={onClose}><section className="modal filter-modal" role="dialog" aria-modal="true" aria-label="Filter the actions" onMouseDown={(event) => event.stopPropagation()}><div className="modal-head"><div><h2>Filter the actions</h2><span className="subtle">Filters apply to pending actions. Resolved actions stay visible below.</span></div><button className="icon-button" onClick={onClose} aria-label="Close filters">×</button></div><div className="filter-group"><div className="eyebrow">TYPE OF ACTION</div><div className="chip-row">{ACTION_TYPES.map((item) => <button className={`filter-chip ${selected.includes(item) ? 'active' : ''}`} aria-pressed={selected.includes(item)} key={item} onClick={() => toggle(item)}>{selected.includes(item) ? '✓ ' : ''}{item}</button>)}</div></div><div className="filter-group"><div className="eyebrow">APPROVAL</div><div className="chip-row">{APPROVAL_FILTERS.map((item) => <button className={`filter-chip ${selected.includes(item) ? 'active' : ''}`} aria-pressed={selected.includes(item)} key={item} onClick={() => toggle(item)}>{selected.includes(item) ? '✓ ' : ''}{item}</button>)}</div></div><div className="modal-actions"><button className="button outline" onClick={() => onChange([])}>Reset filters</button><button className="button red" onClick={onClose}>Show actions</button></div></section></div>;
}

function Confirmation({ decision, action, onCancel, onConfirm }) {
  return <div className="modal-backdrop" onMouseDown={onCancel}><section className="modal decision-modal" role="alertdialog" aria-modal="true" aria-labelledby="decision-title" onMouseDown={(event) => event.stopPropagation()}><div className="modal-head"><div><div className="eyebrow">CONFIRM SCENARIO DECISION</div><h2 id="decision-title">{decision === 'Accepted' ? 'Are you sure you want to accept this action?' : 'Are you sure you want to reject this action?'}</h2></div><button className="icon-button" onClick={onCancel} aria-label="Close confirmation">×</button></div><p className="subtle">{action.title}</p>{action.id === 'PUM4' && decision === 'Accepted' && <div className="notice">Confirm records a scenario approval decision and activates the PUM-4 values locally. It does not authenticate or contact Daniel.</div>}{decision === 'Accepted' && action.approval > 0 && <div className="notice">This action needs a written approval. Confirming marks an approval request as pending locally; it does not contact or approve anyone.</div>}<div className="modal-actions"><button className="button outline" onClick={onCancel}>Cancel</button><button className="button red" onClick={onConfirm}>Confirm</button></div></section></div>;
}

export default function ActionsPage({ onSource, hour, decisions, setDecisions, policy }) {
  const [decision, setDecision] = useState(null);
  const [filters, setFilters] = useState([]);
  const [filterOpen, setFilterOpen] = useState(false);
  const [query, setQuery] = useState('S0202');
  const [searched, setSearched] = useState('S0202');

  const actions = service.getActions(hour, decisions);
  const pending = actions.filter((action) => !action.decision);
  const resolved = actions.filter((action) => action.decision);
  const selectedTypes = filters.filter((item) => ACTION_TYPES.includes(item));
  const selectedApproval = filters.filter((item) => APPROVAL_FILTERS.includes(item));
  const shown = pending.filter((action) => (!selectedTypes.length || selectedTypes.includes(action.type)) && (!selectedApproval.length || selectedApproval.includes(action.approval ? 'Needs approval' : 'No approval needed')));
  const pendingRequests = resolved.filter((action) => action.decision === 'Accepted' && action.id !== 'PUM4').reduce((sum, action) => sum + action.approval, 0);
  const shipmentResult = service.getShipment(searched);
  const shipment = shipmentResult.data;
  const planResult = service.getShipmentPlan(searched);
  const actionToConfirm = decision && actions.find((action) => action.id === decision.id);

  const confirm = () => {
    if (!decision) return;
    setDecisions((current) => ({ ...current, [decision.id]: decision.kind }));
    setDecision(null);
  };
  const reset = () => {
    setDecisions({});
    setDecision(null);
    setFilters([]);
  };

  return <>
    <div className="page-heading"><div><h1>Actions</h1><p>Scenario recommendations. Decisions are stored locally; no route change, Security report, or approval request is sent.</p></div><button className="button outline" onClick={reset}>Reset scenario</button></div>
    <div className="card policy-strip"><strong>PUM-4 · {policy.approvalState}</strong><span>Active scenario rules: DG road ban {policy.dgRoadBanStarts}:00–06:00 MYT · perishables {policy.perishableSpoilsAfterHours}h · {policy.freeRequests} free approval requests · storage {policy.freeStorageHours}h free. Excess requests {policy.excessRequestCost} CU; missing requests {policy.missingApprovalCost} CU.</span>{(policy.active ? ['PUM-4'] : ['NOH-3.2 §8', 'TPS-3.2 §8']).map((code) => <SourceChip code={code} onOpen={onSource} key={code} />)}</div>
    <section className="card ba-scenarios" aria-label="BA decision card scenarios"><div className="section-title">BA decision cards · scenario examples</div><p>Choices and costs below are from the BA Pack’s fixed examples. No shipment plan has been calculated.</p><div className="ba-scenario-grid">{service.getScenarioRulings(policy).map((item) => <article key={item.id}><span className="eyebrow">CARD {item.id}</span><strong>{item.title}</strong><b>{item.choice}</b><span>{item.cost} · BA scenario cost</span><small>{item.explanation}</small><SourceChip code={item.source} onOpen={onSource} /></article>)}</div></section>
    <div className="actions-grid"><main><div className="toolbar"><button className="button outline" onClick={() => setFilterOpen(true)}>☷ &nbsp; Filters {filters.length ? `(${filters.length})` : ''}</button><span className="subtle">Showing {shown.length} of {pending.length} pending actions</span>{filters.map((filter) => <button className="active-filter" key={filter} onClick={() => setFilters(filters.filter((item) => item !== filter))}>{filter} ×</button>)}</div>
      <div className="action-list">{shown.length ? shown.map((action) => <ActionCard key={action.id} action={action} onSource={onSource} onDecide={(id, kind) => setDecision({ id, kind })} />) : <div className="empty-state">No pending actions match these filters.</div>}</div>
      <section className="resolved-section" aria-label="Resolved actions"><div className="resolved-heading"><h2>Resolved actions</h2><span>{resolved.length}</span></div>{resolved.length ? <div className="action-list">{resolved.map((action) => <ActionCard key={action.id} action={action} onSource={onSource} resolved />)}</div> : <div className="empty-state compact">Accepted and rejected actions will appear here.</div>}</section>
    <section className="card blocked-actions"><div className="section-title">Never · prohibited actions</div><p>Changing a customs hold without Priya Nair, the customs liaison, is prohibited. Promising a customer a compensation amount is prohibited. These are not approvable actions.</p><div className="chip-row"><SourceChip code="NOH-3.2 §6" onOpen={onSource} /><SourceChip code="CCS-2.0 §3" onOpen={onSource} /></div></section></main><aside className="action-side"><section className="card side-card"><div className="side-title">Approval requests - scenario</div><div className="side-body"><div className="approval-number"><strong>{pendingRequests}</strong><span>approval {pendingRequests === 1 ? 'request' : 'requests'} pending</span></div><div className="progress-track"><div style={{ width: `${Math.min(pendingRequests / policy.freeRequests * 100, 100)}%` }} /></div><p>{policy.freeRequests} free requests per event under the currently active scenario policy. This counter reflects accepted actions that need approval, including after refresh.</p><p className="demo-note">No written approval has been requested or granted. Aisha Rahman is the future approver.</p></div></section><section className="card side-card"><div className="side-title">Shipment search · scenario records</div><div className="side-body"><form className="search-row" onSubmit={(event) => { event.preventDefault(); setSearched(query.trim().toUpperCase()); }}><input aria-label="Shipment ID" value={query} onChange={(event) => setQuery(event.target.value)} placeholder="S0202" /><button className="button yellow">Search</button></form>{shipment ? <><div className="shipment-title"><strong>{shipment.id}</strong><span className="pill">Scenario record</span></div><p className="subtle">{shipment.weight} - {shipment.account}</p><ServiceState result={planResult} /><div className="chip-row">{shipment.sources.map((source) => <SourceChip code={source} onOpen={onSource} key={source} />)}</div></> : <ServiceState result={shipmentResult} />}</div></section></aside></div>
    {filterOpen && <ActionFilters selected={filters} onChange={setFilters} onClose={() => setFilterOpen(false)} />}
    {actionToConfirm && <Confirmation decision={decision.kind} action={actionToConfirm} onCancel={() => setDecision(null)} onConfirm={confirm} />}
  </>;
}
