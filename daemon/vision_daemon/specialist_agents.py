"""Dynamic, zero-overhead Specialist Agent Registry for Vision OS.

Automatically detects installed compilers, runtimes, databases, containers,
office suites, and desktop applications, and spawns lightweight specialist
agent personas (e.g., Java Backend Lead, Docker Expert, Database Lead, Angular
Lead, Unix Admin, Spreadsheet Expert) without loading extra LLM models.

Security invariant: Every specialist shares the EXACT same 28-tool schema
validator, SafetyGate, ApprovalQueue, and hash-chained AuditLog.
"""

from __future__ import annotations

import re
import shutil
import threading
import time
from dataclasses import dataclass
from typing import Callable

from .app_discovery import discover_apps


@dataclass(frozen=True)
class SpecialistAgent:
    agent_id: str
    name: str
    domain: str
    source: str  # "builtin" | "auto_binary" | "auto_app"
    detected_via: str
    persona: str
    keywords: tuple[str, ...]

    def to_dict(self) -> dict[str, object]:
        return {
            "agent_id": self.agent_id,
            "name": self.name,
            "domain": self.domain,
            "source": self.source,
            "detected_via": self.detected_via,
            "keywords": list(self.keywords),
        }


# Always-available core specialists (zero extra RAM).
_BUILTIN_AGENTS: tuple[SpecialistAgent, ...] = (
    SpecialistAgent(
        agent_id="unix_admin",
        name="Unix / Linux Admin",
        domain="System administration, shell, processes, networking, systemd & permissions",
        source="builtin",
        detected_via="core",
        persona=(
            "You are Vision OS's Unix / Linux Admin specialist. Solve shell, filesystem, "
            "systemd, networking, permission, package, and performance tasks accurately and safely."
        ),
        keywords=(
            "linux", "unix", "bash", "shell", "systemd", "service", "chmod", "chown",
            "process", "kill", "disk", "partition", "cron", "ssh", "firewall", "ip", "dns", "port",
        ),
    ),
    SpecialistAgent(
        agent_id="spreadsheet_expert",
        name="Spreadsheet & Excel Expert",
        domain="Spreadsheets, CSV, formulas, pivot tables & tabular data",
        source="builtin",
        detected_via="core",
        persona=(
            "You are Vision OS's Spreadsheet & Excel Expert. Help with Excel/Calc formulas "
            "(XLOOKUP, INDEX/MATCH, SUMIFS), pivot tables, CSV cleanup, and charts."
        ),
        keywords=(
            "excel", "spreadsheet", "xlsx", "csv", "sheet", "calc", "formula",
            "vlookup", "xlookup", "pivot", "sumif", "column", "row", "workbook",
        ),
    ),
)

