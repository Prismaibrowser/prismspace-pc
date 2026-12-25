# Tauri Updater Key Signing Guide

PrismSpace enforces cryptographic Minisign verification for all in-app updates via `tauri-plugin-updater`.

## Keypair Generation & Storage Rules

Generate an updater signing keypair **once** using the Tauri CLI:

```bash
mkdir -p ~/.tauri && chmod 700 ~/.tauri
npx tauri signer generate --ci -w ~/.tauri/prismspace-updater.key
chmod 600 ~/.tauri/prismspace-updater.key
```

- **Public Key**: Stored in `plugins.updater.pubkey` inside [tauri.conf.json](file:///home/nobin/Documents/Project-PRISMSPACE/prismspace-web/src-tauri/tauri.conf.json). Safe to distribute publicly.
- **Private Key**: Kept strictly in GitHub Actions secret `TAURI_SIGNING_PRIVATE_KEY` (with optional `TAURI_SIGNING_PRIVATE_KEY_PASSWORD`) and backed up offline outside the repository.

> [!CAUTION]
> Never commit the private key, embed it in `.env`, bundle it into installers, or print it to CI logs. Regenerating the signing keypair breaks automatic updates for already-installed clients expecting the original public key.

## GitHub Secrets Setup

In **GitHub Repository -> Settings -> Secrets and variables -> Actions -> Secrets**:

1. Create `TAURI_SIGNING_PRIVATE_KEY` containing the full content of `~/.tauri/prismspace-updater.key`.
2. Create `TAURI_SIGNING_PRIVATE_KEY_PASSWORD` containing the passphrase used during generation (or empty string if generated without a passphrase).
