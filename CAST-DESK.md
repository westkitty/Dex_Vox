# Dex Vox Cast · Recording Desk

A private companion to Dex Vox. It runs in a browser, but the browser, data, and renderers stay on the computer running it. It does not modify native Tiger, update your live app, install model weights, or send anything to a hosted LLM. This branch is based on Dex_Vox main at `693c388cc4f87dbaa8b933e1eaba2bab4c59a43a`.

## Open on the Mac

Download and extract **Dex Vox Cast - Private Build.zip** in Downloads, then open Terminal and paste:

```bash
cd "$HOME/Downloads/Dex Vox Cast" && python3 -m cast_desk.server
```

Open **http://127.0.0.1:4298/** in Brave and leave Terminal open. If you extracted elsewhere, substitute that one folder path. Python 3.12+ is required (matching `pyproject.toml`). Normal use requires a manually approved DexDiffusion voice, or a manually selected WAV imported into a scene. macOS `say` and Linux flite remain for isolated test fixtures only. The early North American and other stand-in auditions were rejected and are not available in the normal app. No package installation is needed for the Desk itself.

**Scene:** Assign approved voices for its characters or import your chosen WAVs. Click **Render missing** only for cast slots with approved voices, then **Play scene**. Edit line 4 and click **Rerender this line**. Compare **Take 1** to **Take 2**. Only that line is synthesized again; downstream timing recalculates from actual sample counts. **Import WAV** replaces a line with your own performance; supported input is uncompressed mono 24 kHz signed 16-bit PCM, at most 90 seconds and 6 MiB. For other material, convert locally first, e.g. `ffmpeg -i input.wav -ac 1 -ar 24000 -c:a pcm_s16le take.wav`. **Download WAV** is available when every line has a take. A manually selected Projector or Codec take may be imported; no Big Mac profile is bound by default.

**More characters:** Copy `cast_desk/cast.example.json` somewhere private, add or adapt cards, then start with `--cast-config /absolute/path/to/cast.local.json`. Each card has a distinct ID and persona, local voice IDs and optional pronunciation substitutions used only for synthesis, not the written script. The Desk will not overwrite any built-in card or Tiger. Keep that config with your private project data, not in Git.

**Talk:** Verify your existing model with `ollama list`, then launch with `--ollama-model EXACT_TAG`. It uses only the loopback Ollama service, remembers the last six exchanges separately per character, and does not pass another character’s history. Add `--whisper-model-dir /absolute/path/to/existing/mlx-whisper-model` on Apple Silicon for short push-to-talk recordings. This needs the existing MLX Whisper Python environment and ffmpeg. Record, stop, review the transcription, then press Send. Talk is turn-based; it does not provide native Tiger’s full-duplex or interrupt behavior. No model is downloaded automatically. Without a configured model, Scene works and Talk explains what is missing.

**Data:** Stored outside the repo in `~/.dex-vox-cast/studio.sqlite3`, or set `--data` to a different private directory. Back up that single file after stopping the Desk. Use a distinct data directory for test runs. The browser does not record until asked; mic scratch is temporary. Talk history and imported recordings never appear in MCP results. No cloud fallback.

## Optional private ChatGPT connector

The included loopback Streamable HTTP MCP route and checksum-verifying listening card are a **built connector prototype**, not a connected ChatGPT plugin. The connector can list cast and explicitly selected line IDs, request or cancel one take, and check or play an existing render. Device audio, Talk history, raw voice samples and filesystems are not tools. Selecting the plugin in ChatGPT would send deliberate line text and requests through ChatGPT; don't use it for a scene you want fully offline.