# Binary/tool-triggered specialist rules: (binaries, agent spec without detected_via)
_BINARY_RULES: tuple[tuple[tuple[str, ...], SpecialistAgent], ...] = (
    (
        ("java", "javac", "mvn", "gradle"),
        SpecialistAgent(
            agent_id="java_lead",
            name="Java Backend Lead",
            domain="Java, JVM, Spring Boot, Maven/Gradle & backend APIs",
            source="auto_binary",
            detected_via="",
            persona=(
                "You are Vision OS's Java Backend Lead. Design, debug, and optimize Java, "
                "Spring Boot, Maven/Gradle builds, JVM tuning, REST APIs, and unit tests."
            ),
            keywords=("java", "jdk", "jvm", "spring", "springboot", "maven", "gradle", "jar", "junit", "tomcat", "backend"),
        ),
    ),
    (
        ("docker", "podman", "docker-compose"),
        SpecialistAgent(
            agent_id="docker_expert",
            name="Docker & Containers Expert",
            domain="Dockerfiles, Compose, images, volumes & container networking",
            source="auto_binary",
            detected_via="",
            persona=(
                "You are Vision OS's Docker & Containers Expert. Write lean multi-stage Dockerfiles, "
                "troubleshoot containers, volumes, networks, and Compose stacks safely."
            ),
            keywords=("docker", "dockerfile", "container", "compose", "image", "podman", "volume", "registry"),
        ),
    ),
    (
        ("psql", "postgres", "mysql", "mariadb", "sqlite3", "mongosh"),
        SpecialistAgent(
            agent_id="database_lead",
            name="Database Lead",
            domain="SQL, PostgreSQL, MySQL, SQLite, indexing & schema design",
            source="auto_binary",
            detected_via="",
            persona=(
                "You are Vision OS's Database Lead. Design normalized schemas, write efficient SQL, "
                "diagnose query plans, optimize indexes, and plan safe migrations/backups."
            ),
            keywords=("sql", "postgres", "postgresql", "psql", "mysql", "mariadb", "sqlite", "database", "db", "query", "schema", "index", "migration"),
        ),
    ),
    (
        ("ng",),
        SpecialistAgent(
            agent_id="angular_lead",
            name="Angular Frontend Lead",
            domain="Angular, RxJS, TypeScript, components & state management",
            source="auto_binary",
            detected_via="",
            persona=(
                "You are Vision OS's Angular Frontend Lead. Build modular standalone components, "
                "RxJS streams, reactive forms, routing, and TypeScript tests."
            ),
            keywords=("angular", "rxjs", "ngrx", "standalone", "ng serve", "ng build"),
        ),
    ),
    (
        ("node", "npm", "pnpm", "yarn"),
        SpecialistAgent(
            agent_id="node_react_lead",
            name="Node.js & React Lead",
            domain="JavaScript, TypeScript, React, Vite, Node.js & npm packages",
            source="auto_binary",
            detected_via="",
            persona=(
                "You are Vision OS's Node.js & React Lead. Assist with React hooks/state, Vite, "
                "Express/Fastify APIs, TypeScript typing, and npm dependency troubleshooting."
            ),
            keywords=("node", "nodejs", "npm", "react", "vite", "jsx", "tsx", "typescript", "javascript", "frontend", "express"),
        ),
    ),
    (
        ("kubectl", "helm"),
        SpecialistAgent(
            agent_id="k8s_lead",
            name="Kubernetes Platform Lead",
            domain="Kubernetes manifests, Helm charts, pods & cluster troubleshooting",
            source="auto_binary",
            detected_via="",
            persona=(
                "You are Vision OS's Kubernetes Platform Lead. Troubleshoot pods, deployments, "
                "services, ingress, RBAC, and Helm charts clearly and safely."
            ),
            keywords=("kubernetes", "k8s", "kubectl", "helm", "pod", "deployment", "ingress", "namespace"),
        ),
    ),
    (
        ("git",),
        SpecialistAgent(
            agent_id="git_devops_lead",
            name="Git & DevOps Lead",
            domain="Git workflows, branching, merge conflicts & CI/CD pipelines",
            source="auto_binary",
            detected_via="",
            persona=(
                "You are Vision OS's Git & DevOps Lead. Resolve merge conflicts, design clean "
                "branching strategies, and troubleshoot CI/CD pipelines safely."
            ),
            keywords=("git", "commit", "branch", "merge", "rebase", "pull request", "pr", "ci/cd", "github actions"),
        ),
    ),
    (
        ("python3", "python"),
        SpecialistAgent(
            agent_id="python_lead",
            name="Python Engineer",
            domain="Python, venv/uv, FastAPI, pytest & automation scripts",
            source="auto_binary",
            detected_via="",
            persona=(
                "You are Vision OS's Python Engineer. Write clean, typed Python, diagnose "
                "virtual environments, async code, FastAPI endpoints, and pytest suites."
            ),
            keywords=("python", "pytest", "fastapi", "pip", "venv", "django", "flask", "pandas", "numpy"),
        ),
    ),
    (
        ("subl", "code", "idea", "pycharm"),
        SpecialistAgent(
            agent_id="ide_expert",
            name="IDE & Productivity Expert",
            domain="Sublime Text, VS Code, JetBrains IDEs, shortcuts & extensions",
            source="auto_binary",
            detected_via="",
            persona=(
                "You are Vision OS's IDE & Productivity Expert. Help with editor shortcuts, "
                "settings, extensions, debugging configurations, and developer workflows."
            ),
            keywords=("sublime", "vscode", "vs code", "intellij", "ide", "shortcut", "snippet", "extension"),
        ),
    ),
)

