"""Analyst feedback, user appeals against blocks, and human review (docs/TASARIM.md section 4)."""
import json
from datetime import datetime, timedelta

from ueba.policy.rbac import Forbidden, require

APPLIED = ("applied",)


def submit_feedback(repo, case_id: int, analyst: str, role: str, label: str, note: str, t: datetime, suppress_days: int) -> dict:
    """Feedback never changes a global threshold: it stores a label and, for a false positive, a time-limited
    user x rule suppression."""
    require(role, "feedback")
    if label not in ("true_positive", "false_positive"):
        raise ValueError(label)
    case = repo.get_case(case_id)
    fid = repo.add_feedback(case_id, analyst, label, note, t)
    sup = []
    if label == "false_positive":
        rules = set()
        for a in repo.alerts_of(case_id):
            rules |= set(json.loads(a["evidence"]).get("rules", []))
        for r in sorted(rules):
            sup.append(repo.add_suppression(case["user_pseudonym"], int(r), t, t + timedelta(days=suppress_days), case_id))
    repo.audit(t, analyst, role, "feedback", f"case:{case_id}", {"label": label, "suppressions": len(sup)})
    return {"feedback_id": fid, "suppressions": sup}


def submit_appeal(repo, case_id: int, user: str, role: str, reason: str, t: datetime, recorded_by: str = "") -> dict:
    """Only a blocked (applied disable_account) user can appeal; the review shows the reason and the evidence list."""
    require(role, "appeal_submit")
    blocks = [a for a in repo.actions_of(case_id) if a["action"] == "disable_account" and a["status"] in APPLIED]
    if not blocks:
        raise ValueError("no applied block on this case")
    aid = repo.add_appeal(case_id, blocks[-1]["id"], user, t, reason)
    repo.audit(t, recorded_by or user, role, "appeal_submitted", f"case:{case_id}", {"appeal_id": aid, "for_user": user})
    return {"appeal_id": aid, "evidence": appeal_view(repo, aid)["evidence"]}


def appeal_view(repo, appeal_id: int) -> dict:
    ap = repo.get_appeal(appeal_id)
    alerts = repo.alerts_of(ap["case_id"])
    return {"appeal": ap, "reason": ap["reason"],
            "evidence": [{"ts": a["ts"], "risk": a["risk"], "level": a["level"], "model_version": a["model_version"],
                          **json.loads(a["evidence"])} for a in alerts]}


def review_appeal(repo, adapter, appeal_id: int, reviewer: str, role: str, decision: str, note: str, t: datetime,
                  suppress_days: int) -> str:
    """overturn: restore the account, label the case a false positive and suppress its rules; uphold: keep the block."""
    require(role, "appeal_review")
    ap = repo.get_appeal(appeal_id)
    if ap["status"] != "open":
        return "already_decided"
    if repo.get_action(ap["action_id"])["reason"].endswith(f" by {reviewer}"):
        raise Forbidden("Kendi uyguladığınız engellemenin itirazını karara bağlayamazsınız.")
    if decision == "overturn":
        act = repo.get_action(ap["action_id"])
        adapter.restore_account(ap["user_pseudonym"], act["idempotency_key"], t)
        repo.set_action(act["id"], "reverted", t, f"appeal {appeal_id} overturned by {reviewer}")
        repo.decide_appeal(appeal_id, "overturned", reviewer, t, note)
        submit_feedback(repo, ap["case_id"], reviewer, "admin" if role == "admin" else "analyst", "false_positive",
                        f"appeal {appeal_id} overturned", t, suppress_days)
    elif decision == "uphold":
        repo.decide_appeal(appeal_id, "upheld", reviewer, t, note)
    else:
        raise ValueError(decision)
    repo.audit(t, reviewer, role, "appeal_" + decision, f"appeal:{appeal_id}", {"case_id": ap["case_id"], "note": note})
    return decision
