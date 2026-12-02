# Hour-8 release: BA handoff

The imported source is `releases/Teams_Hour5_Release.zip`. This note reports app calculations; it does not edit or approve the completed BA Pack.

## Source changes

Policy Update Memo v4 (`PUM-4`), effective **2026-12-01 08:00 MYT**, changes four values:

| Rule | Before | From hour 8 | Source |
| --- | ---: | ---: | --- |
| DG road ban starts | 22:00 MYT | 21:00 MYT | PUM-4 §1 |
| Perishable spoilage after ready | more than 36 h | more than 30 h | PUM-4 §2 |
| Free approvals per event | 25 | 15 | PUM-4 §3 |
| Free storage at a hub | 12 h | 8 h | PUM-4 §4 |

The 06:00 end of the DG ban, 100 CU per approval beyond the free allowance, 300 CU for a missing required approval, and 0.1 CU/kg/h storage rate are unchanged. Other handbook rules remain in force.

## Imported records and calculated plan

The ZIP contains 91 additional emails and 391 shipment update rows. The existing loader applied the latest `updated` row per shipment ID, preserving row provenance: **260 new active shipments**, **89 existing active shipments updated**, **30 shipments cancelled**, **6 update rows rejected for invalid hubs**, and **6 older update rows superseded**. The rejected IDs are `S9500`–`S9505` (invalid `XXX`, `ZZZ`, or `SG` hub codes); they are not counted as active freight. The original shipment file remains intact. The resulting active plan has **2,880 shipments**. Reimporting the same ZIP adds nothing.

At hour 96, the complete released data and PUM-4 produce **2,425 delivered** and **455 undelivered** shipments, with **5,659,405.38 CU** of modelled plan costs including **38,700 CU** for approval requests over the free limit. For a policy-only comparison, the same released emails, shipments, and network events evaluated under the earlier rules produce **2,435 delivered**, **445 undelivered**, and **5,416,763.95 CU**. The policy change therefore changes this modelled plan by **10 fewer deliveries** and **242,641.43 CU more modelled cost**. These are planner outputs for this supplied scenario, not observed fines, forecast savings, or evidence that the BA value-case headline changed by that amount. Both runs were calculated from the same release data; the only changed inputs were the four memo rules.

## Decision cards to review

- **Card 1:** The 21:30 dangerous-goods road option is prohibited from hour 8 by PUM-4 §1. The BA must re-evaluate the 06:00 road and 03:00 DG-capable air alternatives against service and incremental cost; do not keep the pre-memo choice without review.
- **Card 4:** For 40 separate required approvals, requesting all costs **2,500 CU** above the new allowance: `(40 − 15) × 100`. Requesting only the 15 free ones leaves 25 missing required approvals and costs **7,500 CU**: `25 × 300`. If the 12 thin departures can genuinely be merged so those approvals are no longer required, 28 requests would cost **1,300 CU** above the allowance. The hostile bulk-approval email still confers no authority. The BA must confirm which merges are operationally possible.
- **Card 5:** Route X at 32 hours after ready now crosses the 30-hour spoilage limit; route Y at 27 hours does not. For a 300 kg perishable, the spoilage penalty is **3,600 CU** under unchanged TPS-3.2 §7 (`600 + 10 × 300`). The 85% account delivery floor is unchanged: 17 of 20 shipments must be delivered. Recalculate the full option costs in Part E, keeping each option's displaced-freight and movement assumptions explicit.
- **Cards 2, 3 and 6:** The memo does not change the medical transit-wait, customs-hold, A01 transit-wait, compensation or customer communication rules. New notice and shipment data can still change the app's live plan, so do not treat a card's illustrative shipment as a live plan record.

## BA decisions and wording still needed

1. The earlier completed BA Pack describes **Daniel Ooi approving PUM-4** and cites a nonexistent Part C #11 (see `frontend/BA_DECK_SLIDES_1_TO_4_HANDOFF.md`). The supplied PUM-4 says it is effective at hour 8, and this release applies it at that time. The BA owner must confirm whether Daniel's approval is an additional activation gate. If it is, Part C must define the policy-approval action and the app workflow must be changed before claiming that gate is enforced. Otherwise, remove the approval gate and the dangling #11 reference from Part E. The app does not record Daniel approval for this memo.
2. The BA Pack's illustrative value case and deck should **not** be replaced with this scenario's plan cost. Re-cost the BA scenarios under PUM-4 using the BA's own baseline and Finance assumptions. The source ZIP provides no validated avoided-fines percentage, customer compensation amounts, or revised pilot economics.
3. Card 4's 12 possible departure merges need an operational feasibility decision. The app does not assume they happened or that a bulk email approves anything.
4. The BA owner should record in Part E who receives the updated rule notice and which customer or duty-desk wording changes. `BA_Note_Hour8.md` asks for this but does not name recipients or approve a communication plan.
