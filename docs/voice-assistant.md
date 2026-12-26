# Local Voice Assistant ("Prism") via `sherpa-onnx`

PrismSpace provides a **turn-based local voice assistant** powered by **`sherpa-onnx`** (Apache-2.0) and React Bits **`SignalOrb`** ([voice_service.py](file:///home/nobin/Documents/Project-PRISMSPACE/prismspace-web/backend/voice_service.py), [PrismFloatingAssistant.tsx](file:///home/nobin/Documents/Project-PRISMSPACE/prismspace-web/components/PrismFloatingAssistant.tsx), [VoiceAssistantPanel.tsx](file:///home/nobin/Documents/Project-PRISMSPACE/prismspace-web/components/VoiceAssistantPanel.tsx)).

> [!IMPORTANT]
> This feature is explicitly a **turn-based voice assistant**:
> **Opt-in Wake Word ("Prism") or Shortcut -> Local `sherpa-onnx` ASR -> Conservative Task Router -> Compact Floating Answer or Full Agent Swarm -> Local `sherpa-onnx` TTS Playback**.
> It is **not** a full-duplex or barge-in interruptible conversational system.

## Runtime & Model Architecture

- **Inference Engine**: `sherpa-onnx` runs locally inside the PrismSpace Python backend using CPU ONNX Runtime on Windows x64 and Linux x64.
- **Zero Bundled Large Speech Models**: Speech and wake-word models are **not** bundled inside the `.exe`, `.deb`, or `.rpm` installers to keep installer sizes lean and honor model licenses cleanly. Models download only when the user explicitly clicks **Download** in Onboarding or **Settings -> Voice & Prism**, with real-time progress and **Cancel** support.
- **Storage Location**:
  - **Windows**: `%LOCALAPPDATA%\app.prismspace.desktop\voice-models`
  - **Linux**: `~/.local/share/app.prismspace.desktop/voice-models`

## Supported Models & Voices

### Wake-Word Detection (KWS — Opt-in, Disabled by Default)
| Model ID | Type | Languages | Archive Size | License |
| :--- | :--- | :--- | :--- | :--- |
| `sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01` | Open-Vocabulary Streaming Zipformer KWS (int8) | English (`en`) | ~17 MB (~5 MB int8 runtime) | Apache-2.0 |

- **Wake Phrase Preparation**: `"Prism"` is encoded dynamically against the KWS model's `tokens.txt` BPE vocabulary (`▁P RI S M @Prism` and `▁P R IS M @Prism`) without requiring `sentencepiece` or `pypinyin`.
- **Low-Resource Idle Gate**: An in-memory RMS energy gate + 600 ms circular pre-roll skips ONNX decoding during extended silence (`< 0.1%` CPU measured on idle silence; ~3.5% of 1 core during active speech).
- **Cooldown & Suppression**: A 2.5 s cooldown and session suppression prevent duplicate triggers while the floating Prism window is open.

### Speech Recognition (ASR)
| Model ID | Type | Languages | Size | License |
| :--- | :--- | :--- | :--- | :--- |
| `sherpa-onnx-streaming-zipformer-en-20M-2023-02-17` | Streaming Transducer (`OnlineRecognizer`) | English (`en`) | ~128 MB | Apache-2.0 |
| `sherpa-onnx-whisper-tiny` | Turn-Based Multilingual (`OfflineRecognizer`) | `en`, `es`, `fr`, `de` | ~116 MB | MIT |

### Speech Output (TTS — Rhasspy Piper VITS for `sherpa-onnx`)
| Voice ID | Description | Language | Size | License |
| :--- | :--- | :--- | :--- | :--- |
| `kristin` | Kristin (Female-sounding, US English — default) | `en` | ~67 MB | Public Domain (LibriVox) |
| `joe` | Joe (Male-sounding, US English) | `en` | ~67 MB | CC0-1.0 (OHF-Voice) |
| `amy` | Amy (Female-sounding, US English — optional download) | `en` | ~67 MB | CC BY-SA 4.0 (MycroftAI mimic3-voices) |
| `davefx` | Davefx (Male-sounding, Spanish) | `es` | ~67 MB | CC0-1.0 (OHF-Voice) |
| `siwis` | Siwis (Female-sounding, French) | `fr` | ~67 MB | CC BY 4.0 (SIWIS / Edinburgh DataShare) |
| `thorsten` | Thorsten (Male-sounding, German) | `de` | ~67 MB | CC0-1.0 (Thorsten-Voice) |

> **Why `Ryan` is excluded**: Piper's `en_US-ryan` dataset carries a **CC BY-NC-SA 4.0** (Non-Commercial) license from Kaggle RyanSpeech. PrismSpace omits `ryan` and provides **Joe** (`CC0-1.0`) and **Kristin** (`Public Domain`) instead.

## Floating Interface, Routing & Background Behavior

- **Floating Overlay (`prism-assistant`)**: Frameless, translucent, always-on-top Tauri window powered by React Bits `SignalOrb`. WebGL2 rendering pauses automatically when the overlay is hidden and respects `prefers-reduced-motion`.
- **Conservative Routing**: Simple conversational questions stay inside the compact floating Prism overlay; coding, research, tool, or ambiguous requests create a single task in the existing PrismSpace Agent Swarm and focus the main window directly on that task.
- **Background & System Tray**: Wake-word activation runs only while PrismSpace is open or kept alive in the system tray (**Settings -> General -> Run in background**). Quitting PrismSpace from the tray immediately stops the wake-word listener and sidecar.
- **Platform Notes**:
  - **Windows**: Native `winmm` audio input, global shortcuts (`Ctrl+Shift+Space`), system tray, and transparent always-on-top floating windows.
  - **Linux**: PipeWire/PulseAudio (`parecord` / `pw-record`) and ALSA capture, system tray (`libappindicator`), and X11/Wayland support. Global shortcuts require X11/XWayland on Linux; on native Wayland sessions without `DISPLAY`, use the `"Prism"` wake word, system tray menu, or in-app shortcut.

## Privacy & Security

- **Opt-In Microphone Listener**: Wake-word listening is disabled by default until explicitly enabled by the user.
- **No Persistent Audio or Transcripts**: Captured PCM frames, pre-roll buffers, recognized transcripts, and TTS WAV bytes remain strictly in memory (`save_recordings: false`).
- **Where Data Goes**: Wake-word spotting, ASR, and TTS require **no API key** and run locally on your CPU. Recognized text prompts are sent to whichever **Agent Provider** you selected—so conversations stay completely offline **only when using a local provider such as Ollama**.
