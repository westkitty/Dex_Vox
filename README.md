# Dex_Vox

Dex Vox is a local-first macOS app for character conversations and recorded scenes. The MacBook handles microphone input and playback; an Apple Silicon host runs the selected local model, speech recognition, and the assigned speaking voice. The public repository contains no private voice recordings, models, conversation history, character bible, or machine settings.

Tiger was the original pilot character. The public code includes no approved Tiger voice. It cannot reproduce the private installation or replace an owner-approved voice.

## Open the current Dex Vox app

Use **Dex Vox** in the MacBook Dock. It opens the Voice Chamber in a standalone Brave app window, not as a browser tab. In the paired installation, the app connects over SSH: the model, recognition, and synthesis run on the existing Apple Silicon host, not on the MacBook. If the Dock icon is missing but Dex Vox is installed, open `~/Applications/Dex Vox.app` in Finder. Do not build the older pilot below to fix the current installation.

- **Chat by text** uses the selected model on the paired host. It does not need a voice, a microphone, or a new model download. If the model check fails, your message stays in **Recover failed message**. The app never resends it automatically or changes to another model.
- **Start conversation** uses the character's exact assigned voice. If the button is unavailable, select **Set up voice** for that character or open **Check local services**. A model showing **Available** has passed a local metadata check, not a live conversation test. If it doesn't support chat or runs remotely, select an installed local chat model under **Conversation model**.
- **Recording Desk → Signature references** lets you listen to and save an exact imported take by name. It does not change the speaking voice.
- **Live Talk → Compare two characters** gives two characters the same cue with the mic off. Choose which reply worked better, then see the names.
- **Live Talk → Spoken roundtable** lets you hear two approved voices on separate turns. [Try a typed or recorded cue](docs/SPOKEN-ROUNDTABLE-ACCEPTANCE.md), then render and play it when you’re ready.
- **Live Talk → Translation** handles one reviewed phrase at a time. The [call routing guide](docs/ONE-WAY-CALL-TRANSLATION.md) explains the separate send and receive modes.

See [Dex Vox Cast / Recording Desk](CAST-DESK.md) for current workflows and [voice release checks](VOICE-RELEASE.md) for hardware verification. The installation below documents the earlier standalone pilot, not the existing Dock app.

## Historical pilot requirements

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
requires NumPy): `python3 -m unittest discover -s tests -p 'test_*.py'` runs the
full suite — the same set CI runs — while `-p test_pilot_startup.py` limits it
to the offline startup check. Lint with `ruff check .`. See
[CONTRIBUTING.md](CONTRIBUTING.md) for the browser and MCP connector checks.

## Provenance

Adapted from [Cristobal Jimenez's realtime-voice-agent](https://github.com/CJimenezVC/realtime-voice-agent/tree/18da4692cb010d3a718d9a49caeac03cf6dbe503). See [LICENSE](LICENSE) for its MIT notice.

## Cast Desk (optional)

See [Dex Vox Cast / Recording Desk](CAST-DESK.md) for the isolated, local multi-character scene editor and optional connector. It does not change the pilot or native Tiger client.
