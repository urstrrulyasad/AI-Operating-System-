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


def finished_task_result(response):
    """Ignore malformed or incomplete poll responses and suppress stale cancel TTS."""
    data = task_response_json(response)
    if not response.is_success or not data or data.get("state") != "finished":
        return None
    result = data.get("result")
    if not isinstance(result, dict):
        return None
    return result
