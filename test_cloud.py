import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import cloud_monitor as cm

OLD = {"title": "Old TGT select panel", "url": "https://example.org/old.pdf"}
NEW = {"title": "Junior Secretariat Assistant select panel", "url": "https://example.org/jsa.pdf"}
GENERIC = {"title": "Submission of preferences", "url": "https://example.org/general.pdf"}


class CloudTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "seen.json"
        self.path.write_text(json.dumps(dict(initialized=False, seen=[], failures=0, failure_alerted=False)))
        for name, value in [("STATE", self.path), ("log", None), ("telegram", None), ("time", None)]:
            p = patch.object(cm, name, value) if name == "STATE" else patch.object(cm, name)
            result = p.start()
            self.addCleanup(p.stop)
            if name == "telegram":
                self.send = result
        self.fetcher = patch.object(cm, "fetch")
        self.fetch = self.fetcher.start()
        self.addCleanup(self.fetcher.stop)

    def check(self, entries, mode="all"):
        self.fetch.return_value = entries
        return cm.scan(mode)

    def test_first_run_and_duplicate(self):
        self.check([OLD])
        self.assertIn("monitoring started", self.send.call_args.args[0])
        self.send.reset_mock()
        self.check([OLD, NEW])
        self.assertIn("New JSA notice", self.send.call_args.args[0])
        self.send.reset_mock()
        self.check([NEW, OLD])
        self.send.assert_not_called()

    def test_general_mode(self):
        self.check([OLD])
        self.send.reset_mock()
        self.check([OLD, GENERIC])
        self.assertIn("general notice", self.send.call_args.args[0])

    def test_jsa_only(self):
        self.check([OLD], "jsa")
        self.send.reset_mock()
        self.check([OLD, GENERIC], "jsa")
        self.send.assert_not_called()

    def test_failed_alert_retries(self):
        self.check([OLD])
        self.send.side_effect = RuntimeError("Telegram failed")
        with self.assertRaises(RuntimeError):
            self.check([OLD, NEW])
        self.assertNotIn(cm.identity(NEW), cm.load_state()["seen"])
        self.send.side_effect = None
        self.check([OLD, NEW])
        self.assertIn(cm.identity(NEW), cm.load_state()["seen"])

    def test_failure_warning_and_recovery(self):
        self.check([OLD])
        self.send.reset_mock()
        self.fetch.side_effect = RuntimeError("Website unavailable")
        for _ in range(4):
            self.assertEqual(cm.scan("all"), 1)
        self.assertEqual(self.send.call_count, 1)
        self.assertIn("3 consecutive", self.send.call_args.args[0])
        self.fetch.side_effect = None
        self.check([OLD])
        self.assertIn("recovered", self.send.call_args.args[0])
        self.assertEqual(cm.load_state()["failures"], 0)


if __name__ == "__main__":
    unittest.main()
