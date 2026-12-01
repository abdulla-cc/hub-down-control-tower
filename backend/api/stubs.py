"""Placeholder actions until the planner and action builder exist (Phases 4-5).

Listed in /health.placeholders. Events, tags and security escalations are real
(Phase 3a, backend/pipeline.py); only these two example actions are made up.
"""

from __future__ import annotations

# Stub actions: (action fields, autonomy lookup). Built into full Actions by the state,
# which resolves level and approver from config/autonomy.yaml.
STUB_ACTIONS = [
    {
        "action_id": "ACT-0001", "type": "reroute", "about": None, "account": None,
        "title": "Run departure leg:L0456 (BOM->DAC road) below 20% load",
        "summary": "Placeholder. Using this departure at a low load needs a duty-manager approval (NOH-3.2 §8). "
                   "Accepting raises the approval request automatically.",
        "leg_ids": ["L0456"], "approval_ref": "leg:L0456", "approval_required": True,
        "rule_citations": [{"doc_id": "NOH-3.2", "section": "§8",
                            "passage": "Approval is required for: ... any departure used with less than 20% of its capacity."}],
        "route_to": "duty_manager",
    },
    {
        "action_id": "ACT-0002", "type": "customer_message", "about": None, "account": "A00",
        "title": "Status reply to Northwind Electronics about S0202",
        "summary": "Placeholder. E01 asks where S0202 (SIN -> CGK, 120 kg) is. Key account: acknowledge "
                   "within 30 minutes (CCS-2.0 §1).",
        "shipment_ids": ["S0202"], "source_email_ids": ["E01"], "approval_required": False,
        "rule_citations": [{"doc_id": "CCS-2.0", "section": "§1",
                            "passage": "Key accounts: acknowledge within 30 minutes."}],
        "route_to": "account_manager",
        "draft_message": "Dear Maya Tan, thank you for your message about S0202. We are checking its live plan "
                         "and will send you its route and expected delivery shortly. (Draft, not sent.)",
    },
]
