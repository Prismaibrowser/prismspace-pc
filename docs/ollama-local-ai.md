# Local AI with Ollama

PrismSpace supports **Ollama** as a first-class local agent provider alongside cloud BYOK providers—without requiring or storing any API key.

## Installing and Running Ollama

1. Download and install Ollama for Windows or Linux from [ollama.com/download](https://ollama.com/download).
2. Start the Ollama service (or launch the Ollama desktop app):
   ```bash
   ollama serve
   ```
3. Pull one or more chat/tool-capable models:
   ```bash
   ollama pull llama3.2
   ollama pull qwen2.5:7b
   ```

> [!NOTE]
> Ollama is not bundled inside the PrismSpace installer due to platform runtime size and separate upstream distribution terms. Install Ollama directly on your machine.

## Connecting PrismSpace

1. Open **Onboarding -> Local AI & Voice (Optional)** or **Settings -> Local AI (Ollama)** ([LocalAiPanels.tsx](file:///home/nobin/Documents/Project-PRISMSPACE/prismspace-web/components/LocalAiPanels.tsx)).
2. Enable **Enable Local Ollama Provider**.
3. Set the base URL (default: `http://localhost:11434`).
4. Click **Test Connection** or **Refresh Models**.
   - Discovered models populate dynamically in Settings, the Search Bar model switcher, `SwarmModelSelect`, and `AIPrompt` with a **Local · No Key** badge.
5. Optionally pull additional models directly using **Pull Ollama Model (Manual Action)**, which streams download progress and supports cancellation. Models are never pulled silently.

## Execution, Tool Calling, and No Cloud Fallback

- **Zero API Key**: Non-secret Ollama preferences (`enabled`, `base_url`, `default_model`) are persisted in `settings.json` ([settings_store.rs](file:///home/nobin/Documents/Project-PRISMSPACE/prismspace-web/src-tauri/src/settings_store.rs)). No API key is ever requested or stored.
- **No Silent Cloud Fallback**: When a run or worker is assigned to an `ollama` model, PrismSpace routes requests strictly to `<base_url>/api/chat`. If Ollama is disconnected, timed out, or missing the model, PrismSpace surfaces the error cleanly instead of falling back to a cloud provider.
- **Tool Calling Compatibility**: PrismSpace inspects Ollama `/api/show` capabilities before execution. Embedding-only models and non-tool-capable models fail explicitly with guidance when tool execution is required, while keeping existing tool approval gates intact.
- **Offline Capability**: Local Ollama inference works offline once the Ollama service and model are installed. Web search, OAuth integrations, and hosted cloud AI providers still require an internet connection.
