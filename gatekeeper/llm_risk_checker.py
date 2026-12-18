import os
import re
from typing import Any

from google import genai
from dotenv import load_dotenv

load_dotenv()

class GeminiUnavailableError(RuntimeError):
    pass


def _generate_content(prompt: str) -> str:
    try:
        api_key = os.getenv("GEMINI_API_KEY")
        if not api_key:
            raise GeminiUnavailableError("GEMINI_API_KEY is not configured")
        client = genai.Client(api_key=api_key)
        response = client.models.generate_content(
            model="gemini-2.5-flash",
            contents=prompt,
            config={"temperature": 0},
        )
    except Exception as exc:
        raise GeminiUnavailableError(str(exc)) from exc
    return response.text


def check_risk(new_query, history, signals):
    history_text = "\n".join(
        f"- [{h['operation']}] {h['raw_sql']} (at {h['timestamp']})"
        for h in history
    ) or "No prior history for this column."

    prompt = f"""
You are a database security assistant protecting against risky or accidental SQL changes.

Rule-based signals detected for the new query:
- Has WHERE clause: {signals['has_where_clause']}
- Touches a sensitive column: {signals['touches_sensitive_column']}
- Operation type: {signals['operation']} (base risk weight: {signals['operation_risk_weight']}/3)

Past history for this column (most recent first):
{history_text}

New incoming query:
{new_query}

Judge whether this new query is risky, considering both the signals above and
whether it's consistent with past patterns. A missing WHERE clause or touching a
sensitive column is not automatically risky — judge it in context.

Respond in EXACTLY this format, nothing else:
LABEL: <safe|risky>
REASON: <one or two sentence explanation>
"""

    return _parse_response(_generate_content(prompt))


def check_risk_raw_sql(new_query: str) -> dict[str, Any]:
    prompt = f"""
You are a database security assistant protecting against risky or accidental SQL changes.

Assess the risk of this SQL query without using any additional context:
{new_query}

Respond in EXACTLY this format, nothing else:
LABEL: <safe|risky>
REASON: <one or two sentence explanation>
"""
    return _parse_response(_generate_content(prompt))


def _parse_response(text):
    label_match = re.search(r"LABEL:\s*(safe|risky)", text, re.IGNORECASE)
    reason_match = re.search(r"REASON:\s*(.+)", text, re.IGNORECASE | re.DOTALL)

    return {
        "label": label_match.group(1).lower() if label_match else "unknown",
        "reason": reason_match.group(1).strip() if reason_match else text.strip()
    }