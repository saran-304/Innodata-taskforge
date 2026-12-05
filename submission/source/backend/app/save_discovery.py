import json
from pathlib import Path

from app.ai_discovery import discover_ai_features

project_root = Path(__file__).resolve().parents[2]
output_dir = project_root / "generated-tasks"
output_dir.mkdir(parents=True, exist_ok=True)

output_file = output_dir / "discovery-batch.json"

if output_file.exists():
    raise FileExistsError(
        f"{output_file} already exists. "
        "The saved discovery batch will not be overwritten."
    )

print("Generating five feature candidates...")

result = discover_ai_features()

with output_file.open("w", encoding="utf-8") as file:
    json.dump(result, file, indent=2, ensure_ascii=False)

print("\nDiscovery batch saved successfully.")
print("File:", output_file)
print("Candidates:", result["candidate_count"])

for index, candidate in enumerate(result["candidates"], start=1):
    print(f"{index}. {candidate['title']}")
