import ast
import json
import re
import subprocess
from pathlib import Path

from app.ai_provider import generate_text
from app.repository import REPOSITORY_PATH, analyze_repository

ROOT = Path(__file__).resolve().parents[2]
BATCH = ROOT / "generated-tasks" / "discovery-batch.json"
OUTPUT = ROOT / "generated-tasks" / "draft-packages"

STOP_WORDS = {
    "that", "this", "with", "from", "into", "their", "there",
    "should", "could", "would", "feature", "support", "click",
    "helpers", "enhanced", "built", "automatic", "generation",
    "command", "style", "styles", "using", "provide", "based",
}


def clean_slug(value):
    return re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")[:55]


def parse_response(raw):
    raw = raw.strip()
    raw = re.sub(r"^```(?:json)?\\s*", "", raw)
    decoder = json.JSONDecoder()

    start = raw.find("{")
    if start == -1:
        raise ValueError("AI response contains no JSON object")

    data, end = decoder.raw_decode(raw[start:])

    if not isinstance(data, dict):
        raise ValueError("AI response JSON must be an object")

    return data




def collect_code_context(candidate):
    """Collect relevant source and test evidence from the fixed baseline."""
    terms_text = " ".join([
        str(candidate.get("title", "")),
        str(candidate.get("proposed_capability", "")),
        str(candidate.get("description", "")),
    ])

    terms = {
        word.lower()
        for word in re.findall(r"[a-zA-Z_]{3,}", terms_text)
        if word.lower() not in STOP_WORDS
    }

    source_root = REPOSITORY_PATH / "src" / "click"
    test_root = REPOSITORY_PATH / "tests"

    matches = []

    for root, label in ((source_root, "SOURCE"), (test_root, "TESTS")):
        if not root.exists():
            continue

        files = sorted(root.rglob("*.py"))

        for file in files:
            try:
                lines = file.read_text(
                    encoding="utf-8", errors="replace"
                ).splitlines()
            except OSError:
                continue

            scored = []
            for index, line in enumerate(lines):
                lower = line.lower()
                hits = [term for term in terms if term in lower]
                if hits:
                    scored.append((len(hits), index, hits))

            if not scored:
                continue

            scored.sort(reverse=True)
            selected = set()

            for score, index, hits in scored[:5]:
                for position in range(max(0, index - 2),
                                      min(len(lines), index + 3)):
                    selected.add(position)

            relative = file.relative_to(REPOSITORY_PATH)
            excerpt = "\n".join(
                f"{position + 1}: {lines[position]}"
                for position in sorted(selected)
            )

            matches.append(
                (len(scored), f"[{label}] {relative}\n{excerpt}")
            )

    matches.sort(key=lambda item: item[0], reverse=True)

    sections = []
    total = 0

    for score, content in matches:
        if total + len(content) > 10000:
            continue
        sections.append(content)
        total += len(content)

    if not sections:
        return (
            "No direct keyword matches were found. "
            "This does not prove the feature is absent. "
            "Inspect the repository APIs before proposing an implementation."
        )

    return "\n\n".join(sections)


