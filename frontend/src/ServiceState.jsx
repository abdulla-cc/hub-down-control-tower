import React from 'react';

// Shared presentation for service results that have no usable data yet.
export default function ServiceState({ result, className = 'empty-state compact' }) {
  if (!result || result.state === 'demo' || result.state === 'ready') return null;
  const fallback = result.state === 'loading' ? 'Loading…' : result.state === 'error' ? 'This result could not be loaded.' : 'No result is available.';
  return <div className={className} role={result.state === 'error' ? 'alert' : 'status'}>{result.message || fallback}</div>;
}
