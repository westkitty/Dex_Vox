# Optional on-host caption preview

This is an owner operation on the Mac that already runs Dex Vox. It is not a
new network control, service or model installation. Caption availability
defaults off; enabling host availability does **not** turn on captions in a
conversation. That checkbox starts unchecked every new browser session,
and microphone capture still requires that visitor's authorized Start.

Using the checkout bound to the intended service and existing MLX venv:

```sh
"<exact-existing-venv-python>" -m cast_desk.native_caption_preference enable \
  --data "<existing-exact-private-Dex-Vox-data-directory>" \
  --model-dir "<exact-existing-canonical-configured-model-folder>" \
  --config-sha256 "<approved-config-content-sha256>" \
  --weights-sha256 "<approved-weights-content-sha256>"
```

This requires Apple Silicon, an existing owner-controlled 0700 data
directory without a nonempty macOS ACL and its existing owner-only
studio database, and exact checksums from the approved model. The database
is neither opened by this command nor modified. The command modifies only one private 0600 preference
file, atomically creates it without overwriting anything, and does not edit
permissions on any pre-existing files. It does not claim recognition or
live availability from the CLI output alone.

Once this compatible source is running, reload Dex Vox in a browser to
show current availability. In Live Talk, choose Private conversation and
**Preview words while I speak** before Start. Read-only local verification
is the existing `GET /api/cast` on the exact loopback port and its
`caption_preview_available` boolean; inspect only that boolean. With the
owner record removed the next browser refresh hides the option. The
command does not initiate audio, and turning the setting off does not stop
an already-authorized conversation: use **End** to stop it. Stop a starting
conversation by clearing the setting before it finishes preparation.

```sh
"<exact-existing-venv-python>" -m cast_desk.native_caption_preference disable \
  --data "<existing-exact-private-Dex-Vox-data-directory>"
```

The existing explicit `DEX_VOX_NATIVE_CAPTION_PREVIEW` environment setting
takes precedence (including an explicit off value). The record controls
only the owner path when that variable is absent. This command neither
modifies nor overrides a legacy environment setting. A host that cannot
verify worker reaping still requires the existing manual recovery path.
