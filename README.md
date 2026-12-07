# Dex_Vox

A local-first spoken conversation pilot for macOS: **Shard-God Tiger**. The MacBook app captures audio and plays replies; a user-controlled Apple Silicon host runs recognition, dialogue and synthesis. No paid speech API is needed by the local pilot. The public snapshot deliberately has no original voice recording, models, transcripts, private character bible or machine configuration.

**Status:** The existing private installation completed a live microphone-to-reply turn. This public snapshot is not an approved Tiger voice or character release. Kokoro is a diagnostic voice. A separate, owner-recorded conditioning experiment and all audio are excluded.

## System requirements

- macOS 14 or newer for the native client, with the Apple command-line developer tools for building. Signing with the local ad-hoc identity may require fresh microphone approval.
- Apple Silicon host with Python 3.12, Ollama, existing SSH authentication and a known host key, or an SSH alias to the same machine. The client will not bypass host-key verification.
- Local model provisioning is a separate step. It is **not** done by this repository or automatically when the app starts.

## Bring up the pilot

1. Clone this repository onto the model host. Create a Python 3.12 environment named `.venv-mlx` and install the project's `local` extra, `mlx-audio==0.6.9` and the English spaCy package. The baseline requires Pipecat 1.13 or newer; dependency pins for the upstream baseline are in `uv.lock`.
2. Provision host-local Ollama `qwen2.5:3b`, MLX Whisper small and Kokoro weights. The local Ollama cache lives at `models/ollama`; Hugging Face cache lives at `models/huggingface`. The baseline checks `models/kokoro/kokoro-v1.0.onnx` and `models/kokoro/voices-v1.0.bin`. The exact Whisper cache revision is in `pilot_server.py`. Do not commit these files. Optionally create `.local/character-profile.txt` on the host; the public fallback is intentionally generic.
3. On the client Mac, copy `config/connection.example.plist` to `~/Library/Application Support/Dex Vox/connection.plist`; replace the SSH alias and absolute project path. Confirm SSH works without prompts before starting the app.
4. Run `./scripts/build-mac.sh` on the client Mac. Open the resulting app, start a conversation and grant microphone access. No reference recordings are embedded in the build.

The launcher owns only its own processes, with traffic bound to loopback (ports 11439 and 17860 on the model host), a fresh handshake per app launch, and SSH forwarding. The microphone is active only during the session you start. Session text lives in the model host's ignored `.local` directory. The current audio path uses turn-taking rather than acoustic echo cancellation.

The native launcher and the standalone PCM WebSocket pilot warm the pinned local
Whisper model with one second of in-memory silence. They do not expect
`question.wav`, use the microphone for startup, create a recording, download a
replacement, or change the selected voice. Their health endpoints only respond
after startup completes. If startup fails, check the local server log path
printed by the launcher and verify the pinned model assets and Python environment.

Fixture regression (no Mac, mic, model weights, or voice service required;
requires NumPy): `python3 -m unittest discover -s tests -p test_pilot_startup.py`.

## Provenance

Adapted from [Cristobal Jimenez's realtime-voice-agent](https://github.com/CJimenezVC/realtime-voice-agent/tree/18da4692cb010d3a718d9a49caeac03cf6dbe503). See [LICENSE](LICENSE) for its MIT notice.

## Cast Desk (optional)

See [Dex Vox Cast / Recording Desk](CAST-DESK.md) for the isolated, local multi-character scene editor and optional connector. It does not change the pilot or native Tiger client.
