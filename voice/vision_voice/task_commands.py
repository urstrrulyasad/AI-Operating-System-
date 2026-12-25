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
