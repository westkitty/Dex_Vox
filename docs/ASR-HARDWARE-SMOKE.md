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
