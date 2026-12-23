"""Sealed configuration loader for Vision OS.

In production ISO mode, configuration is loaded strictly from the read-only
SquashFS path `/usr/share/vision/model.toml`. For local development/tests,
`VISION_CONFIG_PATH` may point to a local file.
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

SEALED_ROOT = Path("/usr/share/vision")
DEFAULT_CONFIG_PATH = SEALED_ROOT / "model.toml"


@dataclass(frozen=True)
class ModelConfig:
    id: str = "vision-default-qwen2.5-1.5b-q4_k_m"
    preset: str = "qwen2.5-1.5b"
    file: str = "/usr/share/vision/model/vision-llm.gguf"
    backend: str = "llama-server"
    host: str = "127.0.0.1"
    port: int = 8081
    chat_template: str = "chatml"
    context_size: int = 4096
    kv_cache_type: str = "q8_0"
    threads_reserve: int = 1
    gpu_layers: int = 0
    temperature: float = 0.2
    max_tokens: int = 384
    grammar_mode: str = "json_schema"
    stop_tokens: tuple[str, ...] = ("<|im_end|>", "<|endoftext|>")

    @property
    def base_url(self) -> str:
        return f"http://{self.host}:{self.port}"


@dataclass(frozen=True)
class VoiceConfig:
    enabled: bool = True
    wake_word: str = "hey vision"
    stt_model: str = "/usr/share/vision/voice/ggml-tiny.en.bin"
    tts_voice: str = "/usr/share/vision/voice/en_GB-alan-medium.onnx"
    tts_fallback: str = "espeak-ng"
    sample_rate: int = 16000
    vad_aggressiveness: int = 2
    push_to_talk_key: str = "Super+Space"
    barge_in: bool = True


@dataclass(frozen=True)
class HudConfig:
    theme: str = "vision-crimson"
    daemon_host: str = "127.0.0.1"
    daemon_port: int = 8765


@dataclass(frozen=True)
class PolicyConfig:
    file: str = "/usr/share/vision/policy.toml"
    confirm_timeout_seconds: int = 60
    max_agent_steps: int = 5


@dataclass(frozen=True)
class IntegrityConfig:
    manifest_file: str = "/usr/share/vision/manifest.sha256"
    enforce: bool = True


@dataclass(frozen=True)
class VisionConfig:
    model: ModelConfig = field(default_factory=ModelConfig)
    voice: VoiceConfig = field(default_factory=VoiceConfig)
    hud: HudConfig = field(default_factory=HudConfig)
    policy: PolicyConfig = field(default_factory=PolicyConfig)
    integrity: IntegrityConfig = field(default_factory=IntegrityConfig)
    source_path: Path = DEFAULT_CONFIG_PATH
    prompt_path: Path = SEALED_ROOT / "prompts" / "system.md"
    schema_path: Path = SEALED_ROOT / "schemas" / "tool_call.schema.json"
    gbnf_path: Path = SEALED_ROOT / "schemas" / "tool_call.gbnf"
    data_dir: Path = Path("/var/lib/vision")
    hud_dist_dir: Path = SEALED_ROOT / "hud"


def _repo_root_fallback() -> Path:
    return Path(__file__).resolve().parents[2]


def load_config(config_path: str | Path | None = None) -> VisionConfig:
    """Load sealed Vision OS configuration (frozen, read-only dataclass)."""
    env_path = os.environ.get("VISION_CONFIG_PATH")
    resolved = Path(config_path or env_path or DEFAULT_CONFIG_PATH)

    raw: dict = {}
    if resolved.exists():
        with resolved.open("rb") as fh:
            raw = tomllib.load(fh)
    else:
        repo_cfg = _repo_root_fallback() / "iso" / "model-pack" / "model.toml"
        if repo_cfg.exists():
            resolved = repo_cfg
            with repo_cfg.open("rb") as fh:
                raw = tomllib.load(fh)

    m = raw.get("model", {})
    v = raw.get("voice", {})
    h = raw.get("hud", {})
    p = raw.get("policy", {})
    i = raw.get("integrity", {})

    repo = _repo_root_fallback()
    sealed_present = SEALED_ROOT.exists() and Path(p.get("file", "")).exists()

    policy_file = p.get("file", str(SEALED_ROOT / "policy.toml"))
    if not Path(policy_file).exists() and (repo / "config" / "policy.toml").exists():
        policy_file = str(repo / "config" / "policy.toml")

    prompt_path = (
        SEALED_ROOT / "prompts" / "system.md"
        if sealed_present
        else repo / "llm" / "prompts" / "system.md"
    )
    schema_path = (
        SEALED_ROOT / "schemas" / "tool_call.schema.json"
        if sealed_present
        else repo / "llm" / "schemas" / "tool_call.schema.json"
    )
    gbnf_path = (
        SEALED_ROOT / "schemas" / "tool_call.gbnf"
        if sealed_present
        else repo / "llm" / "schemas" / "tool_call.gbnf"
    )
    hud_dist = (
        SEALED_ROOT / "hud"
        if (SEALED_ROOT / "hud" / "index.html").exists()
        else repo / "hud" / "dist"
    )

    data_dir = Path(
        os.environ.get(
            "VISION_DATA_DIR",
            "/var/lib/vision" if os.name != "nt" and Path("/var/lib/vision").exists() else str(Path.home() / ".vision"),
        )
    )

    enforce_env = os.environ.get("VISION_INTEGRITY_ENFORCE")
    enforce = i.get("enforce", True) if enforce_env is None else enforce_env.lower() not in {"0", "false", "no"}

    return VisionConfig(
        model=ModelConfig(
            id=m.get("id", ModelConfig.id),
            preset=m.get("preset", ModelConfig.preset),
            file=m.get("file", ModelConfig.file),
            backend=m.get("backend", ModelConfig.backend),
            host=os.environ.get("VISION_LLM_HOST", m.get("host", ModelConfig.host)),
            port=int(os.environ.get("VISION_LLM_PORT", m.get("port", ModelConfig.port))),
            chat_template=m.get("chat_template", ModelConfig.chat_template),
            context_size=int(m.get("context_size", ModelConfig.context_size)),
            kv_cache_type=m.get("kv_cache_type", ModelConfig.kv_cache_type),
            threads_reserve=int(m.get("threads_reserve", ModelConfig.threads_reserve)),
            gpu_layers=int(m.get("gpu_layers", ModelConfig.gpu_layers)),
            temperature=float(m.get("temperature", ModelConfig.temperature)),
            max_tokens=int(m.get("max_tokens", ModelConfig.max_tokens)),
            grammar_mode=m.get("grammar_mode", ModelConfig.grammar_mode),
            stop_tokens=tuple(m.get("stop_tokens", list(ModelConfig.stop_tokens))),
        ),
        voice=VoiceConfig(
            enabled=bool(v.get("enabled", VoiceConfig.enabled)),
            wake_word=v.get("wake_word", VoiceConfig.wake_word),
            stt_model=v.get("stt_model", VoiceConfig.stt_model),
            tts_voice=v.get("tts_voice", VoiceConfig.tts_voice),
            tts_fallback=v.get("tts_fallback", VoiceConfig.tts_fallback),
            sample_rate=int(v.get("sample_rate", VoiceConfig.sample_rate)),
            vad_aggressiveness=int(v.get("vad_aggressiveness", VoiceConfig.vad_aggressiveness)),
            push_to_talk_key=v.get("push_to_talk_key", VoiceConfig.push_to_talk_key),
            barge_in=bool(v.get("barge_in", VoiceConfig.barge_in)),
        ),
        hud=HudConfig(
            theme=h.get("theme", HudConfig.theme),
            daemon_host=os.environ.get("VISION_DAEMON_HOST", h.get("daemon_host", HudConfig.daemon_host)),
            daemon_port=int(os.environ.get("VISION_DAEMON_PORT", h.get("daemon_port", HudConfig.daemon_port))),
        ),
        policy=PolicyConfig(
            file=os.environ.get("VISION_POLICY_PATH", policy_file),
            confirm_timeout_seconds=int(p.get("confirm_timeout_seconds", PolicyConfig.confirm_timeout_seconds)),
            max_agent_steps=int(p.get("max_agent_steps", PolicyConfig.max_agent_steps)),
        ),
        integrity=IntegrityConfig(
            manifest_file=os.environ.get("VISION_MANIFEST_PATH", i.get("manifest_file", IntegrityConfig.manifest_file)),
            enforce=enforce,
        ),
        source_path=resolved,
        prompt_path=prompt_path,
        schema_path=schema_path,
        gbnf_path=gbnf_path,
        data_dir=data_dir,
        hud_dist_dir=hud_dist,
    )
