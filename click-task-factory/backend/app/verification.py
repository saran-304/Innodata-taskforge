import re

from app.repository import REPOSITORY_PATH


SEARCH_AREAS = {
    "source": "src",
    "tests": "tests",
    "documentation": "docs",
}

EXTENSIONS = {".py", ".rst", ".md", ".toml", ".txt"}

STOP_WORDS = {
    "this", "that", "with", "from", "have", "does",
    "should", "would", "could", "their", "there",
    "where", "when", "what", "which", "will", "into",
    "also", "only", "such", "than", "then", "them",
    "they", "these", "those", "each", "must", "more",
    "some", "many", "very", "user", "users", "feature",
    "existing", "behavior", "check", "checks", "click",
    "command", "commands", "support", "using", "file",
    "files", "code", "function", "functions", "class",
    "classes", "implementation", "repository", "module",
    "modules", "currently", "context", "manager", "api",
    "decorator", "hook", "dynamic", "loading", "mode",
    "types", "confirm", "group", "argument", "new",
    "add", "added", "provide", "allows", "allow",
    "make", "based", "works", "used", "uses",
}


def extract_search_terms(candidate):
    title = candidate.get("title", "")
    capability = candidate.get("proposed_capability", "")

    text = f"{title} {capability}".lower()
    words = re.findall(r"[a-z_][a-z0-9_]{3,}", text)

    terms = []

    for word in words:
        if word not in STOP_WORDS and word not in terms:
            terms.append(word)

    return terms[:12]


def scan_area(area_name, folder, keywords):
    root = REPOSITORY_PATH / folder
    matches = []
    counts = {}

    if not root.is_dir():
        return matches

    for keyword in keywords:
        counts[keyword] = 0

    for file_path in sorted(root.rglob("*")):
        if not file_path.is_file():
            continue

        if file_path.suffix.lower() not in EXTENSIONS:
            continue

        try:
            lines = file_path.read_text(
                encoding="utf-8",
                errors="replace",
            ).splitlines()
        except OSError:
            continue

        for line_number, line in enumerate(lines, start=1):
            for keyword in keywords:
                if counts[keyword] >= 5:
                    continue

                pattern = (
                    r"(?<![a-zA-Z0-9_])"
                    + re.escape(keyword)
                    + r"(?![a-zA-Z0-9_])"
                )

                if re.search(pattern, line, re.IGNORECASE):
                    matches.append({
                        "area": area_name,
                        "file": file_path.relative_to(
                            REPOSITORY_PATH
                        ).as_posix(),
                        "line": line_number,
                        "keyword": keyword,
                        "snippet": line.strip()[:200],
                    })

                    counts[keyword] += 1

    return matches


def verify_feature_candidates(candidates):
    results = []

    for candidate in candidates:
        keywords = extract_search_terms(candidate)

        evidence = {}

        for area_name, folder in SEARCH_AREAS.items():
            evidence[area_name] = scan_area(
                area_name,
                folder,
                keywords,
            )

        total = sum(len(items) for items in evidence.values())

        results.append({
            "title": candidate.get("title", "Untitled"),
            "keywords_checked": keywords,
            "evidence_match_count": total,
            "evidence_by_area": evidence,
            "status": "manual_review_required",
        })

    return {
        "repository": "click",
        "features_checked": len(results),
        "verification_type": "focused_keyword_evidence_scan",
        "important_note": (
            "Keyword matches are not proof that a feature exists. "
            "No matches are not proof that a feature is missing. "
            "Manual implementation and behavior review is mandatory."
        ),
        "results": results,
    }
