import hashlib
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from cast_desk import persona_portrait as portrait

PNG = b"\x89PNG\r\n\x1a\nsynthetic-pinned-portrait"

class PersonaPortraitTests(unittest.TestCase):
    def test_absent_tampered_wide_permissions_and_symlink_fail_closed(self):
        with tempfile.TemporaryDirectory() as tmp, patch.multiple(
            portrait, SIZE=len(PNG), SHA256=hashlib.sha256(PNG).hexdigest()
        ):
            root = Path(tmp)
            path = root / portrait.FILENAME
            self.assertIsNone(portrait.magistrate(root))
            path.write_bytes(PNG)
            path.chmod(0o600)
            self.assertEqual(portrait.magistrate(root), PNG)
            path.chmod(0o644)
            self.assertIsNone(portrait.magistrate(root))
            path.chmod(0o600)
            path.write_bytes(PNG[:-1] + b"!")
            self.assertIsNone(portrait.magistrate(root))
            path.unlink()
            other = root / "other.png"
            other.write_bytes(PNG)
            other.chmod(0o600)
            path.symlink_to(other)
            self.assertIsNone(portrait.magistrate(root))
            path.unlink()
            os.mkfifo(path, 0o600)
            self.assertIsNone(portrait.magistrate(root))
