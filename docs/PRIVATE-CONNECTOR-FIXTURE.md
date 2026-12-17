# Dex Vox private connector: isolated transport rehearsal

The fixture proves the transport without loading a studio, opening a microphone,
accessing a real voice or changing the installed app. It runs on loopback at an
ephemeral port, has no database and returns a single synthetic WAV. It reuses
the Dex Vox bearer check, including denial of missing/duplicate authorization.
It cannot list actual voices or conversations, approve a voice, render a take
or change any settings. The marker `Calibration Lantern 731` is not a voice.

## Rehearse locally

From the source checkout, run
`python3 -m unittest discover -s tests -p test_private_connector_fixture.py`.
The test starts and tears down its own fixture. If an MCP SDK is already present,
the optional `tests/private_connector_sdk.cjs` probes the real SDK and verifies
the fixture WAV; CI rehearses this probe on every pull request (see
[CONTRIBUTING.md](../CONTRIBUTING.md) for the local command). For that probe only:

1. In a private local shell, create a throwaway key (do not reuse a production
   key): `export DEX_VOX_FIXTURE_KEY="$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')"`.
2. Start `python3 -m scripts.private_connector_fixture` in that same
   environment. Set `DEX_VOX_FIXTURE_URL` for the SDK probe to its printed
   loopback URL and set `DEX_VOX_EXPECTED_REHEARSAL_ID` to the printed rehearsal ID.
   It is not a credential; it proves that the SDK reached this exact running fixture.
   Run `node tests/private_connector_sdk.cjs` with the SDK resolvable by Node.
   For an existing absolute SDK path, `MCP_SDK_DIR` points to its CommonJS
   output directory (the one containing `client/index.js`).
3. Optional: set `DEX_VOX_FIXTURE_CHECK_BROWSER=1` if Playwright/Chromium are
   already available. To use an existing Chromium executable, set `CHROMIUM`
   to its path. This uses an offline audio renderer, not speakers.
   Stop the fixture after the check and discard the temporary key.

## What still needs proof

An SDK connection is not a ChatGPT connection. Before using any tunnel, confirm
the intended app is private and owner-only, the isolated upstream is the fixture
and not the production studio, and the exact installed client can keep upstream
authorization intact. The [OpenAI tunnel client v0.0.21 configuration](https://github.com/openai/tunnel-client/blob/v0.0.21/docs/configuration.md)
documents file-backed upstream headers and the static-credential discovery
option. Do not reuse a live Projector tunnel/profile or put credentials in
chat. A shared service identity does not identify or authorize individuals.

In a regular ChatGPT chat with only that private fixture connection, call
`dex_vox_fixture_status` and check both the exact seeded label and the running process’s printed rehearsal ID.
Reject an old or different result even if its audio checksum matches. Confirm discovery
exposes only that tool; independently confirm actual Brave playback and download
of the exact bytes, or record that the ChatGPT interface cannot deliver them.
Only after that can a separate, owner-authorized voice catalog and handoff be
evaluated. Nothing here implements real voice design, assignment, or playback
inside ChatGPT.


The standalone synthetic fixture stops listening automatically after 15 minutes.
Use a short explicit `--ttl SECONDS` for automation; the accepted range is
1–1800 seconds. Start a fresh process for a longer rehearsal and obtain its
new rehearsal ID. This lease affects only the fixture, not Dex Vox or any
owner tunnel configuration.

The tool advertises exactly six scalar result fields. Validate the current
rehearsal ID on the ChatGPT host before testing its media interface. The WAV
bytes are intentionally separate from the tool result; SDK resource retrieval
does not imply a ChatGPT player or download link.
