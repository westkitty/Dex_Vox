# Offline ASR smoke test: Apple Silicon M4

On 2026-12-09 the existing local MLX Whisper 0.4.3 model on an Apple Silicon M4 decoded a neutral 5.870-second synthetic English fixture. The release used was `f4be27398343134c88267a9864df890e47e2c1c3`. There were no active calls, recording jobs, model preparations or rehearsals. No user recordings or saved voices were involved.

The opt-in `scripts/mlx_hardware_acceptance.py` probe verified the exact inputs and an effective network deny sandbox. The existing model artifacts were read from their resolved local paths and cloned into temporary regular files, then byte-verified. The installed cache was unchanged. These are decode times, not round-trip call latency.

| Test | Input duration | Decode | Result |
| --- | ---: | ---: | --- |
| Whole turn, cold | 5.870 s | 414 ms | 0 errors out of 16 reference words |
| Whole turn, warm | 5.870 s | 243 ms | 0 errors out of 16 |
| Repeated prefix | 1.500 s | 177 ms | 5 output words |
| Repeated prefix | 2.500 s | 202 ms | 8 output words |
| Repeated prefix | 3.500 s | 221 ms | 12 output words |
| Final whole turn | 5.870 s | 241 ms | 0 errors out of 16 |

A separate native-call boundary cancellation sample confirmed the worker was reaped, its pipe reached EOF, and no stale event was delivered. This does not prove GPU quiescence.

**Production streaming remains off.** The lab repeats bounded prefixes rather than using a native streaming decoder. One clean English fixture does not certify partial-text accuracy, real microphone timing, noise or echo, names and accents, Spanish, or sustained use. Next, run varied fixtures with pinned audio, compare against the whole-turn baseline, then validate streaming and cancellation through the actual microphone path before enabling it.

## Spanish read-speech check

On Apple Silicon M4, the same installed MLX Whisper 0.4.3 and local Whisper Small artifacts ran in a separately launched deny-network worker. The 7.680-second Spanish clip gave 0 word edits out of 15 on cold, warm and fresh final decodes (410, 257 and 257 ms respectively). Its 1.5, 2.5 and 3.5-second prefixes took 172, 177 and 196 ms and returned 3, 4 and 9 words respectively; those prefixes were counted, not scored. At the separate cancellation boundary the child was reaped, its pipe closed, and no late event escaped. GPU quiescence was not measured. These are single-recording lab observations, not live captions, Spanish microphone support, spoken translation, diarization or mic-to-ear latency.

Fixture: Alexis Conneau et al., [FLEURS](https://huggingface.co/datasets/google/fleurs), es_419 test sentence 1770 and utterance 7285658688146080595, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). The [PodScripter test fixture](https://huggingface.co/datasets/podscripter-project/test-fixtures/blob/6e1c1eced6e68bb35b1f1d89c56478229201a2f7/es/fleurs_es_419_test_7285658688146080595.wav) was extracted and converted by that publisher to mono signed 16-bit PCM at 16 kHz, without trimming; used here unchanged. SHA-256 `9dc159a02ad706936a0af3a69f78a5afb37686e27e8e05ceecdabcd8e31185e2`. The publisher manifest and the FLEURS dataset row identify the same utterance and transcript. No audio is included in this repository. Select it explicitly with `--fixture-language es` on the offline lab command. Demo speech and owner recordings are not accepted.

## Live text translation and experimental caption-process timing

The production text-only translation route on build `335cf2b` used the configured pinned local Ollama model for one neutral example in each direction. English to Spanish preserved five required content anchors (22,882 ms for the first request); Spanish to English preserved four anchors (913 ms immediately afterward). Both outputs were read for meaning. No microphone, voice, conversation state, or external model service was used. This does not establish general translation quality, spoken translation or a real-time latency target.

A separately staged prefix-process adapter used the exact installed Whisper Small MLX artifacts with synthetic English audio. Fresh processes produced nonempty drafts at prefix lengths of 1.5, 2.5 and 3.5 seconds (1,906, 1,775 and 1,796 ms wall time; 5, 8 and 12 words). Each passed the same four-word anchor check. Unlike the warm in-process figure above, these times include subprocess startup. A cancellation requested at 160 ms failed closed at cleanup verification; it did not return a draft or allow a serial retry. No production user data or call was active, and no feature was enabled. Do not promote this adapter on successful recognition alone: diagnose native cleanup and measure warmed resident behavior before changing the live path.

The second cancellation experiment reproduced the failure with a redacted cleanup report: TERM sent, grace and final response pipe both reached EOF, and the owned leader was reaped as terminated. The redundant group KILL returned permission denied. No call or model setting changed. An independently tested tighter Darwin profile denied a new fork; this observation does not yet prove the actual worker has no descendants, and generic group cleanup continues to fail closed for permission errors. Keep the candidate disabled.

The native-only single-process experiment then demonstrated effective denial of both fork and spawn before PCM was accepted. One deliberate post-admission cancellation returned no text, reached EOF, reaped the directly owned worker and verified cleanup in 11 ms (461 ms wall time including the deliberate 250 ms delay); a serial retry returned the expected prefix in 1,746 ms. An intentional pre-admission cancellation admitted no PCM and still used strict group cleanup; group KILL again reported permission denied despite eventual EOF and reap. Fresh prefix timings remained 1,736–1,787 ms, before adding up to 3.5 seconds of capture. Neither the successful cancellation cut nor accurate fresh-process output is sufficient for live captions. Keep it disabled until resident-worker, early-cancel, resource and end-to-end timing acceptance.

## Prepared resident MLX worker with file-fed capture pacing

On the same M4, a separately staged process first proved network, file-write, fork and spawn denial; then it prepared the pinned model using neutral zero samples. The actual language fixture starts only after ready. The worker is reused across prefixes and the independent full final behind bounded single-request framing. It has no Dex Vox runtime or microphone wiring.

| Single local fixture | Explicit prep | First result from simulated capture onset | Three warm prefix round trips | Fresh final after simulated capture end |
|---|---:|---:|---:|---|
| Neutral English synthetic speech, 4.87 s | 1,677 ms | 1,785 ms | 207 / 226 / 243 ms | 273 ms, 0/16 word edits |
| Same exact FLEURS Spanish test WAV above, 7.68 s | 1,664 ms | 1,858 ms | 208 / 196 / 220 ms | 301 ms, 0/15 word edits |

One post-ready timing cut in each run discarded all tentative output, retired the worker before next input and required explicit serial preparation (299 / 276 ms overall cancellation; approximately 1.7 s to prepare again). The exact native compute phase at cancellation was not measured. The synthetic capture clock is not AudioWorklet delivery or screen paint. These numbers support trying the resident pipeline in an isolated browser fixture; they do not justify enabling installation.
