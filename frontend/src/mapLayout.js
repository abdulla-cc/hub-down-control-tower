// Layout helpers for the geographic SVG. They use real projected coordinates;
// only text labels and route curves move to keep the map legible.
const shortNames = { JKT: 'Jakarta Halim', CGK: 'Jakarta CGK', SGN: 'Ho Chi Minh City' };
const preferred = { PEN: 1, KUL: 1, SIN: 0, JKT: 5, CGK: 0, SUB: 0, BKK: 1, SGN: 0, HAN: 1, DAC: 1, BOM: 1, DEL: 0, HKG: 0, TPE: 0, MNL: 0, CEB: 0 };
const candidates = [
  { dx: 18, dy: -7, anchor: 'start' }, { dx: -18, dy: -7, anchor: 'end' },
  { dx: 0, dy: -22, anchor: 'middle' }, { dx: 0, dy: 29, anchor: 'middle' },
  { dx: 18, dy: 21, anchor: 'start' }, { dx: -18, dy: 21, anchor: 'end' },
  { dx: 30, dy: -23, anchor: 'start' }, { dx: -30, dy: -23, anchor: 'end' },
  { dx: 30, dy: 32, anchor: 'start' }, { dx: -30, dy: 32, anchor: 'end' },
];

// Three crowded badges move slightly. Leader lines point back to their
// verified airport coordinates; routes continue to use the true positions.
const badgeOffsets = { JKT: [24, -17], CGK: [-24, 15], SIN: [12, 8] };
export function displayHubPoint(hub, projection) {
  const [x, y] = projection([hub.longitude, hub.latitude]);
  const [dx, dy] = badgeOffsets[hub.code] || [0, 0];
  return [x + dx, y + dy];
}

function overlap(a, b) {
  return Math.max(0, Math.min(a.right, b.right) - Math.max(a.left, b.left)) * Math.max(0, Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top));
}

export function layoutHubLabels(hubs, projection, width, height) {
  const points = Object.fromEntries(hubs.map((hub) => [hub.code, displayHubPoint(hub, projection)]));
  const dense = ['JKT', 'CGK', 'PEN', 'KUL', 'SIN'];
  const rank = (code) => dense.includes(code) ? dense.indexOf(code) : 20;
  const sorted = [...hubs].sort((a, b) => rank(a.code) - rank(b.code));
  const placed = [];
  for (const hub of sorted) {
    const [px, py] = points[hub.code];
    const label = shortNames[hub.code] || hub.location;
    const textWidth = label.length * 7.4 + 4;
    let best;
    for (const [index, candidate] of candidates.entries()) {
      const x = px + candidate.dx, y = py + candidate.dy;
      const left = x - (candidate.anchor === 'end' ? textWidth : candidate.anchor === 'middle' ? textWidth / 2 : 0);
      const box = { left, right: left + textWidth, top: y - 13, bottom: y + 4 };
      const collisions = placed.reduce((sum, item) => sum + overlap(box, item.box), 0);
      const hubOverlap = Object.entries(points).reduce((sum, [code, [hx, hy]]) => code === hub.code ? sum : sum + overlap(box, { left: hx - 16, right: hx + 16, top: hy - 16, bottom: hy + 16 }), 0);
      const outside = Math.max(0, 8 - box.left) + Math.max(0, box.right - width + 8) + Math.max(0, 8 - box.top) + Math.max(0, box.bottom - height + 8);
      const preference = ((index - (preferred[hub.code] ?? 0) + candidates.length) % candidates.length) * 0.1;
      const score = collisions * 1000 + hubOverlap * 100 + outside * 500 + preference;
      if (!best || score < best.score) best = { code: hub.code, label, x, y, anchor: candidate.anchor, box, score };
    }
    placed.push(best);
  }
  return Object.fromEntries(placed.map((item) => [item.code, item]));
}

export function placeRouteBadges(routes, projection, hubByCode, hubs, labels) {
  const placed = [];
  const hubPoints = hubs.map((hub) => displayHubPoint(hub, projection));
  for (const lane of routes) {
    const a = hubByCode[lane.origin], b = hubByCode[lane.dest];
    const [x1, y1] = projection([a.longitude, a.latitude]);
    const [x2, y2] = projection([b.longitude, b.latitude]);
    const length = Math.hypot(x2 - x1, y2 - y1) || 1;
    const bend = lane.mode === 'air' ? 23 : 11;
    const cx = (x1 + x2) / 2 - (y2 - y1) / length * bend;
    const cy = (y1 + y2) / 2 + (x2 - x1) / length * bend;
    let best = null;
    for (let step = 0; step <= 32; step += 1) {
      const t = 0.1 + step * 0.025;
      const u = 1 - t;
      const anchorX = u * u * x1 + 2 * u * t * cx + t * t * x2;
      const anchorY = u * u * y1 + 2 * u * t * cy + t * t * y2;
      const tangentX = 2 * u * (cx - x1) + 2 * t * (x2 - cx);
      const tangentY = 2 * u * (cy - y1) + 2 * t * (y2 - cy);
      const tangentLength = Math.hypot(tangentX, tangentY) || 1;
      for (const offset of [0, -8, 8, -16, 16]) {
        const x = anchorX - tangentY / tangentLength * offset;
        const y = anchorY + tangentX / tangentLength * offset;
        const hubDistance = Math.min(...hubPoints.map(([hx, hy]) => Math.hypot(x - hx, y - hy)));
        const badgeDistance = placed.length ? Math.min(...placed.map((item) => Math.hypot(x - item.x, y - item.y))) : 100;
        const labelOverlap = Object.values(labels).some(({ box }) => x >= box.left - 8 && x <= box.right + 8 && y >= box.top - 8 && y <= box.bottom + 8);
        const score = Math.min(hubDistance, badgeDistance) - (labelOverlap ? 30 : 0) - Math.abs(t - 0.5) * 2 - Math.abs(offset) * 0.5;
        if (!best || score > best.score) best = { lane, x, y, anchorX, anchorY, score };
      }
    }
    // Every visible lane needs its mode marker. Choose the least crowded
    // position, even when no position is completely clear.
    placed.push(best);
  }
  return placed;
}

export function lanePath(lane, projection, hubByCode) {
  const a = hubByCode[lane.origin], b = hubByCode[lane.dest];
  if (!a || !b) return '';
  const [x1, y1] = projection([a.longitude, a.latitude]);
  const [x2, y2] = projection([b.longitude, b.latitude]);
  const length = Math.hypot(x2 - x1, y2 - y1) || 1;
  const nx = -(y2 - y1) / length, ny = (x2 - x1) / length;
  const bend = lane.mode === 'air' ? 23 : 11;
  return `M${x1},${y1} Q${(x1 + x2) / 2 + nx * bend},${(y1 + y2) / 2 + ny * bend} ${x2},${y2}`;
}
