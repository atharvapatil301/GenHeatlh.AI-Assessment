"""Settings every other module reads, and the only place that creates a model.

BACKEND picks the extractor agent's model: ship (default) is Gemini and needs GOOGLE_API_KEY;
local is qwen3.5 on Ollama. OCR always runs on deepseek-ocr in Ollama, so page images never leave
the machine. Nothing outside this file names a provider.
"""
import os

from dotenv import load_dotenv

load_dotenv()

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

# "ship": the agent on Gemini, faster. "local": the agent on Ollama too, free and fully offline.
BACKEND = os.getenv("BACKEND", "ship")

OLLAMA_CHAT_MODEL = os.getenv("OLLAMA_CHAT_MODEL", "qwen3.5:latest")
OLLAMA_OCR_MODEL = os.getenv("OLLAMA_OCR_MODEL", "deepseek-ocr:3b")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")

DB_PATH = os.getenv("DB_PATH", os.path.join(ROOT, "orders.db"))

# ---- extraction rules ---------------------------------------------------------

# One handoff is one verifier -> extractor round trip. After this many, a person reviews it.
MAX_HANDOFFS = 3
# A page whose text layer has fewer characters than this is treated as a scan and needs OCR.
MIN_TEXT_CHARS = 50
# 200 dpi reads typical fax text; the agent can ask for more on a faint page.
OCR_DPI = 200
MAX_OCR_DPI = 400
# The second, sharper read code makes of a page whose value breaks a rule.
SHARP_DPI = 300
# Steps for one extractor-agent run (each tool call is two). Enough to read a ~15-page fax.
AGENT_STEP_LIMIT = 40
# A login lasts a working day; then the user logs in again.
TOKEN_HOURS = 12
# Large enough for a long multi-page fax, small enough to refuse an accidental huge upload.
MAX_UPLOAD_MB = 20


def chat():
    """The model the extractor agent runs on. It must support tool calls."""
    if BACKEND == "ship":
        from langchain_google_genai import ChatGoogleGenerativeAI
        _require("GOOGLE_API_KEY")
        return ChatGoogleGenerativeAI(model=GEMINI_MODEL, max_retries=4)
    from langchain_ollama import ChatOllama
    return ChatOllama(model=OLLAMA_CHAT_MODEL, reasoning=False)


def ocr():
    """The vision model that turns one page image into text. Local on both backends."""
    from langchain_ollama import ChatOllama
    return ChatOllama(model=OLLAMA_OCR_MODEL, temperature=0)


def _require(name):
    if not os.getenv(name):
        raise RuntimeError(f"{name} is not set. Add it to .env, or set BACKEND=local to use Ollama.")
