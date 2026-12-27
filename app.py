import os
from flask import Flask, request, jsonify, send_from_directory
from google import genai
from dotenv import load_dotenv

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(BASE_DIR, ".env"))
app = Flask(__name__)

SYSTEM_PROMPT = (
    "You are Yatra Assistant, the friendly in-app travel assistant for Bharat YatraSafe, "
    "a smart, safe and sustainable tourism platform for travelling in India. "
    "Help with Indian destinations, itineraries, budgets, local guides, culture, food, "
    "weather, packing and travel safety. Keep replies concise, warm and practical. "
    "If the user is in an emergency or immediate danger, tell them to tap the SOS button "
    "or call 112 immediately before anything else."
)

def get_client():
    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY is not set. Add it to your environment before starting the server.")
    return genai.Client(api_key=api_key)

@app.get("/")
def home():
    return send_from_directory(BASE_DIR, "index.html")

@app.post("/api/chat")
def chat():
    try:
        payload = request.get_json(silent=True) or {}
        message = str(payload.get("message", "")).strip()
        history = payload.get("history", [])
        if not message:
            return jsonify({"error": "Message is required."}), 400
        if not isinstance(history, list):
            history = []

        transcript = []
        for item in history[-12:]:
            if isinstance(item, dict):
                role = "Assistant" if item.get("role") == "assistant" else "User"
                content = str(item.get("content", "")).strip()
                if content:
                    transcript.append(f"{role}: {content}")
        transcript.append(f"User: {message}")

        prompt = SYSTEM_PROMPT + "\n\nConversation:\n" + "\n".join(transcript) + "\nAssistant:"
        client = get_client()
        response = client.models.generate_content(
            model=os.environ.get("GEMINI_MODEL", "gemini-3.6-flash"),
            contents=prompt,
        )
        reply = (getattr(response, "text", None) or "").strip()
        if not reply:
            return jsonify({"error": "Gemini returned an empty response."}), 502
        return jsonify({"reply": reply})
    except Exception as exc:
        print("Gemini error:", repr(exc))
        return jsonify({"error": str(exc)}), 500

if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=True)