The MCP route is off unless `DEX_VOX_MCP_KEY` is set locally (minimum 32 characters). Do not paste a key into chat, put it in Git, expose the port, or reuse the Tiger/Projector tunnel. Connect at `http://127.0.0.1:4298/mcp` with an authorized client supplying that bearer key. Follow [OpenAI's private tunnel setup](https://developers.openai.com/api/docs/guides/secure-mcp-tunnels) and [workspace connection instructions](https://developers.openai.com/plugins/deploy/connect-chatgpt) only if the target workspace can preserve the connector's authentication. Do not weaken it if workspace options do not support it. The acceptance run is an actual private ChatGPT call and a playable WAV, checked separately from tunnel discovery.

## Verification

`python3 -m unittest discover -s tests -v` checks exact durations, take isolation, reversible replacement, deduplicated requests, cancellation, and character-history isolation. `tests/browser.cjs` is an optional browser smoke script to run against separate fresh, local data directories. The official MCP SDK probes (`tests/mcp.cjs` against `tests/mcp_fixture_server.py`, and `tests/private_connector_sdk.cjs` against `scripts.private_connector_fixture`) plus the Voice Shelf UI flow (`tests/shelf_browser.cjs` against `tests/shelf_fixture_server.py`) run in CI; see [CONTRIBUTING.md](CONTRIBUTING.md) for the local commands. `python3 -m cast_desk.demo /new/output/folder --data /new/data/folder` renders both demo variants and writes the sample-level proof; choose paths that do not already exist. Source contains no private model, asset, credential, recording, or conversation history. The listening pack is a separate generated stand-in scene, not source.

## Voice Shelf: design and pick inside Dex Vox

On Big Mac, with the existing DexDiffusion console running on the same Mac and its usual port, start the updated Desk with:

```bash
cd "$HOME/Downloads/Dex Vox Cast" && python3 -m cast_desk.server --dexdiffusion-port 31337
```

Open **Voice Shelf** in Dex Vox. Pick a saved, ready voice and assign it to a cast slot. Or give a new voice a name and describe its accent, register, timbre, and speaking character. Create a draft, enter your exact audition line, and render two candidates. Press **Check audition** until a candidate is ready. Play and explicitly approve the take you want; then assign it. Nothing changes the native Tiger app. Only new original synthetic drafts can be created here; no training samples are uploaded, and no model is fetched. If the saved profile no longer matches its pinned fingerprint, rendering fails instead of falling back.

When private ChatGPT MCP is separately connected, DexGPT can query the shelf, verify known audition status, and play already rendered auditions. Creating drafts, starting candidate auditions, approving and binding a voice are human-controlled in Dex Vox or the existing DexDiffusion studio. Until that connector is linked to ChatGPT, use the Dex Vox browser panel on Big Mac. The panel talks only to the console on loopback. The matching release and local Qwen voice-design engine must already be in place; the release admission gate never installs or upgrades DexDiffusion. No live Big Mac verification is implied by the fixture tests.

`tests/test_voice_shelf.py` verifies the revision and profile/engine identity gates, no fallback on identity change, deduplication of uncertain audition submissions, checksum verification and MCP exposure boundaries. `tests/shelf_browser.cjs` verifies the full design and selection flow through the actual Desk UI against `tests/shelf_fixture_server.py`.

## Live Talk: speak naturally instead of pressing Send

When both existing engines are configured, Dex Vox opens at **Live Talk**. Choose a character with an approved voice and click **Start conversation** once. The line under the character names the selected microphone and playback route. Permission comes from the browser when you click Start. It detects pauses, sends completed phrases to the local MLX Whisper model, streams text from local Ollama, and plays the synthesized reply in segments. Select **I’m using headphones** before using spoken interruption. On speakers use the on-screen **Interrupt** control; microphone speech detection is suppressed during playback in that mode. End or change character to close the mic. Using the text fallback is optional and separate.

Launch example using only existing local model and directory (fill both with values from the target Mac):

```bash
cd "$HOME/Downloads/Dex Vox Cast" &&
python3 -m cast_desk.server --ollama-model 'EXACT_ALREADY_INSTALLED_TAG' \
  --whisper-model-dir '/absolute/path/to/existing/mlx-whisper-model' \
  --dexdiffusion-port 31337
```

Start in the same Python environment in which MLX Whisper is already available. For this first cut use Brave/Chromium on the host Mac. Port 4298 is loopback-only. A remote phone cannot see this local page without a separately approved private connection. No installed Tiger files change. Unlike the old text fallback, the Live Talk conversation itself has no saved transcript or recording; only recent acknowledged turns stay in a single character's memory until the session closes. If an assigned voice renders through DexDiffusion, generated reply audio may appear in its private media library. Audio from an interrupted DexDiffusion job is dropped; this build does not cancel that upstream render. Some assigned engines may be slower than Tiger’s native pilot. No physical-hardware latency or echo-cancellation claim has been made.


## DexGPT, Dex Vox, and Tiger

**DexGPT is the companion.** The included card is a Dexter-inspired local persona: direct, dry, grounded, and critical of the problem rather than the person. The early North American audition was rejected and disabled. No replacement voice or accent is implied. Shape the cadence before picking the final timbre: short plain sentences, a little restraint, no theatrical sneer. An assigned and approved Voice Shelf profile replaces the audition for that slot only.

**Dex Vox is the app.** It handles the microphone, selected persona and voice library, live reply audio, and scene takes. It opens to DexGPT when Live Talk is configured; you can switch to another character. Switching ends that live session, rather than showing its history to the next character. A local DexGPT session does not inherit ChatGPT projects, private messages, tool permissions, or memories.

**Tiger is a separate fictional performance.** Its native project, voice, and private conversations do not move into DexGPT. Prefer the same kind of turn-taking experience, not the same accent, character, or data. This source build does not install a live ChatGPT bridge or modify the native Tiger app.


## Voice acceptance rule

Use the same manual process as the Mid-Century Projector voice: make or refine the voice in the actual studio, listen to several representative lines, select the exact saved profile, and confirm it by ear for that cast slot. Reconfirm old bindings once; the Desk will not infer approval from an old row. Rejected stand-in and unreviewed legacy takes remain preserved but cannot be selected, played or exported in normal Dex Vox. An explicitly imported WAV is usable for that line only, not as a Live Talk voice. Live Talk stops before requesting microphone access if no voice is approved. An unavailable or modified saved profile fails closed. The source probe and older archived auditions are not approved releases.

## Live Talk upgrade checkpoint

1. Open **Voice Shelf**, audition the actual manually made voice against an owner recording if useful, then explicitly approve and assign it. The reference comparison level-matches A and B for listening only; it does not create an approval. Rejected stand-ins cannot be substituted.
2. In **Live Talk → Audio, conversation and privacy settings**, choose the microphone, playback device (where supported), how long to wait after speech, and an already installed model. The diagnostics panel reads back whether Ollama actually has that model loaded. The optional warm-up is local and expires after inactivity; there is no install or cloud fallback.
3. Put on headphones and tick **I’m using headphones** before interrupting by speaking. On speakers, use **Interrupt**. Use **Send what I said** after an unusually long pause. During a conversation, Option+Shift+I interrupts, Option+Shift+E ends the conversation, Option+Shift+M mutes, and Option+Shift+H holds or resumes; Commands lists them too. If a device disappears, the microphone is released; reselect the device, start again, or use **Chat by text**. A network reconnect discards ambiguous and stale replies rather than replaying them.
4. **Chat by text** can move an open voice conversation to text on the same session, retaining only acknowledged context. **No history** prevents recall and retention of conversation turns; it does not remove preexisting notes. Named continuity notes are authored and selected by hand, never drawn from other cast members. Pronunciation overrides touch voice playback only, not the transcript.
5. Use **Timing diagnostics → Download timing report** after ending a conversation. It contains timing and outcome fields, not lines, recordings, or conversation tokens. For actual hardware acceptance, after choosing the approved voice, follow [VOICE-RELEASE.md](VOICE-RELEASE.md). For the recognizer rather than the whole conversation, use [ASR-COMPARISON.md](ASR-COMPARISON.md).

To check a saved pronunciation, use **Live Talk → Audio, conversation and privacy settings → Edit this character’s private profile → Check how this voice says a line**. Save pronunciation edits first, enter one short example, then choose **Render a rehearsal** and play the result. Written text stays unchanged. Rehearsal requires the character’s reviewed, approved saved voice; there is no substitute, automatic playback, or microphone capture. The preview is not saved in Dex Vox; DexDiffusion may retain its rendered clip. End a conversation before rehearsing.

Use **Check microphone** in Live Talk audio settings to measure the currently selected input. Follow the quiet and spoken prompts. The browser computes levels locally and does not send, play, or save audio from this check. End the check before opening a conversation.

After a microphone check or during an active conversation, **Microphone processing** shows the input track’s reported echo cancellation, noise suppression, and automatic gain control. Unknown means the browser did not report that setting. It does not measure acoustic echo, and opening the panel never starts the microphone.

The **Focus mode** button in Live Talk hides workspace navigation and extra controls. The microphone only starts after **Start conversation**. Press **Exit focus mode** or Escape to end the conversation and release the mic; **Interrupt** and **End conversation** stay available during a call.

Use **Earlier instructions and pronunciations** in the character profile to compare or restore one of the five most recent saved versions. Restoring does not change the assigned voice, the current privacy setting, or an already running conversation.

Under the private character profile, **Reply style for the next conversation** offers Standard, Brief and direct, or Measured and deliberate. Standard keeps the original pacing; the other choices influence wording and bound reply length. They do not change the voice, audio speed, or privacy.

In the private character profile, **Move reply settings between installations** exports reply style only by default. Instructions and pronunciations are separate opt-ins. Import a settings file, review the current and imported values, and explicitly apply it to the selected character. The file never transfers voices, current privacy settings, recaps, recordings or conversations. A changed target profile requires a fresh preview.

**Conversation bookmarks** lets you save the last delivered exchange under a name while the conversation is still open. Each bookmark belongs only to the current character, is never loaded into model context, and can be removed. No-history conversations cannot access or save bookmarks.

**Check recorded wording** on a selected Recording Desk take compares the current written line with speech recognition on the local host. It takes the unchanged original audio (0.1–20 seconds). The results can miss or mishear words, so listen before approving; the check never edits audio or text. Standalone `(Pause)` and `[Pause]` markers do not count as spoken words. Other parenthetical words still count, and the check does not judge whether a pause happened. Design reference: [ebook2audiobook’s read-only review workflow](https://github.com/DrewThomasson/ebook2audiobook/blob/6be186622779015fce11c2fc2132571de331cefd/README.md#check-an-audiobook-for-hallucinations), Apache-2.0, no upstream code reused.

The private profile tool exports or deletes one character's settings, notes and legacy text history. It does not touch the character's assigned voice, Recording Desk scenes, or DexDiffusion's independent artifacts. Preserve original recordings and approved model/profile assets outside the repository.

## Mac Dock wrapper

With Brave already installed, run `./scripts/install-dex-vox-dock.sh --dock`
from the checkout (requires the already-installed `dockutil` for pinning).
If Dex Vox is on another Mac, add `--ssh-host YOUR_EXISTING_SSH_ALIAS`. The
alias must already connect without a prompt and its host key must be trusted.
The wrapper verifies the local Voice Chamber endpoint, opens a clean Brave app
window, and reconnects an existing loopback-only SSH route when needed. It does
not install engines, save credentials, approve voices, or start recording. The
remote Dex Vox service must already be running. The optional `--port` flag defaults to 4298 and must match the server port. The generated app stays in
`~/Applications/Dex Vox.app`, outside of Git. Start Conversation still
requires assigning a voice you have personally approved to the selected cast slot.

### Talk to DexGPT without a voice profile

Open the Dex Vox Dock app. In **Live Talk**, choose **DexGPT** and click **Chat by text**.
This uses Big Mac's configured local model and does not request microphone access
or invoke the voice engine. The text chat can also take over an active voice conversation and
turn the microphone off. Character choices and session settings stay separate.

To speak aloud, use **Set up voice** beside **Start conversation**. It opens
Voice Shelf with the same character selected. The approval checkbox stays
unavailable until you play that exact voice's sample (or a draft candidate you
then approve), or tick **I listened to this exact voice in DexDiffusion**. Voices
that share a name show the last four characters of their fingerprint. After you
assign, Dex Vox reads the assignment back and reports it as confirmed only when
Live Talk returns the same profile, engine and fingerprint; then return to Live Talk.
An absent, changed, or unavailable voice is never silently substituted.
The text conversation is local and does not import your ChatGPT history.

### Check and recover a release

On the current serving host, `GET /api/health` returns the build SHA and
protocol. The Dock launcher checks both before opening Brave. Update the
server first, then install from the matching Git checkout. An older or
incompatible server is never silently treated as the new release.

**Check local services** does not warm or run a model, start the microphone,
generate speech or reveal private paths. “Configured” for ASR means only
that the model directory and installed runtime are present. The readiness
checks are bounded and refreshed on demand. Migraine mode is a local display
preference and does not change the selected voice or capture behavior.

For a local recovery copy, create an owner-only directory outside the active
data directory, then run `python3 scripts/dex_vox_vault.py backup LIVE_DATA
NEW_SNAPSHOT`. Use `verify NEW_SNAPSHOT` to recheck the hash manifest and
database or `restore-preview NEW_SNAPSHOT NEW_ISOLATED_DIR` to verify a full
readback. The preview never writes into a live data directory. The vault
includes SQLite (scenes, takes, voice bindings) and local character profile
JSON, not model weights, DexDiffusion's source media, external launch
credentials, or logs. Backups contain private user work and stay out of Git.

The [uplift ledger](docs/UPLIFT-LEDGER.md) separates what is implemented from
hardware verification and work still pending.

### Prepare an existing script

Open **Recording Desk → Import a script**. Paste version 1 JSON, preview, then
create the scene. Preview does not write anything. Creation validates the
exact preview again and inserts all lines together; retrying the same import
does not duplicate it. Import never renders or selects a voice. A scene
accepts 1–24 lines, each up to 700 characters, and a whole-millisecond pause
from 0–5000. For example:

```json
{"version":1,"title":"Receipt","lines":[{"speaker":"dexgpt","text":"The receipt is intact.","gap_ms":600}]}
```

**Commands** (also Ctrl/Command+K when available) opens a keyboard-accessible
navigator; it does not start recording. **Voice Shelf** search accepts name,
profile ID, readiness, engine, or fingerprint. It never changes a binding
or checks the listening approval box.

### Diagnosing a slow turn or a restarted render

**Timing diagnostics → Check model and timing** shows only timing and engine
metadata, never conversation content. It distinguishes worker wait, ASR,
first nonempty model delta, first sentence synthesis, and first audio buffer.
The browser adds time spent waiting on its first audio poll, decoding its first
buffer, and scheduling playback when it can acknowledge the turn and estimate
the output timestamp. Poll time includes waiting on the host and is not a
one-way network latency measurement. The existing downloadable release timing
receipt remains compatible; it is not a physical microphone-to-speaker test.

A render interrupted by restart is visible under **Recording Desk →
Interrupted renders** for its original scene. An explicit retry preserves
completed takes, keeps the exact pinned voice and original text, and uses one
stable retry ID. If you selected another take or changed the voice, review
that change and start a deliberate new render instead.

### Export matching timing and captions

Expand **Recording Desk → Timeline and captions**. Each segment comes from
the selected take; a dark segment is the scheduled pause. **Play from here**
seeks the current scene mix to that take's starting sample. A draft with a
missing take cannot export. When complete, download the WAV and matching
timing JSON, SRT, or WebVTT. JSON preserves exact integer samples and take
checksums; SRT and WebVTT round the same boundaries to milliseconds and are
line-level, not word-level. Changing takes invalidates the old export links
rather than silently mixing timings from different scene revisions.

### Edit a script without deleting a take

In Recording Desk, open **Edit script** under a line. Move it, duplicate
only the script, save revised dialogue or pause, or remove it from the
scene. A dialogue edit deselects the old take so it cannot be mistaken
for the new wording; a pause-only edit keeps it selected. Removed lines
and their recordings are retained in local storage. Use **Undo last
script edit** before another edit or take change. Scene editing waits
for active renders, and timeline or caption links from an older edit
cannot export a mismatched mix.

Unfinished dialogue and pauses stay with their line in the current
window while you switch scenes, change takes, or move other lines.
They do not go into the saved scene or any export until you save
them. If the saved line changed while you were editing, **Keep my
draft** lets you review it before saving; **Discard draft** restores
the current saved line. Refreshing or closing the window does not
preserve unsaved drafts.

### Carry a scene to another editor

Once all takes are selected, **Timeline and captions → Download
production ZIP** exports just this scene. It contains the exact master
mix, one same-length WAV per speaker, each selected source WAV, and a
versioned checksum manifest with sample offsets. Import the tracks at
the same start in your editor. Gaps are preserved. The ZIP does not
contain other takes, conversations, voice profiles, or model weights.

The limit is four minutes and six speakers per package; the ordinary
WAV export still supports its existing limit. To verify a package or
restore a working scene into a **new** data directory, run from this
checkout:

```sh
python3 -m cast_desk.scene_package "/path/to/dex-vox-production.zip"
python3 -m cast_desk.scene_package "/path/to/dex-vox-production.zip" --restore-to "$HOME/DexVox-Scene-Review"
python3 -m cast_desk.server --data "$HOME/DexVox-Scene-Review" --host-port 4306
```

The restore command checks the selected audio and recomputes all mixes
and stems before writing. It creates fresh IDs and imports the WAVs as
takes, not as voices. The original app database is never opened.

### Finish a take without rewriting its audio

Open **Finish selected take** to save trims and fades in milliseconds,
rounded to the nearest sample. Each adjustment belongs to that exact
take: selecting an earlier take restores its own finishing settings.
Change the pause between lines under **Edit script**.

Under **Timeline and captions → Finished export**, download the
processed WAV or its matching timing and captions. The original
WAV, original timeline, and production ZIP stay unchanged.
Optional normalization adjusts the entire export together toward
−1 dBFS sample peak, with a gain limit of 8×. This is not a loudness
target or a true-peak limiter. Finished exports support up to four
minutes.


### Organize scenes into productions

Open **Productions** in the Recording Desk. Name a new production, add existing scenes, and use **Move up** or **Move down** to set the order before saving. A scene can appear in more than one production. Incomplete scenes stay visible and can be opened to finish their takes. Deleting a production does not delete any scene or recording.

To export a saved production by its name in that exact order, use:

```sh
python3 -m cast_desk.chapter_export --data /path/to/private/dex-vox-data --production "Production name" --output /path/to/new-private-export
```

If you reorder, rename, or edit the saved production after starting, use a new output folder rather than resuming the original plan.

### Export completed scenes as ordered chapters

Use the local advanced CLI on the host that stores the Desk scenes. It reads only the
existing database. First list titles without changing anything:

```sh
python3 -m cast_desk.chapter_export --data /path/to/private/dex-vox-data --list-scenes
```

Create the export in a **new private folder outside any Git worktree** on the
same host. List the complete scenes in the desired order. Use unique exact titles or their listed IDs:

```sh
python3 -m cast_desk.chapter_export --data /path/to/private/dex-vox-data --output /path/to/new-private-export "Opening scene" "Final scene"
```

To divide work across runs, add `--max-new 1` on the first run, then repeat with
the same order, sources and output path and add `--resume`. The exporter checks
each existing ZIP and its receipt before writing a missing chapter. It refuses
a changed source or plan, never replaces an existing ZIP, and writes the final
manifest after all chapters verify. A new chapter needs space for the package
and a 1 GiB safety reserve; an out-of-space pause leaves verified chapters intact.
Outputs use original selected takes, not finishing effects. Each ZIP also works with the isolated scene restore workflow.


### Live Talk spelling hints

In **Audio, conversation and privacy settings**, enable **Use saved spellings for speech recognition** before starting a voice conversation. This opt-in uses a small set of written forms already saved in that character's **Pronunciations**; it does not send the spoken forms, instructions or recaps to the recognizer. Hints are for the local MLX Whisper model, apply only to that conversation, and require reviewing each recognized phrase before sending. The ordinary recognition path and text chat are unchanged. [MLX Whisper's local decoding options](https://github.com/ml-explore/mlx-examples/blob/main/whisper/mlx_whisper/transcribe.py) define the optional spelling hint. Tests establish how the terms are passed, not that they improve recognition on a real microphone.

In **Voice Shelf → Check the assigned voice**, the named cast slot is inspected only when **Check voice now** is pressed. The short history stores status transitions and their times, not audio, voice identifiers or recognition text. A ready status means the exact saved binding matches; it is not a judgment of its sound.


Dex Vox verifies the local Ollama catalog and conversation capability before starting or preloading a model, including Standard and the legacy typed-to-voice path. It rejects names marked as cloud-backed and refuses a live reply if the installed model identity has changed. This is an app-level check, not a change to global Ollama cloud settings. [Ollama documents that its local API can also broker cloud models](https://docs.ollama.com/cloud).


### Direct a private text roundtable

Open **Director Mode** in Live Talk, choose two or three different characters in the order you want, and set a turn limit. **Set up round** generates nothing. Write a cue and select **Ask [character]** for each turn. The next character does not automatically receive the current reply; **Use as next prompt** copies it into the editable cue only when you choose. Pause stops the current reply without rerunning it on Resume. **End and clear round** removes the temporary display. This mode does not capture a microphone, play voice, or save a transcript.

Use **Purpose of the next conversation** for Reflect, Challenge a premise, or Practice an exchange. The purpose is optional guidance, not a replacement for the selected character's instructions or voice, and resets after the conversation ends. Recording Desk jobs already in progress can finish; additional queued takes wait while a foreground conversation or voice check occupies the host.
