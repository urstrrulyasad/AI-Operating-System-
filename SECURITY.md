# Security Policy

## Reporting a Vulnerability
Please report suspected security vulnerabilities privately via GitHub Security Advisories on `urstrrulyasad/AI-Operating-System-` instead of opening a public issue. Include:
- Affected component (`vision-daemon`, `SafetyGate`, `vision-verify`, `vision-voice`, `hud`, `iso`)
- Minimal reproduction steps and impact assessment

## Scope & Known Limits
Vision OS enforces runtime immutability via read-only SquashFS, `root:root 0444`, SHA-256 verification, optional Ed25519 manifest signatures, and a 3-tier `SafetyGate`. Please review [docs/SECURITY_ARCHITECTURE.md](docs/SECURITY_ARCHITECTURE.md) before reporting expected design limits (such as physical offline disk rewrite without Secure Boot / `dm-verity`).
