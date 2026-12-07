# Dex Vox Cast · Recording Desk

A private companion to Dex Vox. It runs in a browser, but the browser, data, and renderers stay on the computer running it. It does not modify native Tiger, update your live app, install model weights, or send anything to a hosted LLM. This branch is based on Dex_Vox main at `693c388cc4f87dbaa8b933e1eaba2bab4c59a43a`.

## Open on the Mac

Download and extract **Dex Vox Cast - Private Build.zip** in Downloads, then open Terminal and paste:

```bash
cd "$HOME/Downloads/Dex Vox Cast" && python3 -m cast_desk.server
```

Open **http://127.0.0.1:4298/** in Brave and leave Terminal open. If you extracted elsewhere, substitute that one folder path. Python 3.10+ is required. Scene rendering on a Mac uses built-in `say` and `afconvert`, with locally installed Daniel, Alex and Samantha voices. If a voice is missing, choose an available one for a custom card or install it through the macOS voice settings yourself. Linux uses an existing ffmpeg build with the flite filter. No package installation is needed for the Desk itself.

**Scene:** Click **Render missing**, then **Play scene**. Edit line 4 and click **Rerender this line**. Compare **Take 1** to **Take 2**. Only that line is synthesized again; downstream timing recalculates from actual sample counts. **Import WAV** replaces a line with your own performance; supported input is uncompressed mono 24 kHz signed 16-bit PCM, at most 90 seconds and 6 MiB. For other material, convert locally first, e.g. `ffmpeg -i input.wav -ac 1 -ar 24000 -c:a pcm_s16le take.wav`. **Download WAV** is available when every line has a take. All three starter roles are stand-ins, not approved character voices. A saved Projector or Codec take can be imported; the approved Big Mac voice engine is not bound by default.

**More characters:** Copy `cast_desk/cast.example.json` somewhere private, add or adapt cards, then start with `--cast-config /absolute/path/to/cast.local.json`. Each card has a distinct ID and persona, local voice IDs and optional pronunciation substitutions used only for synthesis, not the written script. The Desk will not overwrite any built-in card or Tiger. Keep that config with your private project data, not in Git.

**Talk:** Verify your existing model with `ollama list`, then launch with `--ollama-model EXACT_TAG`. It uses only the loopback Ollama service, remembers the last six exchanges separately per character, and does not pass another character’s history. Add `--whisper-model-dir /absolute/path/to/existing/mlx-whisper-model` on Apple Silicon for short push-to-talk recordings. This needs the existing MLX Whisper Python environment and ffmpeg. Record, stop, review the transcription, then press Send. Talk is turn-based; it does not provide native Tiger’s full-duplex or interrupt behavior. No model is downloaded automatically. Without a configured model, Scene works and Talk explains what is missing.

**Data:** Stored outside the repo in `~/.dex-vox-cast/studio.sqlite3`, or set `--data` to a different private directory. Back up that single file after stopping the Desk. Use a distinct data directory for test runs. The browser does not record until asked; mic scratch is temporary. Talk history and imported recordings never appear in MCP results. No cloud fallback.

## Optional private ChatGPT connector

The included loopback Streamable HTTP MCP route and checksum-verifying listening card are a **built connector prototype**, not a connected ChatGPT plugin. The connector can list cast and explicitly selected line IDs, request or cancel one take, and check or play an existing render. Device audio, Talk history, raw voice samples and filesystems are not tools. Selecting the plugin in ChatGPT would send deliberate line text and requests through ChatGPT; don't use it for a scene you want fully offline.

The MCP route is off unless `DEX_VOX_MCP_KEY` is set locally (minimum 32 characters). Do not paste a key into chat, put it in Git, expose the port, or reuse the Tiger/Projector tunnel. Connect at `http://127.0.0.1:4298/mcp` with an authorized client supplying that bearer key. Follow [OpenAI's private tunnel setup](https://developers.openai.com/api/docs/guides/secure-mcp-tunnels) and [workspace connection instructions](https://developers.openai.com/plugins/deploy/connect-chatgpt) only if the target workspace can preserve the connector's authentication. Do not weaken it if workspace options do not support it. The acceptance run is an actual private ChatGPT call and a playable WAV, checked separately from tunnel discovery.

## Verification

`python3 -m unittest discover -s tests -v` checks exact durations, take isolation, reversible replacement, deduplicated requests, cancellation, and character-history isolation. `tests/browser.cjs` and `tests/mcp.cjs` are optional browser/official MCP SDK smoke scripts; run against separate fresh, local data directories. `python3 -m cast_desk.demo /new/output/folder --data /new/data/folder` renders both demo variants and writes the sample-level proof; choose paths that do not already exist. Source contains no private model, asset, credential, recording, or conversation history. The listening pack is a separate generated stand-in scene, not source.
