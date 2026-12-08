"""Read-only PCM measurements for a selected original Recording Desk take."""
from array import array
from hashlib import sha256
import math
import sys

from .studio import Problem, RATE, audio_info

# RMS over non-overlapping 10 ms windows, including a shorter final window.
WINDOW = RATE // 100
SILENCE_DB = -50
SILENCE_MEAN_SQUARE = 32768**2 * 10**(SILENCE_DB / 10)


def db(unit_value):
    return round(20 * math.log10(unit_value), 2) if unit_value else None


def measure_take(raw, expected_sha):
    if not isinstance(expected_sha, str) or len(expected_sha) != 64:
        raise Problem("Refresh the scene before inspecting a take.")
    checksum = sha256(raw).hexdigest()
    if checksum != expected_sha:
        raise Problem("The take no longer matches this view. Refresh the scene.")
    n, pcm = audio_info(raw)
    samples = array("h", pcm)
    if sys.byteorder != "little":
        samples.byteswap()
    peak = power = full_scale = quiet_run = quiet_total = longest = leading = 0
    any_loud = False
    for offset in range(0, n, WINDOW):
        frame = samples[offset:offset + WINDOW]
        frame_power = 0
        for sample in frame:
            value = abs(sample)
            peak = max(peak, value)
            full_scale += sample in (-32768, 32767)
            frame_power += sample * sample
        power += frame_power
        count = len(frame)
        if frame_power <= SILENCE_MEAN_SQUARE * count:
            quiet_run += count
            quiet_total += count
            longest = max(longest, quiet_run)
            if not any_loud:
                leading += count
        else:
            any_loud = True
            quiet_run = 0
    return {
        "schema": 1, "sha256": checksum, "samples": n, "sample_rate": RATE,
        "peak_dbfs": db(peak / 32768),
        "rms_dbfs": db(math.sqrt(power / n) / 32768),
        "full_scale_samples": full_scale, "silence_threshold_dbfs": SILENCE_DB,
        "window_samples": WINDOW, "quiet_samples": quiet_total,
        "leading_quiet_samples": leading, "trailing_quiet_samples": quiet_run,
        "longest_quiet_samples": longest,
    }
