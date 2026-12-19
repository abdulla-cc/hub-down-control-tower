<p align="center">
  <img src="https://upload.wikimedia.org/wikipedia/commons/a/ac/DHL_Logo.svg" alt="DHL" width="260">
</p>

<h1 align="center">Hub Down: Control Tower</h1>

<p align="center">
  <b>Team "Tech larpers" · DHL APSSC Hackathon 2026 · MMU Melaka</b><br>
  A duty-desk app that turns a flood of emails into decisions, with sources.
</p>

> **Independent hackathon project.** It is not an official DHL product and is not endorsed by DHL. "DHL" and the DHL logo are trademarks of their owner. The hackathon's data, documents and emails belong to the organisers and are **not** part of this repository (see [Organiser data](#organiser-data)).

## The hackathon

The **DHL APSSC Hackathon 2026** was held on 1–2 December 2026 at **MMU Melaka**: a 24-hour build, then a demo and jury on day 2. The challenge, *Hub Down: Control Tower*:

- A regional DHL network (16 hubs, 873 air and road departures, about 2,900 shipments) is disrupted for 96 hours, from 1 December 2026 00:00 MYT.
- Hubs lose capacity, lanes are cancelled and rules change mid-event. The news reaches the duty desk as **email**: carrier notices, customer and hospital escalations, customs brokers, rumours, phishing, and messages that try to trick an AI tool.
- Customers were promised delivery within 72 hours; late deliveries are fined.

Teams had to build an app that reads the inbox, shows what is happening, recommends decisions with costs and sources, and answers questions from DHL's documents. A manager should *feel the problem* when the emails flood in, and *feel the solution* when the app makes sense of them. Teams also handed in a Business Analysis pack (value case, decision playbook, autonomy policy). AI coding tools were required; hand-written code was not allowed.

## What it does

The **Control Tower** is a local web app. It:
- reads the inbox and tags every email: category, trust verdict with a reason, entities, urgency;
- shows what is happening on the network, with a map and a 0–96 h time slider;
- re-plans the shipments and recommends actions (re-routes, holds, escalations, approval requests, customer drafts) with cost, rules and sources;
- answers questions from DHL's documents in a docked chat, "Ask the Tower", with citations;
- takes a late **policy release** (more emails, new shipments, a memo that changes four rule values) without any code change.

People decide. Nothing is sent in anyone's name, customs holds are never lifted by email, and compensation is never promised.

## Team

| Name | Role |
| --- | --- |
| **Abdelbagii** | Team lead. Automation (action routing, outbox, release upload, email-intake workflows). |
| **Abdalla** | Backend and integration: email pipeline, planner and costs, actions, export, Ask the Tower (retrieval and chat), the API. GitHub setup, pull requests and merges. |
| **Sheraz** | Business analysis (BA Pack) and the presentation slides. |
| **Hassan** | Frontend design: the five screens, the map, the chat. |

## Submission documents

- [`submission/BA_Pack.pdf`](submission/BA_Pack.pdf): the Business Analysis pack (4 pages): value case, decision playbook, autonomy policy, issues log and the hour-5 change note. By Sheraz.
- [`submission/deck.pdf`](submission/deck.pdf): the 6-slide deck used for the demo and talk.

## Screens

A menu at the top reaches every screen, and the **Ask the Tower** chat is docked on all of them.

| Screen | What you do there |
| --- | --- |
| **Live inbox** | Replay the emails in published-time order (play, pause, speed, jump to an hour), with filters. **+ Add emails** drops in a new `.eml` or pasted email through the same pipeline, with visible progress. **Import release ZIP** loads a policy release. |
| **How it was processed** | For one email: the decision trace, extracted facts, which notice it replaced, extended or retracted, the network and plan changes, the draft reply or action, and the retrieved passages (word for word, with document and section). |
| **Network & impact** | Map with a time slider: reduced hubs, cancelled lanes, the source email of each disruption, shipments at risk, key-account exposure and cost. |
| **Actions** | Proposals with cost, rules, sources and autonomy level. Accept or reject and watch the approvals budget change. Search any shipment for its route, status and why it is planned that way. |
| **Ask the Tower** | Questions about rules, shipments, accounts or notices. Every answer cites its sources, names the older document a rule replaced, says "not found" rather than guessing, and refuses and reports hostile instructions. |

**Export plan** writes `plan.csv`, `approvals.csv` and `events.json` to `outputs/`.

## How it works

