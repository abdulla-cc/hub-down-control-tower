# DHL Control Tower

React + Vite frontend for the five-screen Control Tower. It runs entirely in the browser. There is no backend endpoint, email-processing service, route planner, or approval workflow connected.

## Run

```powershell
npm.cmd install
npm.cmd run dev
```

Open `http://localhost:5173/` when Vite uses its default port. Use `npm.cmd test` for browser-state interaction checks and `npm.cmd run build` for the production bundle.

## Integration boundary

`src/services/controlTowerService.js` is the only operational data interface used by the React screens. `src/services/types.d.ts` documents the email, action, notice, shipment, plan, processing-result, and service-state shapes. The current implementation delegates to browser-only demo adapters in `src/services/`. It does not make HTTP requests. A backend adapter can replace the service methods later without presenting demo values as live responses. Service results use `ready`, `demo`, `empty`, `loading`, or `error` states; `ServiceState.jsx` renders unavailable states consistently.

`src/services/demoAdapterData.js` contains curated presentation interpretations, BA scenario examples, and stored rule summaries. The raw supplied messages remain in `src/inboxFixture.json`; the inbox uses those original message bodies. The 15 curated interpretations are labelled **Scenario assessment** in the UI. Other fixture messages and newly added emails are labelled **Unprocessed raw email**. Adding an email only stages its raw text in browser memory; it does not classify, verify, send, plan, or report it. The upload dialog shows real local file-reading loading and error states.

`src/services/demoNetworkAdapter.js` groups the supplied `src/geo/legs.csv` into actual directed lane/mode groups and contains the frontend's manually interpreted demo notice timeline. `src/geo/hubCoordinates.json` and `src/geo/asiaCountries.geojson` provide verified airport positions and an offline Natural Earth basemap; provenance and licences are in `src/geo/README.md` and `public/THIRD_PARTY_NOTICES.txt`. The notice timeline is **demo data**, not a live notice-processing result. `src/geo/keyAccounts.js` is the supplied KAC-2026 account roster, not calculated account exposure.

`src/services/demoPolicyAdapter.js` holds the BA Pack Part E policy values and fixed decision-card choices/costs. PUM-4 at hour 8 stays pending until the local demo action is accepted. This browser action does not authenticate or contact Daniel Ooi. `src/services/demoAskAdapter.js` gives a narrow set of rule answers and explicit no-result answers for missing shipment plans. `src/services/demoAdapter.js` keeps demo decisions in localStorage. No external Security report, written approval request, changed plan, or export is sent.

## Results that remain unavailable

The frontend has no verified shipment route or ETA, planner cost or shipment-risk result, key-account exposure, completed plan-update timing, live document search, or real approval state. Shipment search shows limited demo record metadata and an empty plan state. Network and Impact shows scheduled lanes and demo notice state, with an empty impact state. Ask the Tower shows stored demo rule excerpts and does not invent a route answer.

## BA decisions still needed

The completed BA Pack was supplied separately and is not committed here; the original hour-8 memo is not in this repository. Part C does not settle the medical-escalation and non-key customer-message autonomy levels. Part C currently calls Security reports and written approval requests L3 even though this frontend only records human recommendations; the BA teammate should change #3 and #7 to L1 for this demo or provide a real reporting/request mechanism. Part E cites a Part C #11 for Daniel's policy approval, but Part C currently ends at #10.

## Repository notes

The frontend `.gitignore` excludes `node_modules/` and `dist/`; the parent `.gitignore` excludes `.env`. The supplied email fixtures use `.example` domains. The application currently runs in scenario mode and has no connected backend.
