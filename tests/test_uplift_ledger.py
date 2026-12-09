"""Keep the status counts in the upgrade ledger tied to its exact 80 rows."""
from collections import Counter
from pathlib import Path
import re
import unittest

class UpliftLedgerTest(unittest.TestCase):
    def test_fully_enumerated_rows_and_synced_tally(self):
        ledger=(Path(__file__).resolve().parents[1]/"docs/UPLIFT-LEDGER.md").read_text(encoding="utf-8")
        rows=re.findall(r"^\| ((?:U|E)?\d+) \| [^|]+ \| (verified|implemented|pending) \|",ledger,re.M)
        expected={*(f"U{i:02d}" for i in range(1,21)),*(f"E{i:02d}" for i in range(1,21)),*(str(i) for i in range(41,81))}
        self.assertEqual(len(rows),80)
        self.assertEqual({key for key,_ in rows},expected,"A status row is missing or duplicated.")
        tally=Counter(status for _,status in rows)
        headline=re.search(r"Current source tally: \*\*(\d+) verified\*\*, "
                           r"\*\*(\d+) implemented with acceptance still open\*\*, \*\*(\d+) pending\*\*",ledger)
        self.assertIsNotNone(headline)
        self.assertEqual(tuple(map(int,headline.groups())),tuple(tally[s] for s in ("verified","implemented","pending")))
