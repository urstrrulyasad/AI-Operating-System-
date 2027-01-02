"""Explicit voice interruption grammar; ordinary speech never cancels a task."""
import re

_STOP = re.compile(
    r"^(?:please\s+)?(?:cancel|abort|stop)(?:\s+(?:the\s+)?(?:current|running|this|my)\s+(?:task|execution|command|operation|work)|\s+(?:the\s+)?(?:task|execution|command|operation)|\s+working)?"
    r"(?:\s*[,;]?\s*(?:and\s+then|and|then)\s+(.+))?$", re.I
)


def parse_interruption(text: str) -> tuple[bool, str]:
    command = text.strip().rstrip(".!?")
    match = _STOP.fullmatch(command)
    if not match:
        return False, command
    replacement = (match.group(1) or "").strip()
    replacement = re.sub(r"^(?:start|run)\s+(?:a\s+)?(?:new\s+)?(?:task|command)\s*[:,-]\s*", "", replacement, flags=re.I)
    return True, replacement


def task_response_json(response):
    """Return a JSON object, never propagate a proxy/HTML JSON decoding failure."""
    try:
        data = response.json()
    except (ValueError, UnicodeError):
        return None
    return data if isinstance(data, dict) else None


def cancel_acknowledged(response):
    data = task_response_json(response)
    return response.is_success and data is not None and data.get("ok") is True


def submission_result(response):
    """Validate acknowledgement; uncertain replies must not be silently retried."""
    data = task_response_json(response)
    if response.is_success:
        task_id = data.get("task_id") if data else None
        if isinstance(task_id, str) and re.fullmatch(r"[0-9a-f]{32}", task_id):
            return task_id, ""
        return None, "Vision could not confirm the submitted task. Check task activity before retrying."
    if response.status_code >= 500:
        return None, "Vision could not confirm the submitted task. Check task activity before retrying."
    detail = data.get("detail") if data else None
    if isinstance(detail, str) and detail.strip():
        return None, detail[:240]
    return None, f"Vision could not start the task (HTTP {response.status_code})."


_SUCCESSFUL_OUTCOMES = {"answered", "completed"}
_OTHER_OUTCOMES = {"failed", "partial", "pending", "unverified"}
_UNVERIFIED_RESULT = "Vision could not verify the task result. Check task activity before retrying."


def finished_task_result(response):
    """Return only a validated final speech result, never arbitrary payloads.

    Nonterminal/transport errors are left pending for the existing bounded
    poll loop. A malformed *finished* wrapper is not proof of success: end
    local tracking with fixed guidance rather than read raw data or retry.
    """
    data = task_response_json(response)
    if not response.is_success or not data or data.get("state") != "finished":
        return None
    result = data.get("result")
    if isinstance(result, dict):
        status = result.get("task_status")
        reply = result.get("reply")
        valid_reply = isinstance(reply, str) and bool(reply.strip()) and len(reply) <= 32768
        if status == "cancelled":
            # Stop must remain silent even if the cancelled reply is malformed.
            return {"ok": False, "task_status": "cancelled",
                    "reply": reply if valid_reply and result.get("ok") is False else "Task stopped."}
        if (isinstance(status, str) and status in (_SUCCESSFUL_OUTCOMES | _OTHER_OUTCOMES)
                and result.get("ok") is (status in _SUCCESSFUL_OUTCOMES) and valid_reply):
            # Only the final user-facing reply can enter TTS/diagnostics.
            return {"ok": result["ok"], "task_status": status, "reply": reply}
    return {"ok": False, "task_status": "failed", "reply": _UNVERIFIED_RESULT}
