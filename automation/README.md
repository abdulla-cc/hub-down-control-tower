# Control Tower automation

From the repository root, use Node.js 22+ to start the local outbox and Hour 8 upload page:

```sh
node automation/server.mjs --demo
```

Open **http://127.0.0.1:8010**. In demo mode, the outbox contains a sample approval request for Aisha Rahman. Choose a ZIP file to see simulated upload progress and a result. Try the same ZIP a second time to see the duplicate message. Reloading resets the browser-only demo. It checks the ZIP signature and simulates processing. It does not extract files or apply policies.

## Live backend

Start Abdalla's API at `http://127.0.0.1:8000/api/v1` and run:

```sh
node automation/server.mjs
```

Open the same address. The frontend can link to this view. Keep the page open during the demo. The worker checks the queue every two seconds while the page is open. Use Ctrl+C to stop the server.

- **Outbox (question 5).** Read accepted items from `GET /routing/queue?state=pending`. Use the supplied recipient, draft and citations. Acknowledge each item with `POST /routing/{id}/ack`, then display the backend's `handed_over` records by recipient. This records delivery of a draft for review. Human approval and sending are separate. Temporary acknowledgement failures leave an item eligible for retry. The backend owns persistence.
- **Hour 8 ZIP (question 8).** Select the organiser's ZIP. The app posts it as multipart field `file` to `/releases` and tracks the job with `GET /jobs/{id}` every 500 ms. The real backend performs ingestion, rule updates and planning. A temporary polling failure retries the same job. In live mode refreshing the same browser tab resumes tracking its current job.

## Tests

```sh
node --test automation/workflow.test.mjs
```

For the first joint test, accept an action in the real frontend, then open this page. Find the draft under its intended recipient and confirm that a refresh shows it once. At Hour 8 upload the official ZIP and compare the completed job's counts and changed rules with the organiser's release.

[Backend interface contract, sections 5, 8 and 12](https://github.com/abdulla-cc/Tower_hub/blob/backend/docs/INTERFACE_CONTRACT.md)
