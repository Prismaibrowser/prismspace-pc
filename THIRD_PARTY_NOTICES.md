# Third-Party Notices & Attributions

PrismSpace incorporates and interoperates with the following third-party software and optional downloadable speech models:

## Bundled / Runtime Software Dependencies

1. **sherpa-onnx**
   - Upstream: https://github.com/k2-fsa/sherpa-onnx
   - License: Apache License 2.0

2. **voice-ring**
   - Upstream: https://libraries.dev/voice-ring
   - License: MIT License (Copyright Jakub Antalik)

3. **Obscura**
   - Checksum-verified desktop browser automation runtime staged by `scripts/install_obscura.py`.

## User-Downloaded Local Speech Models (Not Bundled)

PrismSpace allows users to explicitly download compatible ONNX speech models from `k2-fsa/sherpa-onnx` GitHub Releases. These weights remain separate from the PrismSpace installer and are governed by their respective upstream licenses:

1. **sherpa-onnx-streaming-zipformer-en-20M-2023-02-17**
   - Origin: k2-fsa / Icefall (`desh2608/icefall-asr-librispeech-pruned-transducer-stateless7-streaming-small`)
   - License: Apache License 2.0

2. **sherpa-onnx-whisper-tiny**
   - Origin: OpenAI Whisper Tiny exported for sherpa-onnx
   - License: MIT License

3. **vits-piper-en_US-kristin-medium**
   - Origin: Rhasspy Piper Voices (`brycebeattie` LibriVox recordings)
   - License: Public Domain

4. **vits-piper-en_US-joe-medium** & **vits-piper-es_ES-davefx-medium**
   - Origin: OHF-Voice / Rhasspy Piper Voices
   - License: CC0 1.0 Universal (Public Domain Dedication)

5. **vits-piper-de_DE-thorsten-medium**
   - Origin: Thorsten-Voice (`thorstenMueller/Thorsten-Voice`)
   - License: CC0 1.0 Universal

6. **vits-piper-fr_FR-siwis-medium**
   - Origin: SIWIS French Speech Synthesis Database (`datashare.is.ed.ac.uk/handle/10283/2353`)
   - License: Creative Commons Attribution 4.0 International (CC BY 4.0)

7. **vits-piper-en_US-amy-low** *(Optional Separate User Download Only)*
   - Origin: MycroftAI `mimic3-voices` / Rhasspy Piper Voices
   - License: Creative Commons Attribution-ShareAlike 4.0 International (CC BY-SA 4.0)

## Separately Installed Local Inference Service (Not Bundled)

- **Ollama** (https://ollama.com): Installed and operated separately by the user; PrismSpace communicates with the user's configured Ollama HTTP endpoint (`http://localhost:11434` by default) over local HTTP without bundling Ollama binaries.
