# Signing Guide (Ed25519 Manifest Signing)

Vision OS supports optional **Ed25519 cryptographic signing** of `/usr/share/vision/manifest.sha256` via `vision-sign`.

## Generate Maintainer Keypair (Offline — NEVER Commit!)
```bash
vision-sign keygen \
  --private-out ~/keys/vision-signing-private.pem \
  --public-out iso/model-pack/manifest.pub.pem
```

## Sign a Manifest
```bash
vision-sign sign /path/to/manifest.sha256 --private-key ~/keys/vision-signing-private.pem
```

## Verify a Manifest Signature
```bash
vision-sign verify manifest.sha256 --sig manifest.sha256.sig --public-key manifest.pub.pem
```

## Rules
- **NEVER** commit `vision-signing-private.pem` to Git or place it inside the ISO.
- Store production signing keys in a protected GitHub Environment with required reviewer approval — never expose signing secrets to pull requests.
- Unsigned development builds remain clearly marked `"signed": false` in `BUILD_INFO.json`.
