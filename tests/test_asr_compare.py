import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
import wave

from cast_desk.asr_compare import Engine, InvalidBenchmark, compare, distance, read_cases, words


def make_wav(path: Path, sample_rate=16_000):
    with wave.open(str(path), "wb") as wav:
        wav.setparams((1, 2, sample_rate, 0, "NONE", "not compressed"))
        wav.writeframes(bytes(sample_rate * 2))


class ASRCompareTests(TestCase):

    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.path = self.root / "test-corpus.json"
        make_wav(self.root / "private-name.wav")
        make_wav(self.root / "other.wav")
        self.entries = [
            {"id": "clip-01", "wav": "private-name.wav", "expected": "Hola Jay’zen, buenas tardes.",
             "critical": ["Jay'zen"], "group": "mixed"},
            {"id": "clip-02", "wav": "other.wav", "expected": "NiAlBu attends", "critical": ["NiAlBu"], "group": "names"},
        ]
        self.write_manifest()

    def write_manifest(self):
        self.path.write_text(json.dumps(self.entries), encoding="utf-8")

    def test_word_scoring_handles_case_apostrophes_accents_and_insertions(self):
        self.assertEqual(words("NIAlBu, ¡JAY’ZEN!  ¿Qué?"), ("nialbu", "jay'zen", "qué"))
        self.assertEqual(distance(words("a b c"), words("a x c d")), 2)
        self.assertEqual(distance(words("a b c"), words("")), 3)

    def test_same_wavs_paired_and_no_transcript_in_report(self):
        cases = read_cases(self.path)
        logs = {}
        def engine(name, texts):
            log = logs.setdefault(name, [])
            def decode(wav):
                log.append(wav)
                if texts[wav.name] is None:
                    raise RuntimeError("PRIVATE FAILURE including someone’s transcript")
                return texts[wav.name]
            return Engine(name, "fixture", decode)
        a = engine("whisper-small", {"private-name.wav": "Hola Jasmine buenas tardes", "other.wav": "nialbu attends"})
        b = engine("whisper-turbo", {"private-name.wav": "Hola Jay'zen buenas tardes", "other.wav": "NiAlBu attends"})
        c = engine("parakeet", {"private-name.wav": "Hola Jay’zen buenas tardes", "other.wav": None})
        t = iter(i / 8 for i in range(100))
        report = compare(cases, [a, b, c], repetitions=2, clock=lambda: next(t))
        self.assertEqual(logs["whisper-small"], logs["whisper-turbo"])
        self.assertEqual(logs["whisper-small"], logs["parakeet"])
        self.assertEqual(report["paired_samples"], 2)
        self.assertEqual(report["engines"]["whisper-small"]["paired_results"]["wer"], .25)
        self.assertEqual(report["engines"]["whisper-turbo"]["paired_results"]["wer"], 0)
        self.assertEqual(report["engines"]["parakeet"]["all_results"]["failed"], 2)
        self.assertEqual(report["engines"]["parakeet"]["all_results"]["p95_seconds"], .125)
        self.assertEqual(report["engines"]["parakeet"]["paired_groups"]["names"]["scored_words"], 0)
        self.assertEqual(report["engines"]["whisper-turbo"]["all_results"]["critical_hits"], 4)
        serialized = json.dumps(report).lower()
        for text in ("jay", "nialbu", "private-name", "hola", "private failure"):
            self.assertNotIn(text, serialized)

    def test_read_cases_rejects_escape_wrong_rate_duplicate_and_critical_absence(self):
        for key, value in (("wav", "../wrong.wav"), ("wav", "other.wav"),
                           ("critical", ["absent"]), ("id", "speaker name")):
            with self.subTest(key=key, value=value):
                original = self.entries[0][key]
                self.entries[0][key] = value
                self.write_manifest()
                with self.assertRaises(InvalidBenchmark):
                    read_cases(self.path)
                self.entries[0][key] = original
        self.write_manifest()
        make_wav(self.root / "other.wav", 8000)
        with self.assertRaisesRegex(InvalidBenchmark, "16 kHz"):
            read_cases(self.path)

    def test_cli_runs_all_three_adapters_and_ignores_debug_echo(self):
        for name in ("small", "turbo"):
            model = self.root / name
            model.mkdir()
            (model / "config.json").write_text("{}")
            (model / "weights.npz").touch()
        fixture_output = """
from pathlib import Path
def get_text(wav_path):
    return "Hola Jay'zen buenas tardes" if Path(wav_path).name == "private-name.wav" else "NiAlBu attends"
"""
        (self.root / "mlx_whisper.py").write_text(fixture_output + """
import os
def transcribe(path, path_or_hf_repo, **kwargs):
    assert os.environ.get("HF_HUB_OFFLINE") == "1"
    assert Path(path_or_hf_repo).name in ("small", "turbo")
    print("PRIVATE audio debug")
    return {"text": get_text(path)}
""")
        command_script = self.root / "fake-parakeet"
        command_script.write_text("#!" + sys.executable + "\nimport sys\n" + fixture_output + """
assert sys.argv[1] == "literal arg with spaces"
print(get_text(sys.argv[-1]))
""")
        command_script.chmod(0o700)
        result = subprocess.run(
            [sys.executable, "-m", "cast_desk.asr_compare", str(self.path),
             "--whisper-small", str(self.root/"small"), "--whisper-turbo", str(self.root/"turbo"),
             "--parakeet-exec", str(command_script), "--parakeet-arg=literal arg with spaces"],
            check=True, capture_output=True, text=True,
            env={**os.environ, "PYTHONPATH": str(self.root)})
        report = json.loads(result.stdout)
        self.assertEqual(report["paired_samples"], 2)
        self.assertEqual(set(report["engines"]), {"whisper-small", "whisper-turbo", "parakeet"})
        self.assertNotIn("PRIVATE", result.stdout + result.stderr)
