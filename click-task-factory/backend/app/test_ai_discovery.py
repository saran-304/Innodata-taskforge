from app.ai_discovery import discover_ai_features

result = discover_ai_features()

print("\nAI FEATURE DISCOVERY")
print("====================")
print("Repository:", result["repository"])
print("Provider:", result["ai_provider"])
print("Model:", result["ai_model"])
print("Candidates:", result["candidate_count"])

for index, candidate in enumerate(result["candidates"], start=1):
    print(f"\n{index}. {candidate['title']}")
    print("Problem:", candidate["user_problem"])
    print("Capability:", candidate["proposed_capability"])
    print("Confidence:", candidate["confidence"])
    print("Verify:", candidate["existing_behavior_to_verify"])

print("\nVerification required:", result["verification_required"])
