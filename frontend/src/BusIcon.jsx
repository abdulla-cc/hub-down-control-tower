import React from 'react';

// One simple bus silhouette for the toolbar and route markers.
export default function BusIcon({ size = 16, x, y }) {
  return <svg x={x} y={y} width={size} height={size} viewBox="0 0 20 20" aria-hidden="true" focusable="false" fill="none">
    <rect x="2" y="4" width="16" height="11" rx="2" fill="currentColor" />
    <rect x="4" y="6" width="5" height="4" rx=".5" fill="var(--bus-window, white)" />
    <rect x="10" y="6" width="6" height="4" rx=".5" fill="var(--bus-window, white)" />
    <circle cx="6" cy="15" r="2" fill="currentColor" />
    <circle cx="14" cy="15" r="2" fill="currentColor" />
  </svg>;
}
