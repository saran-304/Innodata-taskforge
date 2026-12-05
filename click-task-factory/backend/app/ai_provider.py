import os

from dotenv import load_dotenv
from google import genai
from groq import Groq

load_dotenv()

GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.8-flash")
GROQ_MODEL = os.getenv("GROQ_MODEL", "openai/gpt-oss-120b")


def generate_text(prompt: str, json_mode: bool = False) -> dict:
    """Generate text using Gemini first and Groq as fallback."""

    errors = []

    # Primary provider: Gemini
    gemini_key = os.getenv("GEMINI_API_KEY")

    if gemini_key:
        try:
            client = genai.Client(api_key=gemini_key)

            config = (
                {"response_mime_type": "application/json"}
                if json_mode else None
            )

            response = client.models.generate_content(
                model=GEMINI_MODEL,
                contents=prompt,
                config=config,
            )

            if response.text:
                return {
                    "provider": "Gemini",
                    "model": GEMINI_MODEL,
                    "text": response.text,
                }

            errors.append("Gemini returned an empty response.")

        except Exception as error:
            errors.append(f"Gemini failed: {type(error).__name__}: {error}")

    else:
        errors.append("Gemini API key is not configured.")

    # Fallback provider: Groq
    groq_key = os.getenv("GROQ_API_KEY")

    if groq_key:
        try:
            client = Groq(api_key=groq_key)

            request = {
                "model": GROQ_MODEL,
                "messages": [{"role": "user", "content": prompt}],
                "max_completion_tokens": 8000,
            }
            response = client.chat.completions.create(**request)

            generated_text = response.choices[0].message.content

            if generated_text:
                return {
                    "provider": "Groq",
                    "model": GROQ_MODEL,
                    "text": generated_text,
                }

            errors.append("Groq returned an empty response.")

        except Exception as error:
            errors.append(f"Groq failed: {type(error).__name__}: {error}")

    else:
        errors.append("Groq API key is not configured.")

    raise RuntimeError("AI generation failed. " + " ".join(errors))

