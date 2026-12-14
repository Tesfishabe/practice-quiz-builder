"""Calls the private vLLM server through its OpenAI-compatible chat endpoint."""
import json
import logging
import os
import re
import time

import requests

log = logging.getLogger("quizbuilder.llm")

BASE_URL = os.environ.get("VLLM_BASE_URL", "http://vllm:8000/v1")
API_KEY = os.environ["VLLM_API_KEY"]
MODEL = os.environ.get("MODEL_NAME", "Qwen/Qwen2.5-0.5B-Instruct")
TIMEOUT = int(os.environ.get("VLLM_TIMEOUT_SECONDS", "300"))

SYSTEM_PROMPT = (
    "You are a teaching assistant who writes practice quizzes for data analytics and computing students. "
    "Use ONLY facts stated in the lesson the user gives you. Never invent facts."
)

USER_TEMPLATE = """Lesson:
\"\"\"
{lesson}
\"\"\"

Write {n} practice questions about this lesson. Use exactly this format for each one:

Q1. <question>
Answer: <short correct answer>
Supporting passage: "<one sentence copied word for word from the lesson>"

Write nothing before Q1 and nothing after the last question."""


class ModelError(Exception):
    pass


def generate_quiz(lesson: str, n: int, user_id: int) -> dict:
    payload = {
        "model": MODEL,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": USER_TEMPLATE.format(lesson=lesson, n=n)},
        ],
        "temperature": 0.3,
        "max_tokens": 110 * n + 60,
    }
    start = time.perf_counter()
    try:
        resp = requests.post(f"{BASE_URL}/chat/completions", json=payload,
                             headers={"Authorization": f"Bearer {API_KEY}"}, timeout=TIMEOUT)
        resp.raise_for_status()
    except requests.RequestException as exc:
        log.error("llm_call_failed %s", exc)
        raise ModelError("The model server did not answer. Try again in a minute.") from exc
    elapsed_ms = int((time.perf_counter() - start) * 1000)

    body = resp.json()
    usage = body.get("usage") or {}
    result = {
        "text": body["choices"][0]["message"]["content"].strip(),
        "model": body.get("model", MODEL),
        "elapsed_ms": elapsed_ms,
        "prompt_tokens": usage.get("prompt_tokens"),
        "completion_tokens": usage.get("completion_tokens"),
    }
    # One structured log line per model call: this is the request trace used in the README.
    log.info("llm_call %s", json.dumps({
        "user_id": user_id, "model": result["model"], "endpoint": f"{BASE_URL}/chat/completions",
        "questions_requested": n, "lesson_chars": len(lesson), "elapsed_ms": elapsed_ms,
        "prompt_tokens": result["prompt_tokens"], "completion_tokens": result["completion_tokens"],
        "tokens_per_second": round((result["completion_tokens"] or 0) / max(elapsed_ms / 1000, 1e-6), 2),
    }))
    return result


def _norm(s: str) -> str:
    """Lowercase, drop punctuation and collapse spaces, so a quote that ends in '.' still
    matches a lesson sentence that continues with ', while ...'."""
    s = re.sub(r"[^\w\s]", " ", s.lower())
    return re.sub(r"\s+", " ", s).strip()


def check_passages(quiz_text: str, lesson: str) -> list[dict]:
    """For each 'Supporting passage' the model wrote, check whether it really appears in the lesson.
    This is the review aid: the student sees which questions are grounded in their notes."""
    lesson_n = _norm(lesson)
    checks = []
    for m in re.finditer(r"Supporting passage:\s*(.+)", quiz_text):
        passage = _norm(m.group(1))
        checks.append({"passage": m.group(1).strip(), "found": bool(passage) and passage in lesson_n})
    return checks
