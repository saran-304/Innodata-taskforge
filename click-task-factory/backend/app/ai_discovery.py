import json
import re

from app.ai_provider import generate_text
from app.intelligence import analyze_code_intelligence
from app.repository import REPOSITORY_PATH


def extract_json(text: str) -> dict:
    cleaned = text.strip()
    cleaned = re.sub(
        r"^```(?:json)?\s*|\s*```$",
        "",
        cleaned,
        flags=re.IGNORECASE,
    )
    start = cleaned.find("{")
    end = cleaned.rfind("}")

    if start == -1 or end == -1:
        raise ValueError("AI response did not contain a JSON object.")

    return json.loads(cleaned[start:end + 1])


def discover_ai_features() -> dict:
    """Generate ten source-informed feature-development candidates."""

    analysis = analyze_code_intelligence()
    module_summary = []

    for module in analysis["modules"]:
        module_summary.append({
            "module": module["module"],
            "public_functions": [
                item["name"]
                for item in module["functions"]
                if item["is_public"]
            ],
            "public_classes": [
                item["name"]
                for item in module["classes"]
                if item["is_public"]
            ],
        })

    test_files = sorted(
        path.relative_to(REPOSITORY_PATH / "tests").as_posix()
        for path in (REPOSITORY_PATH / "tests").rglob("test_*.py")
    )

    repository_context = {
        "repository": "Click",
        "version": "8.5.1",
        "modules": module_summary,
        "test_files": test_files,
        "known_existing_capabilities": [
            "Group command lookup and command resolution",
            "Context.default_map for default option values",
            "auto_envvar_prefix for environment variables",
            "gettext and ngettext usage",
            "ProgressBar with configurable fill_char, empty_char, bar_template, width, ETA and percentage",
            "HelpFormatter and command help formatting",
            "Shell completion support",
            "Command and group decorators",
        ],
    }

    prompt = f"""
You are an expert Python open-source maintainer.

Generate exactly TEN distinct, useful FEATURE-DEVELOPMENT task
candidates for the Click 8.5.1 Python CLI framework.

Repository evidence:
{json.dumps(repository_context, indent=2)}

STRICT RULES:
1. Only propose new user-facing behavior, never bug fixes.
2. Do not propose any capability listed in known_existing_capabilities.
3. Do not suggest command aliases, config file loaders,
   gettext/i18n wrappers, progress bar styles, or man-page generation.
   These have already been considered and must not be repeated.
4. Do not invent existing APIs or claim that a capability is missing.
5. Each candidate must be substantively different from every other one.
6. Each must be feasible as a focused feature task with automated tests.
7. Prefer capabilities that can be implemented within Click itself,
   without requiring a large external service or dependency.
8. Use only module paths present in the repository evidence.
9. For each idea, describe exactly what source code, tests, and docs
   must be inspected to check whether the behavior already exists.
10. Do not claim novelty is confirmed. Mark confidence conservatively.
11. Avoid generic ideas such as "improve usability" or "add flexibility".
12. Do not produce multiple variations of the same feature.

Return ONLY valid JSON with this structure:

{{
  "repository": "click",
  "candidates": [
    {{
      "title": "Short feature title",
      "user_problem": "Specific user problem",
      "proposed_capability": "Precise new observable behavior",
      "technical_rationale": "How it could fit the existing architecture",
      "relevant_modules": ["Existing module paths"],
      "existing_behavior_to_verify": [
        "Specific source, test, or documentation checks"
      ],
      "acceptance_criteria": [
        "Observable behavior that automated tests can verify"
      ],
      "novelty_risks": [
        "Ways the feature might already exist"
      ],
      "confidence": "low"
    }}
  ]
}}
"""

    result = generate_text(prompt, json_mode=True)
    data = extract_json(result["text"])
    candidates = data.get("candidates", [])

    if not 5 <= len(candidates) <= 10:
        raise ValueError(
            f"Expected 5 to 10 candidates, received {len(candidates)}."
        )

    required_fields = [
        "title",
        "user_problem",
        "proposed_capability",
        "technical_rationale",
        "relevant_modules",
        "existing_behavior_to_verify",
        "acceptance_criteria",
        "novelty_risks",
        "confidence",
    ]

    for candidate in candidates:
        missing = [
            field for field in required_fields
            if field not in candidate
        ]
        if missing:
            raise ValueError(
                f"Candidate is missing fields: {missing}"
            )

    return {
        "repository": "click",
        "ai_provider": result["provider"],
        "ai_model": result["model"],
        "candidate_count": len(candidates),
        "verification_required": True,
        "important_note": (
            "AI suggestions are not proof of novelty. "
            "Every candidate requires source, test, and documentation review."
        ),
        "candidates": candidates,
    }

