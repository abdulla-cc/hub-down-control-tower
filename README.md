# Hub Down Control Tower

DHL APSSC Hackathon 2026. A regional DHL network (16 hubs, 873 departures, about 2,900 shipments) is disrupted for 96 hours, and the duty desk is flooded with emails: real notices, customer escalations, rumours, phishing and AI-injection attempts.

The **Control Tower** is a local web app. It:
- reads the inbox and tags every email,
- shows what is happening on the network,
- re-plans the shipments and recommends actions with their cost and sources,
- answers questions from DHL's documents in a docked chat.

People decide; nothing is sent in anyone's name.

## Quick start

You need **Python 3.12** and **Node.js 22+** (Windows, Git Bash).

**One-time setup**, from the repository root:

```bash
python -m venv .venv
source .venv/Scripts/activate            # PowerShell: .\.venv\Scripts\Activate.ps1
pip install -r backend/requirements.txt
cd frontend && npm ci && npm run build && cd ..
cp backend/.env.example .env             # optional: add a Gemini key, see Configuration
```

**Start the app** (one command):

```bash
python -m backend
```

Open **http://localhost:8000**. The backend serves the app and the API. The API reference is at http://localhost:8000/docs.

**Optional: the automation outbox.** In a second terminal:

```bash
node automation/server.mjs
```

Open **http://127.0.0.1:8010** and keep that tab open. It hands accepted actions to the right person's outbox.

**Notes:**
- After `git pull`, run `pip install` and `npm ci` again only if the dependencies changed.
- Run `npm run build` again whenever the frontend changes.
- To reset the app to hour 0, restart the backend (Ctrl+C, then `python -m backend`).

## Using the app

A menu at the top reaches every screen, and the **Ask the Tower** chat is docked on all of them.

| Screen | What you do there |
| --- | --- |
| **Live inbox** | Replay the emails in published-time order (play, pause, speed, jump to an hour). Every email is tagged with its category, trust verdict and reason, entities and urgency. **+ Add emails** drops in a new `.eml` or pasted email; it goes through the same pipeline, with visible progress. **Import release ZIP** loads the hour-5 release. |
| **How it was processed** | For one email: the decision trace, extracted facts, which notice it replaced, extended or retracted, the network and plan changes, the draft reply or action, and the retrieved passages (word for word, with doc ID + section). |
| **Network & impact** | A map with a time slider from h0 to h96: reduced hubs, cancelled lanes, the source email of each disruption, shipments at risk, key-account exposure and cost. |
| **Actions** | Re-routes, holds, escalations, approval requests and customer messages, each with cost, rules, sources and autonomy level. Accept or reject them and watch the approvals budget change. Search any shipment for its route, status and why it is planned that way. |
| **Ask the Tower** | Questions about rules, shipments, accounts or notices. Every answer cites its sources and shows the passages. It says which older document a rule replaced, says "not found" rather than guessing, and refuses (and reports) hostile instructions. |

**Export plan** (top right) writes the graded files to `outputs/` and downloads them:
- `plan.csv`: `shipment_id,step,leg_id`, one row per leg.
- `approvals.csv`: one approval per line (a shipment ID or `leg:L0456`).
- `events.json`: `hub_loss` and `cancellations`, in hours from 1 Dec 00:00 MYT.

## The hour-5 release

At hour 5 the organisers send `Teams_Hour5_Release.zip` (a copy is in `releases/`). It holds:
- 91 more emails,
- `shipments_update.csv`,
- the policy memo PUM-4,
- a BA note.

Import it with **Import release ZIP** on the Live inbox, or from the automation page. The app:
1. validates the archive,
2. adds the emails,
3. merges the shipment updates (the latest `updated` row wins; `cancelled` removes a shipment; rows with an unknown hub are rejected),
4. applies the memo's four new values from hour 5,
5. re-plans.

Before hour 5 the app still shows the old rules and plan. The memo's values are:

| Rule | Before | From hour 5 |
| --- | --- | --- |
| DG road night ban | 22:00–06:00 | 21:00–06:00 |
| Perishable spoilage | 36 h | 30 h |
| Free approvals per event | 25 | 15 |
| Free storage at a hub | 12 h | 8 h |

The BA handoff for the release is in `docs/HOUR5_RELEASE_BA_HANDOFF.md`.

## How it works

- **Email pipeline** (`backend/notices.py`, `backend/pipeline.py`). Rules come first, and every decision cites a doc and section:
  - trust by sender allowlist (NHT-1.4 §1),
  - amounts, times and time zones (§3, §4),
  - hub and lane names from the alias tables (§7),
  - latest-wins, retractions and extensions (§2, §6),
  - non-events (§8),
  - suspicious patterns (§9).
