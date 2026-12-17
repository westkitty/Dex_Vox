"""The packaged library must import with no cloud credentials.

voice_agent.config used to require DEEPGRAM/GROQ/CARTESIA keys (and python-
dotenv) at import time, which broke every local-only mode of the wheel.
Run in a clean subprocess: no keys in the environment, a working directory
with no .env, and python-dotenv may or may not be installed.
"""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

CONFIG_IMPORT = """
import sys
sys.path.insert(0, sys.argv[1])
import voice_agent.config as config
assert config.DEEPGRAM_API_KEY == "", config.DEEPGRAM_API_KEY
assert config.GROQ_API_KEY == "", config.GROQ_API_KEY
assert config.CARTESIA_API_KEY == "", config.CARTESIA_API_KEY
assert config.DEEPGRAM_ENDPOINTING_MS is None
assert config.LLM_PROVIDER in ("groq", "ollama")
print("ok")
"""


class VoiceAgentConfigTest(unittest.TestCase):
    def test_config_imports_without_cloud_keys(self):
        env = {key: value for key, value in os.environ.items()
               if key not in {"DEEPGRAM_API_KEY", "GROQ_API_KEY", "CARTESIA_API_KEY"}}
        with tempfile.TemporaryDirectory() as scratch:
            result = subprocess.run(
                [sys.executable, "-c", CONFIG_IMPORT, str(ROOT / "src")],
                cwd=scratch, env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("ok", result.stdout)