def generate_one(candidate, repository):
    title = candidate.get("title", "New feature")
    context = collect_code_context(candidate)

    prompt = f"""
You are an expert Python maintainer creating a feature task for an
automated coding-task benchmark.

Repository: pallets/click
Version: {repository["version"]}
Exact base commit: {repository["commit"]}
Language: Python
Test framework: pytest
Source directory: src/click
Test directory: tests

FEATURE CANDIDATE:
{json.dumps(candidate, ensure_ascii=False)}

REAL SOURCE AND TEST CONTEXT FROM THAT COMMIT:
{context}

Your task is to propose and implement ONE genuinely new feature.

Return ONLY valid JSON with exactly these keys:
{{
  "slug": "short-kebab-case-name",
  "instruction": "Complete task instructions for a coding agent",
  "test_file": "Complete pytest module as a string",
  "solution_patch": "Complete unified git diff",
  "test_notes": "What the tests verify"
}}

STRICT RULES:
1. Read the supplied code context carefully.
2. If the capability already exists, do not implement it again.
3. Do not create bug fixes, refactors, or documentation-only tasks.
4. Do not claim novelty is proven.
5. The patch must be a valid unified git diff against the exact base commit.
6. Patch paths must be repository-relative and modify source under src/click.
7. Tests must exercise the new public behavior, not merely inspect source text.
8. Tests must be self-contained pytest tests.
9. Do not modify existing repository tests.
10. Do not invent APIs or pretend that tests have passed.
11. If you cannot create a reliable implementation, return empty strings
    for test_file and solution_patch.
12. Return JSON only. No Markdown fences or explanations.
"""

    response = generate_text(prompt, json_mode=True)
    data = parse_response(response["text"])

    for field in ("slug", "instruction", "test_file", "solution_patch"):
        if not data.get(field):
            raise ValueError(f"{title}: missing or empty {field}")

    test_source = data["test_file"]
    ast.parse(test_source)

    if "def test_" not in test_source:
        raise ValueError(f"{title}: no pytest test function")

    patch = data["solution_patch"].strip()

    if "diff --git " not in patch:
        raise ValueError(f"{title}: invalid patch output. Actual response: {patch[:2000]!r}")

    if "diff --git a/src/click/" not in patch:
        raise ValueError(f"{title}: patch does not modify Click source")

    check = subprocess.run(
        ["git", "apply", "--check", "--whitespace=error", "-"],
        cwd=REPOSITORY_PATH,
        input=patch,
        capture_output=True,
        text=True,
    )

    if check.returncode != 0:
        raise ValueError(
            f"{title}: patch does not apply to baseline: "
            f"{check.stderr.strip()}"
        )

    slug = clean_slug(data["slug"])
    if not slug:
        raise ValueError(f"{title}: invalid package name")

    folder = OUTPUT / slug
    if folder.exists():
        raise FileExistsError(f"Draft already exists: {folder}")

    folder.mkdir(parents=True)
    (folder / "instruction.md").write_text(
        data["instruction"].strip() + "\n", encoding="utf-8"
    )
    (folder / "test_feature.py").write_text(
        test_source.strip() + "\n", encoding="utf-8"
    )
    (folder / "solution.patch").write_text(
        patch + "\n", encoding="utf-8"
    )

    manifest = {
        "title": title,
        "slug": slug,
        "repository": "pallets/click",
        "version": repository["version"],
        "base_commit": repository["commit"],
        "provider": response.get("provider"),
        "model": response.get("model"),
        "novelty": "requires_manual_verification",
        "patch_check": "passed",
        "test_syntax": "passed",
        "harbor_validation": "not_run",
        "test_notes": data.get("test_notes", ""),
    }

    (folder / "manifest.json").write_text(
        json.dumps(manifest, indent=2), encoding="utf-8"
    )
    return manifest


def generate_task_packages():
    if not BATCH.exists():
        raise FileNotFoundError(f"Discovery batch not found: {BATCH}")

    repository = analyze_repository()

    if repository["git_status"] != "clean":
        raise RuntimeError("Click baseline is modified. Generation stopped.")

    batch = json.loads(BATCH.read_text(encoding="utf-8"))
    candidates = batch.get("candidates", [])

    if len(candidates) < 5:
        raise ValueError("At least five candidates are required.")

    OUTPUT.mkdir(parents=True, exist_ok=True)
    results = []
    errors = []

    for index, candidate in enumerate(candidates[:5], 1):
        try:
            print(f"Generating code-aware candidate {index}/5...")
            results.append(generate_one(candidate, repository))
        except Exception as error:
            errors.append({
                "candidate": candidate.get("title", f"Candidate {index}"),
                "error": f"{type(error).__name__}: {error}",
            })

    report = {
        "base_commit": repository["commit"],
        "generated_count": len(results),
        "failed_count": len(errors),
        "packages": results,
        "errors": errors,
        "status": "drafts_require_novelty_and_harbor_validation",
    }

    (OUTPUT / "generation-report.json").write_text(
        json.dumps(report, indent=2), encoding="utf-8"
    )
    return report

