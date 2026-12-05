"""Module B - Feature discovery.

Sources of candidates (all go through the same deterministic validation):

1. Stored AI discovery batches produced earlier by the Groq ``openai/gpt-oss-120b``
   model (``generated-tasks/discovery-batch*.json``).
2. Task-source specifications (``task_sources/*/spec.json``).
3. A live LLM call, only when ``TASKFORGE_LLM_PROVIDER`` and a key are configured.

Validation rejects bug fixes, features that already exist at the baseline
(evidence from executable probes), candidates unrelated to Click, duplicates
and candidates that need the baseline modified before the task starts.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path

from taskforge import llm
from taskforge.config import Settings
from taskforge.probes import ABSENT_TYPES, PRESENT_TYPES, evaluate
from taskforge.similarity import jaccard, tokens

REQUIRED_FIELDS = [
    "title",
    "problem",
    "existing_behavior",
    "proposed_behavior",
    "implementation_approach",
    "relevant_modules",
    "acceptance_criteria",
    "test_scenarios",
    "dependencies",
    "novelty",
]

BUGFIX_PATTERN = re.compile(
    r"\b(fix(es|ed)?|bug|regression|incorrect(ly)?|crash(es)?|broken|typo)\b", re.I
)
PRECONDITION_PATTERN = re.compile(
    r"\b(before the task|modify the baseline|pre-?patch|requires? reverting)\b", re.I
)
DUPLICATE_THRESHOLD = 0.45


def normalize_ai_candidate(raw: dict, source: str) -> dict:
    return {
        "title": raw.get("title", "").strip(),
        "problem": raw.get("user_problem", ""),
        "existing_behavior": "; ".join(raw.get("existing_behavior_to_verify", [])),
        "proposed_behavior": raw.get("proposed_capability", ""),
        "implementation_approach": raw.get("technical_rationale", ""),
        "relevant_modules": raw.get("relevant_modules", []),
        "acceptance_criteria": raw.get("acceptance_criteria", []),
        "test_scenarios": raw.get("test_scenarios")
        or [f"verify: {c}" for c in raw.get("acceptance_criteria", [])],
        "dependencies": raw.get("dependencies", []),
        "novelty": raw.get("novelty_reasoning")
        or raw.get("novelty")
        or "; ".join(raw.get("novelty_risks", []) if isinstance(raw.get("novelty_risks"), list) else [str(raw.get("novelty_risks") or "")]),
        "confidence": raw.get("confidence"),
        "source": source,
    }


def load_candidates(settings: Settings) -> tuple[list[dict], list[dict]]:
    candidates, sources = [], []
    for path in sorted(settings.task_sources.glob("*/spec.json")):
        spec = json.loads(path.read_text(encoding="utf-8"))
        spec["source"] = f"task_sources/{path.parent.name}/spec.json"
        spec["task_source"] = path.parent.name
        candidates.append(spec)
    sources.append({"kind": "task_sources", "count": len(candidates)})

    for batch in settings.discovery_batches:
        if not batch.exists():
            sources.append({"kind": "ai_batch", "path": str(batch), "status": "missing"})
            continue
        data = json.loads(batch.read_text(encoding="utf-8-sig"))
        items = data.get("candidates", [])
        for raw in items:
            candidates.append(normalize_ai_candidate(raw, f"{batch.parent.name}/{batch.name}"))
        sources.append(
            {
                "kind": "ai_batch",
                "path": f"{batch.parent.name}/{batch.name}",
                "provider": data.get("ai_provider"),
                "model": data.get("ai_model"),
                "count": len(items),
            }
        )
    return candidates, sources


DISCOVERY_MODES = ("auto", "stored", "live")


def live_llm_candidates(analysis: dict, mode: str = "auto") -> tuple[list[dict], dict]:
    if mode == "stored":
        return [], {"kind": "live_llm", "status": "skipped", "reason": "stored-batch replay requested"}
    if llm.configured_provider() is None:
        if mode == "live":
            raise llm.LLMNotConfigured(
                "live discovery requested but no provider key is configured on the server (set GROQ_API_KEY)"
            )
        return [], {"kind": "live_llm", "status": "not_configured"}
    modules = [
        {
            "module": m["module"],
            "public_functions": [f["name"] for f in m["functions"] if f["public"]],
            "public_classes": [c["name"] for c in m["classes"] if c["public"]],
        }
        for m in analysis["source"]["modules"]
    ]
    prompt = (
        "You are proposing feature-development tasks (NOT bug fixes) for the Python "
        f"library Click {analysis['repository']['version']} at commit "
        f"{analysis['baseline']['commit']}. Only use the modules listed; do not invent files.\n"
        f"Modules: {json.dumps(modules)}\n"
        'Return JSON {"candidates": [...]} with 5 items, each with keys: title, '
        "user_problem, proposed_capability, technical_rationale, relevant_modules, "
        "existing_behavior_to_verify (list), acceptance_criteria (list), test_scenarios "
        "(list), dependencies (list), novelty_reasoning."
    )
    try:
        data, meta = llm.complete_json(prompt)
    except Exception as exc:  # network / provider errors are reported, not hidden
        if mode == "live":
            raise RuntimeError(f"live discovery failed: {type(exc).__name__}: {exc}") from exc
        return [], {"kind": "live_llm", "status": "error", "error": f"{type(exc).__name__}: {exc}"}
    items = [normalize_ai_candidate(c, f"live:{meta['model']}") for c in data.get("candidates", [])]
    return items, {"kind": "live_llm", "status": "ok", **meta, "count": len(items)}


def norm_title(title: str) -> str:
    return re.sub(r"\s+", " ", title.replace("\u2011", "-").replace("\u2013", "-")).strip().lower()


def _text(c: dict) -> str:
    return " ".join([c.get("title", ""), c.get("problem", ""), c.get("proposed_behavior", "")])


def validate(candidates: list[dict], analysis: dict, settings: Settings, review: dict) -> list[dict]:
    known_modules = {m["module"].replace(".", "/") + ".py" for m in analysis["source"]["modules"]}
    known_modules |= {m.removeprefix("click/") for m in list(known_modules)}
    results = []
    accepted_texts: list[tuple[str, set]] = []

    # Packaged task sources are evaluated first so that later duplicates point at them.
    ordered = sorted(candidates, key=lambda c: (0 if c.get("task_source") else 1))
    lineage = {
        norm_title(origin): c["task_source"]
        for c in ordered
        if c.get("task_source")
        for origin in c.get("origin_candidates", [])
    }
    for cand in ordered:
        if not cand.get("task_source") and norm_title(cand["title"]) in lineage:
            results.append(
                {
                    **cand,
                    "status": "merged",
                    "merged_into": lineage[norm_title(cand["title"])],
                    "rejection_reasons": [],
                    "novelty_evidence": [],
                    "novelty_verified": None,
                }
            )
            continue
        reasons, evidence = [], []
        # ``dependencies`` may legitimately be an empty list; everything else must be non-empty.
        missing = [
            f for f in REQUIRED_FIELDS
            if cand.get(f) is None or (f != "dependencies" and not cand.get(f))
        ]
        if missing:
            reasons.append(f"schema: missing fields {missing}")

        if BUGFIX_PATTERN.search(cand.get("title", "") + " " + cand.get("proposed_behavior", "")):
            reasons.append("bug-fix wording in title/proposed behaviour")
        if PRECONDITION_PATTERN.search(cand.get("implementation_approach", "")):
            reasons.append("requires modifying the baseline before the task starts")

        mods = [m.removeprefix("src/") for m in cand.get("relevant_modules", [])]
        if mods and not any(m in known_modules or f"src/{m}" in known_modules for m in mods):
            reasons.append(f"unrelated to Click: none of {mods} exist at baseline")

        probes = cand.get("novelty_probes") or review.get(norm_title(cand["title"]), {}).get("probes", [])
        for probe in probes:
            res = evaluate(probe, settings.baseline_repo, settings.baseline_commit)
            evidence.append(res)
            if probe["type"] in ABSENT_TYPES and not res["holds"]:
                reasons.append(f"already exists upstream: {res['evidence']}")
            if probe["type"] in PRESENT_TYPES and res["holds"]:
                reasons.append(f"already exists upstream: {res['evidence']}")

        toks = set(tokens(_text(cand)))
        duplicate_of = None
        for title, other in accepted_texts:
            score = jaccard(toks, other)
            if score >= DUPLICATE_THRESHOLD:
                duplicate_of = (title, round(score, 3))
                break
        if duplicate_of:
            reasons.append(f"duplicate of {duplicate_of[0]!r} (token Jaccard {duplicate_of[1]})")

        novelty_verified = bool(probes) and not any(r.startswith("already exists") for r in reasons)
        if not reasons and not novelty_verified:
            status = "needs_probe"  # cannot be accepted without executable novelty evidence
        else:
            status = "accepted" if not reasons else "rejected"
        if status == "accepted":
            accepted_texts.append((cand["title"], toks))
        results.append(
            {
                **cand,
                "status": status,
                "rejection_reasons": reasons,
                "novelty_evidence": evidence,
                "novelty_verified": novelty_verified,
            }
        )
    return results


def discover(settings: Settings, analysis: dict, mode: str = "auto") -> dict:
    if mode not in DISCOVERY_MODES:
        raise ValueError(f"mode must be one of {DISCOVERY_MODES}")
    candidates, sources = load_candidates(settings)
    live, live_meta = live_llm_candidates(analysis, mode)
    candidates.extend(live)
    sources.append(live_meta)
    review_path = settings.factory_root / "discovery_review.json"
    raw_review = json.loads(review_path.read_text(encoding="utf-8")) if review_path.exists() else {}
    review = {norm_title(k): v for k, v in raw_review.items() if not k.startswith("_")}
    validated = validate(candidates, analysis, settings, review)
    counts: dict[str, int] = {}
    for c in validated:
        counts[c["status"]] = counts.get(c["status"], 0) + 1
    return {
        "schema": "taskforge/feature_discovery/v1",
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "baseline_commit": settings.baseline_commit,
        "mode": mode,
        "live_llm_used": live_meta.get("status") == "ok",
        "sources": sources,
        "candidate_count": len(validated),
        "status_counts": counts,
        "candidates": validated,
    }
