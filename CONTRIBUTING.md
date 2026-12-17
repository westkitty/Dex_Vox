# Contributing to Dex Vox

Verification steps for a checkout, mirroring what CI runs on every pull request
and main push (`.github/workflows/dex-vox-regression.yml`). Fixture checks never
open a microphone, download a model, use a real voice, or talk to a cloud
service; they are not hardware acceptance (see [VOICE-RELEASE.md](VOICE-RELEASE.md)).

## Python suite and lint

Requires Python 3.12+ and NumPy:

```sh
python3 -m unittest discover -s tests -p 'test_*.py'   # the full fixture suite
python3 -m unittest discover -s tests -p test_pilot_startup.py  # startup check only
ruff check .                                            # ruff==0.17.7 (dev group)
```

`ruff` is the only lint dependency; install it with `uv sync` (dev group) or
`python -m pip install 'ruff==0.17.7'`.

## Browser fixtures

Requires Node 22+, Playwright Chromium, and ffmpeg with the flite filter
(the fixture synthesizer):

```sh
npm install playwright@1.62.1 @modelcontextprotocol/sdk@1.32.2
npx playwright install --with-deps chromium
export NODE_PATH="$PWD/node_modules"
export CHROMIUM="$(node -p 'require("playwright").chromium.executablePath()')"
bash scripts/voice_browser_ci.sh                        # default Live Talk journey
bash scripts/voice_browser_ci.sh tests/shelf_browser.cjs  # Voice Shelf UI flow
```

`scripts/voice_browser_ci.sh <test.cjs>` starts a fresh temporary fixture server
per run. Individual journeys in `tests/*_browser.cjs` read `DEX_TEST_URL`; the
fixture they expect is documented at the top of each file and in CAST-DESK.md.

## MCP connector probes

Both probes need the official SDK on `NODE_PATH` (installed above).

```sh
# Full Desk contract: auth boundary, tool list, idempotent render, checksum audio.
export DEX_VOX_MCP_KEY="$(python3 -c 'import secrets; print(secrets.token_urlsafe(40))')"
PYTHONPATH=. python3 tests/mcp_fixture_server.py 4407 &
DEX_TEST_URL=http://127.0.0.1:4407 node tests/mcp.cjs

# Read-only transport fixture rehearsal (see docs/PRIVATE-CONNECTOR-FIXTURE.md).
export DEX_VOX_FIXTURE_KEY="$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')"
python3 -m scripts.private_connector_fixture --ttl 300 &
DEX_VOX_FIXTURE_URL="<printed loopback URL>" \
DEX_VOX_EXPECTED_REHEARSAL_ID="<printed rehearsal ID>" node tests/private_connector_sdk.cjs
```

Keys are throwaway local values for a fixture run only. Never commit them,
reuse them across runs, or paste them into chat.

## Pull requests

Branch from `main`, keep changes scoped, and include tests for behavior
changes. A change is mergeable only when the hosted regression workflow is
green on the exact commit. Keep private data, model weights, recordings, and
machine-specific settings out of Git (see `.gitignore` and README).
