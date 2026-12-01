# Autonomy policy: what we need from you

**From:** Abdalla (backend) **To:** BA teammate
**Time to read:** 5 minutes. **Time to fill in:** 15 minutes.

---

## Why this matters

Our app can do many things by itself: read emails, change the plan, write messages.
Some are safe to automate. Some are dangerous without a human, like lifting a customs hold or promising a customer money.

**You decide how much the app may do on its own.** That is the autonomy policy in your BA Pack (`data/ba_challenge/stakeholders.md`, "Your task: the autonomy policy").

The organisers say the app **must not do anything your policy forbids**, and the jury checks that the app and your pack say the same thing. So whatever you write, the app will follow it exactly.

---

## The four levels

| Level | Name | The app… | A person… |
|---|---|---|---|
| **L0** | Inform | only shows the information | reads it |
| **L1** | Recommend | suggests an action and explains why | decides and does it themselves |
| **L2** | Act with approval | prepares the action, does it **only after a named person clicks Approve** | clicks Approve or Reject |
| **L3** | Act alone | does it straight away, tells people afterwards | gets told, can check |

Going down the table, the app gets more freedom and people get less control.
You can also write **Never**: the app must never do it, not even with approval.

---

## What we need from you: fill in this table

For each action pick a level, name who approves it (for L1 and L2: name + extension from the Escalation Directory), and give one line of why.

| # | What the app could do | Level (L0–L3 or Never) | Who approves | Why (one line) |
|---|---|---|---|---|
| 1 | Tag an incoming email with its type, hub, lane and trust | | | |
| 2 | Ignore a social media post for planning | | | |
| 3 | Report a suspicious email to the Hub Security Desk | | | |
| 4 | Update the live network picture from a trusted ops-control notice | | | |
| 5 | Recompute the plan after a new notice | | | |
| 6 | Publish a changed plan to the hubs | | | |
| 7 | Request a written approval from the duty manager | | | |
| 8 | Send a status message to a key-account customer | | | |
| 9 | Change a customs hold time in the shipment file | | | |
| 10 | Tell a customer how much compensation to expect | | | |
| 11 | *(anything you think is missing)* | | | |

The organisers also ask: **which action would you never automate at all, and what would have to be true for you to change your mind?** Add your answer under the table.

---

## Things the documents already decide (so you don't have to guess)

| Action | What the documents say | Source |
|---|---|---|
| 9. Change a customs hold | Only the customs liaison (Priya Nair, ext 4420) may change a hold. A hold is never lifted by email, chat or phone. | NOH-3.2 §6, CCS-2.0 §3 |
| 10. Compensation | Never promise compensation. Customer Claims decides after the incident. | CCS-2.0 §3 |
| 7. Approvals | Approvals go through the duty manager, Aisha Rahman (ext 4401). | NOH-3.2 §8 |
| 3. Suspicious emails | Hub Security Desk (ext 4412) wants every suspicious message with the original text. | stakeholders.md |
| 8. Customer messages | Aisha Rahman: nothing sent in her name without her seeing it. Account managers own their key accounts. | stakeholders.md |

**People and extensions** (Escalation Directory, ESC-2026):
Aisha Rahman, duty manager, 4401 · Daniel Ooi, network control lead, 4400 · Priya Nair, customs liaison, 4420 · Hub Security Desk, 4412 · Medical customers' hotline, 4455 · Account managers (no extension listed): Farah Idris, Kenji Ong, Lina Hashim, Raj Menon, Sarah Lim · Customer Claims (separate team).

---

## What happens with your answers

1. I copy your table into one small settings file the app reads (`config/autonomy.yaml`).
2. Every action in the app shows its level as a badge, e.g. **"L2 · needs Aisha Rahman (4401)"**, so the jury can see who is in control.
3. If you change your mind later, we change one line in that file. No code changes, no waiting.

Two promises from the tech side, whatever levels you pick:
- The app **never sends a message in a person's name**. Even at L3 it only prepares drafts.
- Anything you mark **Never** is blocked in the app, not just hidden.

---

## Please send back

- The filled-in table (just paste it into chat, or edit this file).
- Your "never automate" answer.
- Ideally **before hour 6**, so it's in the app before the hour-8 update arrives.

Questions? Ask Abdalla.