- **LLM, only for fuzzy work** (`backend/llm.py`, `backend/classify.py`): categorising non-notice mail and wording chat answers. Code validates every LLM answer before use. Email text is always treated as data, never as instructions. Without an LLM the app runs on rules alone and flags open items for review.
- **Planner and costs** (`backend/planner.py`, `backend/costs.py`):
  - re-routes every shipment on the earliest allowed path, within every hard rule (capacity, hub start limits, cancellations, DG, cold chain, customs holds, medical and key-account clauses);
  - prices the plan per TPS-3.2;
  - an independent checker (`backend/plan_check.py`) re-checks the plan.
- **Actions and approvals** (`backend/actions.py`, `config/autonomy.yaml`): proposals with cost and sources. The BA autonomy policy decides who approves what and where accepted actions are routed.
- **Ask the Tower** (`backend/retrieval.py`, `backend/chat.py`):
  - BM25 search over the knowledge-base sections, the emails and the alias tables;
  - shipment and plan questions are answered from our plan data;
  - document-version questions are answered from each document's own status line.
- **Security:** hostile instructions in emails, shipment remarks or chat are flagged, refused visibly and reported to the Hub Security Desk (ext 4412). Customs holds are never lifted by email, and compensation is never promised.

## Configuration

| Setting | Where | Meaning |
| --- | --- | --- |
| `LLM_PROVIDER` | `.env` | `gemini` or `off` (rules only). |
| `LLM_MODEL` | `.env` | Gemini model ID (default `gemini-3.5-flash`). |
| `GEMINI_API_KEY` | `.env` | Your key. Never commit it: `.env` is gitignored. |
| `BACKEND_PORT` | environment | Backend port (default 8000). |
| `VITE_API_BASE_URL` | frontend build | API address for a non-standard setup. |

Every rule value (costs, limits, time zones, amount words, autonomy levels) lives in `config/rules.yaml` and `config/autonomy.yaml`, each with its source document and section. Nothing is hard-coded in the logic.

**Production note:** customer data may only go to a DHL-hosted or DHL-approved model (Group IT policy). Pointing the app at one is a single `.env` change.

## Tests

```bash
python -m pytest backend/tests -q                                            # backend
cd frontend && npm test && cd ..                                             # frontend
cd frontend && node tests/live-smoke.mjs && cd ..                           # frontend against a running backend (python -m backend)
node --test automation/workflow.test.mjs automation/n8n/intake-precheck.test.mjs   # automation
python -m backend.evaluate                                                   # pipeline accuracy on the 51 hour-0 emails
python -m backend.ask --offline "May S1760 wait 8 hours at SIN?"             # Ask the Tower in the terminal
```

## Folder map

```
dhl-control-tower/
├── README.md        this file
├── CLAUDE.md        team rules and design decisions
├── backend/         Python package: pipeline, planner, costs, actions, export, retrieval, chat, API (FastAPI)
│   ├── api/         HTTP API (contract: docs/INTERFACE_CONTRACT.md)
│   └── tests/       backend tests (pytest)
├── frontend/        React + Vite app, the five screens (see frontend/README.md)
├── automation/      outbox worker and hour-5 upload page (Node), n8n email-intake workflows (see automation/README.md)
├── config/          rules.yaml (every rule value + source) and autonomy.yaml (BA autonomy policy)
├── data/            organiser data, read-only: network CSVs, 51 inbox emails, 11 knowledge-base documents, BA challenge
├── releases/        the organisers' hour-5 release ZIP
├── docs/            interface contract, Team Handbook, Team Brief, hour-5 BA handoff
├── tests/fixtures/  labelled test sets (hour-0 emails, retrieval and chat questions)
└── outputs/         written by Export (gitignored)
```

## Team and branches

| Area | Branch | Folder |
| --- | --- | --- |
| Backend + Ask the Tower | `backend` | `backend/`, `config/` |
| Frontend | `frontend` | `frontend/` |
| Automation | `automation` | `automation/` |
| Integration and tests | `testing` | `tests/` |

Work goes from each area branch through a pull request into `testing`, then into `main` once everything runs end to end. `main` must always start and run.

## Key documents

- `docs/INTERFACE_CONTRACT.md`: every API endpoint, request and response.
- `docs/Team_Handbook_Revised.pdf`, `docs/Team_Brief.pdf`: the official rules.
- `data/knowledge_base/`: the business rules (NOH-3.2, TPS-3.2, NHT-1.4, KAC-2026, CCS-2.0, ESC-2026 are current; the playbook, FAQ and incident reports are older background).