- **Email pipeline (rules first).** Trust by sender allowlist, amounts, times and time zones, hub and lane names from alias tables, latest-wins, retractions and extensions, non-events, and suspicious-pattern flags. Every decision cites a document and section.
- **LLM only for fuzzy work:** categorising non-notice mail and wording chat answers. Code validates every LLM answer before use, and email text is always treated as data, never as instructions. Without an LLM the app runs on rules alone and marks open items for review.
- **Planner and costs.** Re-routes every shipment on the earliest allowed path under the hard rules (capacity, hub start limits, cancellations, dangerous goods, cold chain, customs holds, medical and key-account clauses), prices the plan, and re-checks it with an independent rule checker.
- **Actions and approvals.** Proposals with cost and sources; a BA autonomy policy (`config/autonomy.yaml`) decides who approves what and where accepted actions are routed.
- **Ask the Tower.** BM25 search over the knowledge-base sections, the emails and the name tables, plus lookups in our own plan data. Document versions come from each document's own status line.
- **Security.** Hostile instructions in emails, shipment remarks or chat are flagged, refused visibly and reported to the (fictional) Hub Security Desk.

Every rule value lives in `config/rules.yaml` with its source document and section. Nothing is hard-coded in the logic.

**Production note:** customer data may only go to a DHL-hosted or DHL-approved model (Group IT policy). Pointing the app at one is a single `.env` change.

## Organiser data

The hackathon data is **not included**. To run the app, get it from the organisers and put it here:

```
data/
├── network/           legs.csv, shipments.csv, hub_aliases.csv, lane_aliases.csv
├── inbox/             the 51 hour-0 emails (.eml)
└── knowledge_base/    the 11 documents (the Ask the Tower corpus)
releases/
└── Teams_Hour5_Release.zip      (optional: the hour-5 policy release, to import in the app)
```

Without `data/` the backend cannot start, and the backend tests need it. `data/` and `releases/` are in `.gitignore` so they are never committed.

The map uses two small organiser-derived files kept in `frontend/src/geo/` (`legs.csv`, `lane_aliases.csv`); see `frontend/src/geo/README.md`.

## Run it

You need **Python 3.12** and **Node.js 22+** (written on Windows with Git Bash).

```bash
python -m venv .venv
source .venv/Scripts/activate            # PowerShell: .\.venv\Scripts\Activate.ps1
pip install -r backend/requirements.txt
cd frontend && npm ci && npm run build && cd ..
cp backend/.env.example .env             # optional: add a Gemini key
python -m backend
```

Open **http://localhost:8000**. The backend serves the app and the API (reference at `/docs`). Restart it to reset to hour 0.

**Optional:** the automation outbox, which hands accepted actions to the right person's outbox. In a second terminal run `node automation/server.mjs`, then open **http://127.0.0.1:8010** and keep the tab open.

### Configuration

| Setting | Where | Meaning |
| --- | --- | --- |
| `LLM_PROVIDER` | `.env` | `gemini` or `off` (rules only). |
| `LLM_MODEL` | `.env` | Gemini model ID. |
| `GEMINI_API_KEY` | `.env` | Your key. `.env` is gitignored; never commit it. |
| `BACKEND_PORT` | environment | Backend port (default 8000). |

### Tests

```bash
python -m pytest backend/tests -q                                            # backend (needs data/ and releases/)
cd frontend && npm test && cd ..                                             # frontend
cd frontend && node tests/live-smoke.mjs && cd ..                            # frontend against a running backend
node --test automation/workflow.test.mjs automation/n8n/intake-precheck.test.mjs   # automation
```

## Repository layout

```
backend/      Python package: pipeline, planner, costs, actions, export, retrieval, chat, API (FastAPI) + tests
frontend/     React + Vite app, the five screens
automation/   outbox worker and release upload page (Node), n8n email-intake workflows
config/       rules.yaml (every rule value + its source) and autonomy.yaml (BA autonomy policy)
docs/         interface contract (every API endpoint) and the hour-5 BA handoff
tests/        our labelled test sets (hour-0 emails, retrieval and chat questions)
```

## Built with

Python, FastAPI, Pydantic, BM25 (`rank-bm25`), React, Vite, d3-geo, Node.js and n8n, with Google Gemini for the optional LLM steps. The code was written with AI coding tools (Claude Code), as the hackathon required; the team directed, reviewed and tested it.

Map data: Natural Earth (public domain) and OurAirports (public domain).

## Licence

[MIT](LICENSE). It covers this repository's code and documentation only, not the DHL name and logo or the organisers' data.
