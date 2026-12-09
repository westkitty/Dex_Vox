# Integrated native-caption acceptance (private lab only)

The app's native caption opt-in defaults off. When the host is explicitly
opted in with both exact SHA-256 digests, a canonical Hugging Face snapshot
can use a temporary regular-file lease for existing Whisper assets. No
canonical config, model/cache files, dependencies, or launch policy change.

## Read-only layout check

From the isolated candidate checkout:

```sh
"<existing-MLX-venv-python>" -m scripts.native_caption_integration_lab inspect \
  --model-dir "<exact-canonical-configured-model-folder>"
```

Pass `--config-sha256` and `--weights-sha256` together for an exact read-only
checksum check. The output contains asset type and verification booleans but
does not disclose paths, names of resolved blobs, or checksums. A recognized
snapshot link with both correct hashes still gives `requires_regular_staging`.

Only the selected existing canonical snapshot's exact
`../../blobs/<hex-name>` symlinks to regular sibling blobs are eligible;
the revision directory is also hex-named. The repo blob can itself be
an owner-owned symlink to `../../blobs/<shared-ID-prefix>/<shared-64-hex-ID>`
in the adjacent shared store, only from a 64-hex repository object ID.
The two IDs can differ and neither is treated as the independently supplied
content SHA-256. Both link identities are checked before and after staging;
further hops are refused. The app creates no staging files
during discovery/read-only preflight. After an explicitly authorized
caption-only start, it prepares a same-volume APFS copy-on-write clone
from each open source descriptor into a private 0700 temporary directory.
It checks both cloned digests before passing the 0400 regular files to the
unchanged sandboxed resident worker, which independently checks the pins.
No copy/hard-link/download fallback is attempted. Where APFS cloning is
unsupported, startup fails with the microphone off.

Normal close, setup failure/cancellation or application shutdown retire the
worker and remove the scratch lease; an uncertain reap keeps the host
quarantined. Abruptly killing the host cannot promise immediate cleanup:
any orphan contains only private cloned model weights, never audio or text,
and lives under the host's temporary root, not the model cache.

## Private integrated recognition check

Use an explicitly approved **4–5 second 16 kHz mono PCM16 synthetic English
speech WAV** and supply its exact checksum. This command starts a temporary,
nonce-scoped loopback app; the opt-in environment is set only inside that
isolated process and temporary database.

```sh
"<existing-MLX-venv-python>" -m scripts.native_caption_integration_lab acceptance \
  --model-dir "<exact-canonical-configured-model-folder>" \
  --require-cache-lease \
  --config-sha256 "<config-sha256>" --weights-sha256 "<weights-sha256>" \
  --authorized-synthetic-fixture \
  --fixture-wav "<absolute-synthetic-wav>" --fixture-sha256 "<fixture-sha256>"
```

Omit `--require-cache-lease` only for the separate, already-regular model case.
With this flag, the receipt requires runtime evidence of the private regular
lease and its absence after close, not just the inspected source layout.

This requires native Apple Silicon admission, proved sandbox restrictions,
approved model bytes, server-side private caption admission before any
audio, an observable partial before the complete utterance, fresh whole-turn
review, rejection of unpresented confirmation, and clean owned-worker
teardown. The checked test doubles provide only approved cast authorization
and local catalog metadata. No model reply or voice synth output is permitted.

Measurements use a simulated file clock through the actual HTTP routes.
They are not physical microphone timing, native browser UI acceptance, or
acceptance of any installed user's voice. No transcript or synthetic audio
is printed or retained by the harness.
