import json
from pathlib import Path

from app.verification import verify_feature_candidates

project_root = Path(__file__).resolve().parents[2]
batch_file = project_root / "generated-tasks" / "discovery-batch.json"

with batch_file.open("r", encoding="utf-8") as file:
    discovery = json.load(file)

print("Using saved discovery batch...")
print("Candidates:", discovery["candidate_count"])

verification = verify_feature_candidates(
    discovery["candidates"]
)

print("\nREPOSITORY VERIFICATION")
print("=======================")

for index, item in enumerate(verification["results"], start=1):
    print(f"\n{index}. {item['title']}")
    print("Status:", item["status"])
    print("Evidence matches:", item["evidence_match_count"])
    print("Keywords:", item["keywords_checked"])

    for area, evidence_list in item["evidence_by_area"].items():
        print(f"\n  {area.upper()}:")

        for evidence in evidence_list[:5]:
            print(
                f"    {evidence['file']}:{evidence['line']} "
                f"[{evidence['keyword']}]"
            )

print("\nImportant:", verification["important_note"])
