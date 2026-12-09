# Integrated native-caption acceptance (private lab only)

The app's native caption opt-in defaults to off. At present a configured
Hugging Face snapshot with symlinked `config.json` or `weights.npz` cannot
enable it. A verified sibling cache blob is still a symlink, not the regular
pinned model layout the native supervisor admits.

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

For acceptance only, an operator can supply an **already authorized isolated
regular-file clone of the exact local cache blobs**. Check both hashes after
cloning. Keep the original canonical configuration, cache, model service, and
installed app unchanged. Do not point the active service at a temporary lab
directory. This harness does not create, download, repair, or install model
assets. Enabling the product later requires a separately approved regular
model location, or a separately verified implementation that safely pins the
exact link and its blob in both the supervisor and child.

## Private integrated recognition check

Use an explicitly approved **4–5 second 16 kHz mono PCM16 synthetic English
speech WAV** and supply its exact checksum. This command starts a temporary,
nonce-scoped loopback app; the opt-in environment is set only inside that
isolated process and temporary database.

```sh
"<existing-MLX-venv-python>" -m scripts.native_caption_integration_lab acceptance \
  --model-dir "<exact-isolated-regular-clone-directory>" \
  --config-sha256 "<config-sha256>" --weights-sha256 "<weights-sha256>" \
  --authorized-synthetic-fixture \
  --fixture-wav "<absolute-synthetic-wav>" --fixture-sha256 "<fixture-sha256>"
```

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
