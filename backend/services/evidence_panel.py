"""Evidence & Risk for one job description against one candidate, for the website and the extension.

Same idea as the desktop app's pack panel: which JD requirements the CV can prove (with the source line),
which have no evidence, and what could block an application. Pure and offline; never raises.
"""
from __future__ import annotations

from typing import Any, Dict, List


def build_evidence_panel(candidate: Dict[str, Any], jd_text: str, title: str = "", company: str = "") -> Dict[str, Any]:
    empty = {"keywords_found": [], "keywords_missing": [], "evidence": {}, "alias_matches": [],
             "requirements_gap": [], "knockouts": [], "risks": [], "coverage": "0/0"}
    if not (jd_text or "").strip() or not isinstance(candidate, dict):
        return empty
    try:
        # Imported here so a packaging problem can only hide this panel, never stop the server from starting.
        from . import cv_master, jd_analyzer
        info = jd_analyzer.analyze_jd(jd_text, title=title, company=company)
        master = cv_master.build_structured_master(candidate)
    except Exception:  # noqa: BLE001 - the panel is optional; the analysis must still return
        return empty
    reqs = info.get("requirements", {}) or {}
    tiers = [("must_have", reqs.get("must_have", [])), ("strong", reqs.get("strong", [])),
             ("nice_to_have", reqs.get("nice_to_have", []))]
    found: List[str] = []
    missing: List[str] = []
    evidence: Dict[str, str] = {}
    aliases: List[str] = []
    missing_must: List[str] = []
    seen = set()
    for tier, terms in tiers:
        for term in terms or []:
            key = str(term).strip().lower()
            if not key or key in seen:
                continue
            seen.add(key)
            ev = cv_master.has_evidence(term, master)
            if ev.get("evidenced"):
                found.append(term)
                evidence[term] = str(ev.get("snippet") or "")[:240]
                if ev.get("alias_used"):
                    aliases.append(f"{ev['alias_used']} -> {term}")
            else:
                missing.append(term)
                if tier == "must_have":
                    missing_must.append(term)
    gap = (info.get("seniority") or {}).get("gap_note")
    knockouts = [f"{k.get('category')}: {k.get('evidence')}" for k in info.get("knockouts", []) or []]
    risks: List[str] = [f"Knockout: {k}" for k in knockouts]
    if gap:
        risks.append(f"Seniority: {gap}")
    if missing_must:
        risks.append("No evidence for required: " + ", ".join(missing_must[:8]))
    total = len(found) + len(missing)
    return {"keywords_found": found, "keywords_missing": missing, "evidence": evidence, "alias_matches": aliases,
            "requirements_gap": [gap] if gap else [], "knockouts": knockouts, "risks": risks,
            "coverage": f"{len(found)}/{total}"}


def attach(dumped: Dict[str, Any], candidate: Any, jd_text: str, title: str = "", company: str = "") -> Dict[str, Any]:
    """Add ``evidence_panel`` to an analysis dict in place."""
    if isinstance(dumped, dict):
        dumped["evidence_panel"] = build_evidence_panel(candidate if isinstance(candidate, dict) else {}, jd_text, title, company)
    return dumped
