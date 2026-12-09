# Compare installed recognizers on the same local audio

This tool does not install a model, change the Live Talk recognizer, record the mic, or send audio anywhere. It measures already installed engines against exactly the same WAVs. Run this separately from Live Talk; benchmarks contend for memory and CPU. No real Small, Turbo, or Parakeet result is supplied with this source.

## Give it a private test folder

Outside the repository, save short recordings as mono PCM16 WAV, 16 kHz, 0.25–15 seconds. Include normal English, Spanish, code-switched sentences, quiet speech, and intentionally difficult names. Transcribe what was actually spoken by hand. Give each WAV a relative path and a unique `clip-NN` ID in `corpus.json`:

```json
[
  {"id":"clip-01","wav":"quiet.wav","expected":"Could you repeat that?","group":"en"},
  {"id":"clip-02","wav":"switch.wav","expected":"Dile a Jay’zen que espere.","critical":["Jay’zen"],"group":"mixed"},
  {"id":"clip-03","wav":"name.wav","expected":"NiAlBu is at the gate.","critical":["NiAlBu"],"group":"names"}
]
```

Groups: `en`, `es`, `mixed`, `names`, `other`. Group is a reporting label, not a language hint. Both MLX Whisper configurations auto-detect language. The metric ignores case/punctuation, treats typographic and plain apostrophes alike, and preserves Spanish accents. Critical phrases need to match as whole consecutive tokens. WER is word edit distance divided by reference words, so extra words can push a score over 100%.

## Run it

Run from the Dex Vox checkout with the Python environment that already has MLX Whisper installed. Replace the example paths with existing private paths; select at least two recognizers. Model directories must contain `config.json` and local weights.

```sh
python3 -m cast_desk.asr_compare "/absolute/private/corpus.json" \
  --whisper-small "/absolute/installed/whisper-small-mlx" \
  --whisper-turbo "/absolute/installed/whisper-large-v3-turbo-mlx" \
  --parakeet-exec "/absolute/path/to/trusted-local-parakeet-adapter" \
  --repetitions 2
```

The Parakeet adapter is a user-selected local executable or wrapper, not the DexDictate app picker. It must accept one final WAV path, use already-installed Parakeet weights with no network, write only the transcript to stdout, and exit nonzero on failure. Use `--parakeet-arg=VALUE` for each extra argument placed before the WAV. The tool never runs the adapter through a shell; it restricts Hugging Face/Transformers to offline mode, but a custom adapter is trusted code and must be independently configured to avoid network access. Leave it out until such an adapter exists.

## Decision rule

- Check paired sample count first. Compare `paired_results` and `paired_groups`, not an apparent WER advantage caused by one engine skipping hard clips. Exit 1 means at least one pair is missing; the JSON still contains results.
- Compare bilingual WER, exact critical-term hits, p50/p95 and real-time factor. Keep the current choice if the challenger doesn't improve the relevant mistakes at acceptable latency.
- First invocation timing is isolated by default. The Parakeet process timing includes its invocation on every clip; a wrapper connected to an already running local recognizer measures a different path from one that reloads weights each time. Timing is audio-to-text adapter elapsed time, not mic-to-audible-reply latency.
- Do not commit the private corpus, recording, transcript, or local result. The emitted report has counts, timings, and supplied opaque clip IDs only. The automated tests cover scoring and all three adapter boundaries with local fixtures; they are not hardware or model quality evidence.


## Paired check for Live Talk spelling hints

This separate local check compares the exact same clips with spelling hints off and on through the same installed MLX recognizer. Prepare an owner-approved corpus containing both target names and ordinary speech, then use `python3 -m scripts.asr_vocabulary_bench --help` from the existing recognizer environment. Pass pinned digests for the approved corpus, each clip and the existing model files. The worker cannot download a model or change an app preference. Output reports aggregate recognition and timing only; no audio, reference words, or recognized text is printed. A synthetic run verifies the evaluator, not the quality of the installed model.
