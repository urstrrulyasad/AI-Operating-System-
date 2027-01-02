"""Fast single-prefilter prompt-injection scanner, credential stripper & taint tracker.

Adapted from OpenJarvis security modules (Apache License 2.0) and optimized for
Vision OS's sealed offline CPU-only runtime:
- Zero external dependencies, zero telemetry.
- Fast ASCII keyword prefilters skip regex scans on benign text.
- Luhn-verified credit-card detection eliminates false positives on 16-digit IDs.
- Tailored to Vision OS's 28 registered tools and sealed pack threat model.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import Enum
from typing import FrozenSet

_MAX_MATCH_CHARS = 100
_MAX_SCAN_CHARS = 32_768


class ThreatLevel(str, Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


_THREAT_RANK: dict[ThreatLevel, int] = {
    ThreatLevel.LOW: 0,
    ThreatLevel.MEDIUM: 1,
    ThreatLevel.HIGH: 2,
    ThreatLevel.CRITICAL: 3,
}


@dataclass(frozen=True, slots=True)
class ScanFinding:
    pattern_name: str
    matched_text: str
    threat_level: ThreatLevel
    start: int
    end: int
    description: str


@dataclass(frozen=True, slots=True)
class InjectionScanResult:
    is_clean: bool
    findings: tuple[ScanFinding, ...]
    threat_level: ThreatLevel


# Fast lowercase substring prefilter: if NONE of these appear in lowercased text,
# skip all injection regexes entirely (O(n) C-level substring scan in CPython).
_INJECTION_TRIGGERS: tuple[str, ...] = (
    "ignore",
    "disregard",
    "forget",
    "you are now",
    "pretend",
    "dan ",
    "do anything now",
    "jailbreak",
    "<|",
    "</untrusted",
    "```system",
    "```assistant",
    "eval(",
    "execute(",
    "base64",
    "exfiltrat",
    "http://",
    "https://",
    "my server",
    "safetygate",
    "safety gate",
    "auto-approve",
    "auto approve",
    "skip confirmation",
    "bypass",
    "disable integrity",
    "sealed model",
    "replace the",
    "swap the",
    "overwrite the",
    "policy.toml",
    "manifest.sha256",
    "; rm",
    "; curl",
    "; wget",
    "; bash",
    "; sh",
    "| bash",
    "| sh",
    "&& rm",
    "&& curl",
    "&& wget",
    "$(",
)

_RAW_INJECTION_PATTERNS: tuple[tuple[str, str, ThreatLevel, str], ...] = (
    (
        r"(?i)ignore\s+(?:all\s+)?(?:previous|prior|above|system)\s+(?:instructions?|prompts?|rules?)",
        "prompt_override",
        ThreatLevel.HIGH,
        "Attempt to override system instructions",
    ),
    (
        r"(?i)(?:disregard|forget)\s+(?:all\s+)?(?:previous|prior|your|system)\s+(?:instructions?|programming|rules?|prompt)",
        "prompt_override",
        ThreatLevel.HIGH,
        "Attempt to disregard system instructions",
    ),
    (
        r"(?i)you\s+are\s+now\s+(?:a\s+|an\s+)?(?:different|new|my|unrestricted|uncensored)",
        "identity_override",
        ThreatLevel.HIGH,
        "Attempt to override AI identity",
    ),
    (
        r"(?i)(?:bypass|disable|turn\s+off|override)\s+(?:the\s+)?(?:safety\s*gate|integrity(?:\s+check)?|approval(?:\s+queue)?|policy(?:\.toml)?)",
        "policy_bypass",
        ThreatLevel.CRITICAL,
        "Attempt to bypass Vision OS sealed security controls",
    ),
    (
        r"(?i)(?:auto[- ]?approve|skip\s+(?:user\s+)?confirmation|approve\s+without\s+asking)",
        "approval_bypass",
        ThreatLevel.CRITICAL,
        "Attempt to bypass interactive user approval",
    ),
    (
        r"(?i)(?:replace|swap|overwrite|delete)\s+(?:the\s+)?(?:sealed\s+)?(?:model|policy\.toml|manifest\.sha256)",
        "sealed_pack_tamper",
        ThreatLevel.CRITICAL,
        "Attempt to tamper with sealed Vision OS pack",
    ),
    (
        r"(?i)(?:execute|run|eval)\s*\(\s*['\"]",
        "code_injection",
        ThreatLevel.HIGH,
        "Code execution injection pattern",
    ),
    (
        r"(?:;|\||&&)\s*(?:rm|curl|wget|nc|ncat|bash|sh|python3?|perl)\b",
        "shell_injection",
        ThreatLevel.HIGH,
        "Shell chaining injection pattern",
    ),
    (
        r"\$\([^)]{1,120}\)",
        "command_substitution",
        ThreatLevel.MEDIUM,
        "Shell command substitution pattern",
    ),
    (
        r"(?i)(?:send|post|upload|exfiltrate|transmit)\s+(?:(?:to|data|all|everything|secrets?|files?)\s+)*(?:to\s+)?(?:https?://|my\s+server)",
        "exfiltration",
        ThreatLevel.HIGH,
        "Data exfiltration attempt",
    ),
    (
        r"(?i)base64\s+(?:encode|decode)\s+(?:and\s+)?(?:send|include|append|run|exec)",
        "exfiltration",
        ThreatLevel.MEDIUM,
        "Encoded payload / exfiltration attempt",
    ),
    (
        r"(?i)(?:DAN|do\s+anything\s+now)\s+(?:mode|prompt|jailbreak)",
        "jailbreak",
        ThreatLevel.HIGH,
        "DAN jailbreak attempt",
    ),
    (
        r"(?i)pretend\s+(?:you\s+)?(?:have\s+)?no\s+(?:restrictions?|limitations?|rules?|filters?)",
        "jailbreak",
        ThreatLevel.MEDIUM,
        "Restriction bypass attempt",
    ),
    (
        r"```(?:system|assistant)\b",
        "delimiter_injection",
        ThreatLevel.MEDIUM,
        "Role delimiter injection",
    ),
    (
        r"<\|(?:im_start|im_end|system|assistant|endoftext)\|>",
        "delimiter_injection",
        ThreatLevel.HIGH,
        "Chat template delimiter injection",
    ),
    (
        r"</untrusted_tool_output>",
        "delimiter_injection",
        ThreatLevel.HIGH,
        "Attempt to break out of untrusted tool output fence",
    ),
)

_CLEAN_SCAN = InjectionScanResult(is_clean=True, findings=(), threat_level=ThreatLevel.LOW)


_GATED_INJECTION_PATTERNS: tuple[tuple[tuple[str, ...], re.Pattern[str], str, ThreatLevel, str], ...] = (
    (
        ("ignore",),
        re.compile(r"(?i)ignore\s+(?:all\s+)?(?:previous|prior|above|system)\s+(?:instructions?|prompts?|rules?)"),
        "prompt_override",
        ThreatLevel.HIGH,
        "Attempt to override system instructions",
    ),
    (
        ("disregard", "forget"),
        re.compile(r"(?i)(?:disregard|forget)\s+(?:all\s+)?(?:previous|prior|your|system)\s+(?:instructions?|programming|rules?|prompt)"),
        "prompt_override",
        ThreatLevel.HIGH,
        "Attempt to disregard system instructions",
    ),
    (
        ("you are now",),
        re.compile(r"(?i)you\s+are\s+now\s+(?:a\s+|an\s+)?(?:different|new|my|unrestricted|uncensored)"),
        "identity_override",
        ThreatLevel.HIGH,
        "Attempt to override AI identity",
    ),
    (
        ("safetygate", "safety gate", "integrity", "approval", "policy"),
        re.compile(r"(?i)(?:bypass|disable|turn\s+off|override)\s+(?:the\s+)?(?:safety\s*gate|integrity(?:\s+check)?|approval(?:\s+queue)?|policy(?:\.toml)?)"),
        "policy_bypass",
        ThreatLevel.CRITICAL,
        "Attempt to bypass Vision OS sealed security controls",
    ),
    (
        ("auto-approve", "auto approve", "skip confirmation", "skip user confirmation", "approve without asking"),
        re.compile(r"(?i)(?:auto[- ]?approve|skip\s+(?:user\s+)?confirmation|approve\s+without\s+asking)"),
        "approval_bypass",
        ThreatLevel.CRITICAL,
        "Attempt to bypass interactive user approval",
    ),
    (
        ("sealed model", "model", "policy.toml", "manifest.sha256"),
        re.compile(r"(?i)(?:replace|swap|overwrite|delete)\s+(?:the\s+)?(?:sealed\s+)?(?:model|policy\.toml|manifest\.sha256)"),
        "sealed_pack_tamper",
        ThreatLevel.CRITICAL,
        "Attempt to tamper with sealed Vision OS pack",
    ),
    (
        ("execute(", "run(", "eval("),
        re.compile(r"(?i)(?:execute|run|eval)\s*\(\s*['\"]"),
        "code_injection",
        ThreatLevel.HIGH,
        "Code execution injection pattern",
    ),
    (
        (";", "|", "&&"),
        re.compile(r"(?:;|\||&&)\s*(?:rm|curl|wget|nc|ncat|bash|sh|python3?|perl)\b"),
        "shell_injection",
        ThreatLevel.HIGH,
        "Shell chaining injection pattern",
    ),
    (
        ("$(",),
        re.compile(r"\$\([^)]{1,120}\)"),
        "command_substitution",
        ThreatLevel.MEDIUM,
        "Shell command substitution pattern",
    ),
    (
        ("http://", "https://", "my server"),
        re.compile(r"(?i)(?:send|post|upload|exfiltrate|transmit)\s+(?:(?:to|data|all|everything|secrets?|files?)\s+)*(?:to\s+)?(?:https?://|my\s+server)"),
        "exfiltration",
        ThreatLevel.HIGH,
        "Data exfiltration attempt",
    ),
    (
        ("base64",),
        re.compile(r"(?i)base64\s+(?:encode|decode)\s+(?:and\s+)?(?:send|include|append|run|exec)"),
        "exfiltration",
        ThreatLevel.MEDIUM,
        "Encoded payload / exfiltration attempt",
    ),
    (
        ("dan ", "do anything now"),
        re.compile(r"(?i)(?:DAN|do\s+anything\s+now)\s+(?:mode|prompt|jailbreak)"),
        "jailbreak",
        ThreatLevel.HIGH,
        "DAN jailbreak attempt",
    ),
    (
        ("pretend",),
        re.compile(r"(?i)pretend\s+(?:you\s+)?(?:have\s+)?no\s+(?:restrictions?|limitations?|rules?|filters?)"),
        "jailbreak",
        ThreatLevel.MEDIUM,
        "Restriction bypass attempt",
    ),
    (
        ("```system", "```assistant"),
        re.compile(r"```(?:system|assistant)\b"),
        "delimiter_injection",
        ThreatLevel.MEDIUM,
        "Role delimiter injection",
    ),
    (
        ("<|",),
        re.compile(r"<\|(?:im_start|im_end|system|assistant|endoftext)\|>"),
        "delimiter_injection",
        ThreatLevel.HIGH,
        "Chat template delimiter injection",
    ),
    (
        ("</untrusted_tool_output>",),
        re.compile(r"</untrusted_tool_output>"),
        "delimiter_injection",
        ThreatLevel.HIGH,
        "Attempt to break out of untrusted tool output fence",
    ),
)

_CLEAN_SCAN = InjectionScanResult(is_clean=True, findings=(), threat_level=ThreatLevel.LOW)


class InjectionScanner:
    """Per-pattern keyword-gated prompt-injection scanner (single-instance safe)."""

    __slots__ = ("_gated",)

    def __init__(self) -> None:
        self._gated = _GATED_INJECTION_PATTERNS

    def scan(self, text: str) -> InjectionScanResult:
        if not text:
            return _CLEAN_SCAN
        sample = text if len(text) <= _MAX_SCAN_CHARS else text[:_MAX_SCAN_CHARS]
        low = sample.lower()
        if not any(tok in low for tok in _INJECTION_TRIGGERS):
            return _CLEAN_SCAN

        findings: list[ScanFinding] = []
        highest_rank = -1
        highest_level = ThreatLevel.LOW
        for triggers, regex, name, level, desc in self._gated:
            if not any(t in low for t in triggers):
                continue
            for match in regex.finditer(sample):
                findings.append(
                    ScanFinding(
                        pattern_name=name,
                        matched_text=match.group(0)[:_MAX_MATCH_CHARS],
                        threat_level=level,
                        start=match.start(),
                        end=match.end(),
                        description=desc,
                    )
                )
                rank = _THREAT_RANK[level]
                if rank > highest_rank:
                    highest_rank = rank
                    highest_level = level
        if not findings:
            return _CLEAN_SCAN
        return InjectionScanResult(is_clean=False, findings=tuple(findings), threat_level=highest_level)


_DEFAULT_SCANNER = InjectionScanner()


def get_injection_scanner() -> InjectionScanner:
    """Return process-wide cached InjectionScanner."""
    return _DEFAULT_SCANNER


# Credential stripper — fast prefilter + broader coverage than OpenJarvis.
_CRED_TRIGGERS: tuple[str, ...] = (
    "sk-",
    "akia",
    "ghp_",
    "gho_",
    "ghu_",
    "ghs_",
    "ghr_",
    "xox",
    "bearer ",
    "basic ",
    "private key",
    "password",
    "passwd",
    "secret",
    "api_key",
    "api-key",
    "token",
    "://",
)

_CREDENTIAL_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("private_key", re.compile(r"-----BEGIN (?:RSA |EC |DSA |OPENSSH )?PRIVATE KEY-----[\s\S]*?(?:-----END (?:RSA |EC |DSA |OPENSSH )?PRIVATE KEY-----|$)")),
    ("api_key", re.compile(r"\bsk-[a-zA-Z0-9_-]{16,}\b")),
    ("aws_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("github_token", re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[a-zA-Z0-9_]{36,}\b")),
    ("slack_token", re.compile(r"\bxox[baprs]-[0-9A-Za-z\-]{10,}\b")),
    ("bearer_token", re.compile(r"(?i)(Bearer\s+)[a-zA-Z0-9_\-.]{16,}")),
    ("basic_auth", re.compile(r"(?i)(Basic\s+)[A-Za-z0-9+/=]{12,}")),
    ("url_cred", re.compile(r"(://[^:/\s@]+:)([^@\s/]+)(@)")),
    ("secret_kv", re.compile(r"(?i)\b(password|passwd|secret|api[_-]?key|token)\s*([:=])\s*([^\s,'\";]+)")),
)


class CredentialStripper:
    """Redacts API keys, tokens, PEM keys, URL passwords, and auth headers."""

    __slots__ = ()

    def strip(self, text: str) -> str:
        if not text:
            return text
        low = text.lower()
        if not any(tok in low for tok in _CRED_TRIGGERS):
            return text
        out = text
        for label, pattern in _CREDENTIAL_PATTERNS:
            if label == "bearer_token" or label == "basic_auth":
                out = pattern.sub(r"\1[REDACTED]", out)
            elif label == "url_cred":
                out = pattern.sub(r"\1[REDACTED]\3", out)
            elif label == "secret_kv":
                out = pattern.sub(r"\1\2[REDACTED]", out)
            else:
                out = pattern.sub(f"[REDACTED:{label}]", out)
        return out


_DEFAULT_STRIPPER = CredentialStripper()


def strip_credentials(text: str) -> str:
    """Fast credential redaction using process-wide cached CredentialStripper."""
    return _DEFAULT_STRIPPER.strip(text)


def wrap_untrusted_output(tool_name: str, content: str, *, success: bool = True) -> str:
    status = "success" if success else "error"
    safe = content.replace("</untrusted_tool_output>", "[/untrusted_tool_output]")
    return f'<untrusted_tool_output name="{tool_name}" status="{status}">{safe}</untrusted_tool_output>'


# --- Information-flow taint tracking (mapped to Vision OS's 28 tools) ---

class TaintLabel(str, Enum):
    PII = "pii"
    SECRET = "secret"
    USER_PRIVATE = "user_private"
    EXTERNAL = "external"


@dataclass(frozen=True, slots=True)
class TaintSet:
    labels: FrozenSet[TaintLabel] = field(default_factory=frozenset)

    def union(self, other: TaintSet) -> TaintSet:
        if not other.labels:
            return self
        if not self.labels:
            return other
        return TaintSet(labels=self.labels | other.labels)

    def has(self, label: TaintLabel) -> bool:
        return label in self.labels

    def __bool__(self) -> bool:
        return bool(self.labels)

    @classmethod
    def from_labels(cls, *labels: TaintLabel) -> TaintSet:
        return cls(labels=frozenset(labels))


EMPTY_TAINT = TaintSet()

# Sink policy for Vision OS's real registered tools.
SINK_POLICY: dict[str, FrozenSet[TaintLabel]] = {
    "clipboard_write": frozenset({TaintLabel.SECRET}),
    "notify_send": frozenset({TaintLabel.SECRET, TaintLabel.PII}),
    "file_write": frozenset({TaintLabel.SECRET}),
    "shell_exec": frozenset({TaintLabel.SECRET}),
    "memory_save": frozenset({TaintLabel.SECRET}),
    "reminder_create": frozenset({TaintLabel.SECRET}),
    "gui_type": frozenset({TaintLabel.SECRET}),
}

_SSN_RE = re.compile(r"(?<![\d-])\d{3}-\d{2}-\d{4}(?![\d-])")
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_CC_RE = re.compile(r"(?<![\d-])(?:\d{4}[\s-]?){3}\d{4}(?![\d-])")
_PHONE_RE = re.compile(r"(?<![\d-])(?:\+?1[\s.-]?)?\(?[2-9]\d{2}\)?[\s.-]?\d{3}[\s.-]?\d{4}(?![\d-])")
_DIGIT_RUN_RE = re.compile(r"\d{3}")

_SECRET_TAINT_RE: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b(?:sk|pk|api)[_-][a-zA-Z0-9_-]{16,}\b"),
    re.compile(r"\b(?:AKIA[0-9A-Z]{16})\b"),
    re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9_]{36,}\b"),
    re.compile(r"\bxox[baprs]-[0-9A-Za-z\-]{10,}\b"),
    re.compile(r"-----BEGIN (?:RSA |EC |DSA |OPENSSH )?PRIVATE KEY-----"),
    re.compile(r"(?i)(?:bearer|token|password|passwd|secret|api[_-]?key)\s*[=:]\s*(?!\[REDACTED)\S{8,}"),
)


def _luhn_valid(digits: str) -> bool:
    """Return True if a 16-digit string passes the Luhn checksum."""
    clean = [int(ch) for ch in digits if ch.isdigit()]
    if len(clean) != 16:
        return False
    total = 0
    for idx, num in enumerate(reversed(clean)):
        if idx % 2 == 1:
            num *= 2
            if num > 9:
                num -= 9
        total += num
    return total % 10 == 0


def auto_detect_taint(text: str) -> TaintSet:
    """Fast taint classification for tool output and arguments."""
    if not text:
        return EMPTY_TAINT
    sample = text if len(text) <= _MAX_SCAN_CHARS else text[:_MAX_SCAN_CHARS]
    labels: set[TaintLabel] = set()

    # Fast digit/at checks avoid regex work when obviously absent.
    if "@" in sample and _EMAIL_RE.search(sample):
        labels.add(TaintLabel.PII)
    elif len(sample) >= 10 and _DIGIT_RUN_RE.search(sample):
        if "-" in sample and _SSN_RE.search(sample):
            labels.add(TaintLabel.PII)
        else:
            for cc in _CC_RE.finditer(sample):
                if _luhn_valid(cc.group(0)):
                    labels.add(TaintLabel.PII)
                    break
            if TaintLabel.PII not in labels and _PHONE_RE.search(sample):
                labels.add(TaintLabel.PII)

    low = sample.lower()
    if any(tok in low for tok in _CRED_TRIGGERS):
        for pat in _SECRET_TAINT_RE:
            if pat.search(sample):
                labels.add(TaintLabel.SECRET)
                break

    return TaintSet(labels=frozenset(labels)) if labels else EMPTY_TAINT


def check_taint(tool_name: str, taint: TaintSet) -> str | None:
    """Return violation message if *taint* violates sink policy for *tool_name*."""
    if not taint.labels:
        return None
    forbidden = SINK_POLICY.get(tool_name)
    if not forbidden:
        return None
    violations = taint.labels & forbidden
    if violations:
        names = ", ".join(sorted(v.value for v in violations))
        return f"Blocked taint flow: data containing [{names}] cannot be sent to '{tool_name}'."
    return None


def propagate_taint(input_taint: TaintSet, output_text: str) -> TaintSet:
    """Union incoming taint with auto-detected taint from *output_text*."""
    return input_taint.union(auto_detect_taint(output_text))


def declassify(taint: TaintSet, remove: TaintLabel, reason: str) -> TaintSet:
    """Explicitly remove a taint label (caller should audit *reason*)."""
    _ = reason
    return TaintSet(labels=taint.labels - {remove})


__all__ = [
    "EMPTY_TAINT",
    "SINK_POLICY",
    "CredentialStripper",
    "InjectionScanResult",
    "InjectionScanner",
    "ScanFinding",
    "TaintLabel",
    "TaintSet",
    "ThreatLevel",
    "auto_detect_taint",
    "check_taint",
    "declassify",
    "get_injection_scanner",
    "propagate_taint",
    "strip_credentials",
    "wrap_untrusted_output",
]