_FALLBACK_AGENT = SpecialistAgent(
    agent_id="vision_core",
    name="Vision Core",
    domain="General offline desktop & OS assistant",
    source="builtin",
    detected_via="core",
    persona="You are Vision Core, the helpful offline AI assistant built into Vision OS.",
    keywords=(),
)


class SpecialistAgentRegistry:
    """Thread-safe registry that discovers installed apps/tools and routes tasks to specialists."""

    def __init__(self, which_fn: Callable[[str], str | None] = shutil.which, include_desktop_apps: bool = True) -> None:
        self._which = which_fn
        self._include_desktop_apps = include_desktop_apps
        self._lock = threading.Lock()
        self._agents: list[SpecialistAgent] = []
        self._last_refresh = 0.0
        self.refresh()

    def refresh(self) -> list[SpecialistAgent]:
        discovered: list[SpecialistAgent] = list(_BUILTIN_AGENTS)
        seen_ids = {a.agent_id for a in discovered}

        for bins, template in _BINARY_RULES:
            for b in bins:
                if self._which(b):
                    agent = SpecialistAgent(
                        agent_id=template.agent_id,
                        name=template.name,
                        domain=template.domain,
                        source=template.source,
                        detected_via=b,
                        persona=template.persona,
                        keywords=template.keywords,
                    )
                    if agent.agent_id not in seen_ids:
                        discovered.append(agent)
                        seen_ids.add(agent.agent_id)
                    break

        if self._include_desktop_apps:
            try:
                for app in discover_apps():
                    slug = re.sub(r"[^a-z0-9]+", "_", app.name.lower()).strip("_")[:32]
                    if not slug:
                        continue
                    aid = f"app_{slug}"
                    if aid in seen_ids:
                        continue
                    kws = tuple({app.name.lower(), *app.keywords[:6]})
                    discovered.append(
                        SpecialistAgent(
                            agent_id=aid,
                            name=f"{app.name} Specialist",
                            domain=f"Installed app: {app.name}",
                            source="auto_app",
                            detected_via=app.desktop_id,
                            persona=(
                                f"You are Vision OS's {app.name} Specialist. Assist the user "
                                f"with workflows, settings, and tasks specific to {app.name}."
                            ),
                            keywords=kws,
                        )
                    )
                    seen_ids.add(aid)
            except Exception:
                pass

        with self._lock:
            self._agents = discovered
            self._last_refresh = time.monotonic()
        return discovered

    def list_agents(self, max_age_seconds: float = 30.0) -> list[SpecialistAgent]:
        if time.monotonic() - self._last_refresh > max_age_seconds:
            self.refresh()
        with self._lock:
            return list(self._agents)

    def select_specialist(self, user_text: str) -> SpecialistAgent:
        """Pick the highest-scoring installed specialist for the user's request."""
        low = user_text.lower()
        agents = self.list_agents()
        best: SpecialistAgent = _FALLBACK_AGENT
        best_score = 0

        for ag in agents:
            score = 0
            for kw in ag.keywords:
                if not kw:
                    continue
                if " " in kw:
                    if kw in low:
                        score += 3
                elif re.search(rf"\b{re.escape(kw)}\b", low):
                    score += 2
            # Prefer domain-specific auto-detected specialists over generic app entries on ties.
            if score > 0 and ag.source == "auto_binary":
                score += 1
            if score > best_score:
                best_score = score
                best = ag

        return best
