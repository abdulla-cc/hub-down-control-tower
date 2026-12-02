// Adapt contract v0.8 JSON to the existing five-screen presentation shapes.
const titleCase = (value = '') => value.replaceAll('_', ' ').replace(/\b\w/g, (letter) => letter.toUpperCase());
export const citationKey = (citation) => citation?.email_id || [citation?.doc_id, citation?.section].filter(Boolean).join(' ');

// Guard against displaying a version answer with an unrelated retrieved passage.
export function chatAnswerForView(question, answer) {
  const citations = answer.citations || [];
  const unsupportedVersion = /\b(outdated|superseded|version)\b/i.test(question)
    && !citations.some((citation) => /\b(outdated|superseded|replaced|version)\b/i.test(citation.passage || ''));
  return {
    text: unsupportedVersion
      ? 'The connected service did not provide a directly relevant passage for document version status. Please check the current document register.'
      : answer.answer,
    citations: unsupportedVersion ? [] : citations,
    usedVersion: answer.used_version,
    securityRecorded: answer.reported_to_security,
  };
}

export function emailForView(email) {
  const tag = email.tag || {};
  const entities = tag.entities || {};
  return {
    id: email.email_id, hour: email.published_h, time: email.published_iso?.slice(11, 16) || '',
    from: email.from_name, sender: email.from_addr, subject: email.subject, body: email.body || '',
    category: titleCase(tag.category), trust: titleCase(tag.trust), urgency: titleCase(tag.urgency),
    reason: tag.trust_reason || '',
    entities: [
      ...(entities.shipments || []), ...(entities.accounts || []), ...(entities.hubs || []),
      ...(entities.lanes || []).map((lane) => `${lane.origin} → ${lane.dest} ${lane.mode}`),
    ],
    rumour: (tag.flags || []).includes('social_media'), interpretation: 'api',
    needsReview: tag.needs_review,
  };
}

export function actionForView(action) {
  const sources = [...new Set([
    ...(action.rule_citations || []).map(citationKey), ...(action.source_email_ids || []),
  ].filter(Boolean))];
  return {
    id: action.action_id, availableAt: 0, type: titleCase(action.type),
    level: action.autonomy?.badge || action.autonomy_level, title: action.title,
    why: action.summary, owner: [action.route_to?.name, action.route_to?.role].filter(Boolean).join(' · '),
    sources, status: titleCase(action.state),
    decision: action.state === 'accepted' ? 'Accepted' : action.state === 'rejected' ? 'Rejected' : null,
    approval: action.approval?.required ? 1 : 0,
    approvalInfo: action.approval, cost: action.cost,
    raw: action,
  };
}

export function processingForView(detail) {
  if (!detail) return { state: 'loading', data: null, message: 'Loading the email and processing trace…' };
  const steps = (detail.trace?.steps || []).map((step) => [titleCase(step.name), step.result, citationKey(step.rule_ref)]);
  const actions = detail.related_actions || [];
  return { state: 'ready', data: {
    steps,
    title: actions.length ? 'Actions recorded by the backend' : 'Processing trace',
    action: actions.length ? actions.map((action) => `${action.title} (${action.state})`).join('; ') : 'No related action was recorded.',
    securityNote: null,
  } };
}

export function liveSourceMap(detail, answers = []) {
  const passages = [...(detail?.trace?.retrieved_passages || []), ...answers.flatMap((answer) => answer.citations || [])];
  return Object.fromEntries(passages.filter((item) => citationKey(item)).map((item) => [citationKey(item), {
    title: citationKey(item), status: 'Retrieved from the connected knowledge service', text: item.passage,
  }]));
}

export function createLiveNetworkProvider(snapshot, events = []) {
  const normalized = events.map((event) => {
    const history = event.history || [];
    const created = history.find((entry) => entry.change === 'created') || history[0];
    const voided = history.find((entry) => entry.change === 'retracted' || entry.change === 'replaced');
    return {
      type: event.kind === 'hub_loss' ? 'hub' : 'cancel', hub: event.hub,
      origin: event.origin, dest: event.dest, mode: event.mode, factor: event.factor,
      from: event.from_h, to: event.to_h, statedTo: event.stated_to_h ?? event.to_h, published: created?.at_h ?? 0,
      voidAt: voided?.at_h, source: event.source_email_id, history, eventId: event.event_id,
    };
  });
  const effectiveEvent = (event, hour) => {
    if (event.published > hour || (event.voidAt !== undefined && hour >= event.voidAt)) return null;
    const latest = event.history?.filter((entry) => entry.at_h <= hour && entry.change !== 'retracted' && entry.change !== 'replaced').at(-1);
    let to = event.statedTo;
    for (const entry of event.history || []) {
      if (entry.at_h > hour || entry.change !== 'extended') continue;
      const end = entry.note?.match(/->\s*h?([\d.]+)/);
      if (end) to = Number(end[1]);
    }
    return { ...event, to, source: latest?.email_id || event.source };
  };
  const activeEventsAt = (hour) => {
    // The timeline moves more often than network snapshots arrive. Event history
    // remains authoritative for map highlights between snapshot requests.
    if (!snapshot || Math.abs(snapshot.h - hour) > 0.001) {
      return normalized.map((event) => effectiveEvent(event, hour))
        .filter((event) => event && event.from <= hour && hour < event.to);
    }
    const byId = new Map(normalized.map((event) => [event.eventId, event]));
    return [
      ...(snapshot.hubs || []).filter((hub) => hub.factor < 1).map((hub) => {
        const source = byId.get(hub.event_id);
        return { ...source, type: 'hub', hub: hub.code, factor: hub.factor, from: source?.from ?? hour, to: source?.to ?? 96, source: effectiveEvent(source || {}, hour)?.source || hub.source_email_id };
      }),
      ...(snapshot.cancellations || []).map((lane) => {
        const source = byId.get(lane.event_id);
        return { ...source, type: 'cancel', origin: lane.origin, dest: lane.dest, mode: lane.mode, from: lane.from_h, to: lane.to_h, source: effectiveEvent(source || {}, hour)?.source || lane.source_email_id };
      }),
    ];
  };
  const hubEventsAt = (code, hour) => activeEventsAt(hour).filter((event) => event.type === 'hub' && event.hub === code);
  const laneEventsAt = (lane, hour) => activeEventsAt(hour).filter((event) => event.type === 'cancel' && event.origin === lane.origin && event.dest === lane.dest && event.mode === lane.mode);
  const nextRelevantEvent = (selection, hour) => normalized.map((event) => effectiveEvent(event, hour)).filter((event) => event && event.from > hour && (selection.type === 'hub' ? event.type === 'hub' && event.hub === selection.code : event.type === 'cancel' && event.origin === selection.lane.origin && event.dest === selection.lane.dest && event.mode === selection.lane.mode)).sort((a, b) => a.from - b.from)[0] || null;
  return { noticeEvents: normalized, effectiveEvent, activeEventsAt, hubEventsAt, laneEventsAt, nextRelevantEvent };
}
