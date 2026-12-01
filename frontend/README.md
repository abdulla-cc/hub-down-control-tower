# DHL Control Tower frontend

React + Vite frontend for the five Control Tower screens.

## Run

From the repository root, start the API with `python -m backend` after installing its requirements. Then run the frontend:

```powershell
cd frontend
npm.cmd install
npm.cmd run dev
```

Open `http://localhost:5173/`. The frontend connects to `http://localhost:8000/api/v1` by default. Set `VITE_API_BASE_URL` to a different API base URL when needed. If the API is unavailable, the app opens its labelled offline scenario. Add `?mode=scenario` to the URL to select that presentation mode explicitly.

`npm.cmd test` checks offline interactions, `node tests/live-smoke.mjs` checks read-only connected screens against a running local backend, and `npm.cmd run build` creates the production bundle.

## Data boundaries

`src/services/apiAdapter.js` is the sole HTTP boundary for the connected view. It follows `docs/INTERFACE_CONTRACT.md` v0.8 for email ingest and job polling, clock, network and impact, actions and approvals, shipment plans, chat, export, and the revision change feed. `src/useLiveTower.js` manages loading, updates, and connection state. `src/services/liveViewData.js` adapts API records to map and email presentation shapes. The backend owns operational decisions and results. The frontend does not calculate routes or costs.

The offline scenario remains in `src/services/controlTowerService.js` and its `demo*Adapter.js` files. Its interpreted notices, policy examples, and rule summaries are presentation data, not API results. Raw messages are in `src/inboxFixture.json`. Offline decisions are stored in browser localStorage. The offline email uploader stages messages locally and does not process them.

The map uses the supplied `src/geo/legs.csv`, verified coordinates in `src/geo/hubCoordinates.json`, and a bundled Natural Earth basemap. See `src/geo/README.md` and `public/THIRD_PARTY_NOTICES.txt` for provenance and licence information. Connected notice status comes from `/events` and `/network?h=`, and impact comes from `/impact?h=`.

## Current backend limitation

The current API health response identifies `POST /releases` as a placeholder (501). The frontend can ingest new `.eml` messages through `/emails/ingest` and poll `/jobs/{id}`, but automated hour-8 drop-in release is not available until the backend implements that endpoint. The connected app shows the server's current rules version and approval budget; it does not synthesize PUM-4 policy values.

The completed BA Pack is supplied separately. The offline scenario preserves the unresolved BA questions about medical escalation, non-key customer messaging, and the Part C/Part E policy approval reference; it does not silently change those decisions.
