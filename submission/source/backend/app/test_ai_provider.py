from app.ai_provider import generate_text

result = generate_text(
    "Explain what a Python function is in two simple sentences."
)

print("\nAI PROVIDER TEST")
print("----------------")
print("Provider:", result["provider"])
print("Model:", result["model"])
print("\nGenerated response:")
print(result["text"])
