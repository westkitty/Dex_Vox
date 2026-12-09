# Private browser timing lab

This is a fixture-only bench, not a production route or a voice-model approval. Use a disposable Chromium profile. The harness starts a nonce-protected loopback server, one explicitly prepared resident recognition worker, and a fresh browser. Chromium's **fake capture device** reads only the temporary synthetic WAV. It never uses a physical microphone, and the bench ends before confirming text or playing a reply. No transcript, audio content, path, nonce, or model identifier is printed in the result.

## Standard-library provider

From the repository root, using an already installed compatible Playwright/Chromium:

```sh
NODE_PATH="<existing-playwright-node-modules>" CHROMIUM="<existing-chromium>" \
  node tests/caption_resident_timing_browser.cjs
```

Runs a deterministic 3-second tone using the warm standard-library fixture. It tests the actual browser AudioWorklet, private caption transport, local rendering, final review and qualified process cleanup without measuring speech recognition.

## Optional native provider, by explicit operator choice

Use the existing Apple Silicon MLX Python, the already verified local model directory and its exact configuration and NPZ checksums, and an independently authorized, reproducible **3–5 second, 16 kHz mono PCM16 synthetic speech WAV**. There is no installation, fallback, automatic model selection, or private mic capture.

```sh
PYTHON="<existing-MLX-venv-python>" NODE_PATH="<existing-playwright-node-modules>" \
CHROMIUM="<existing-chromium>" node tests/caption_resident_timing_browser.cjs \
  --native --authorized-synthetic-fixture \
  --model-dir "<exact-pinned-local-model-directory>" \
  --config-sha256 "<existing-config-sha256>" --weights-sha256 "<existing-weights-sha256>" \
  --fixture-wav "<exact-approved-synthetic-wav>" --fixture-sha256 "<fixture-sha256>"
```

The native implementation retains the resident worker's network-denial, read-only, and verified no-descendant restrictions. The Python supervisor creates fixture-only temporary files and closes the exact owned worker before reporting success. External page requests are blocked; the only nonce exception is the host-checked inert `capture.js` source, required by Chromium’s AudioWorklet script loader. Missing admissions, audio/DOM boundaries, wrong scope, or unverifiable cleanup fail the lab instead of producing a summary.

## Interpretation

- **Onset** is the browser delivery timestamp of the first of three consecutive 20 ms AudioWorklet messages over the fixture's RMS threshold. It is not first air pressure at a microphone.
- **Partial** first becomes visible/hit-testable in the viewport. A second animation-frame callback confirms it had a render opportunity before the final voiced frame. This does not measure physical display output.
- **Final** is the separate whole-utterance result in the private, still-unapproved review form. Metrics split the silence wait before utterance submission from post-submit recognition/review latency.
- Wall timings include browser capture and transport; the resident's own round trips are also reported separately. This verifies timing and separation on a single synthetic scenario, not transcript quality across speakers, physical mic/echo performance, or GPU quiescence.
