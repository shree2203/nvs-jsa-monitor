"""Offline checks. Uses a local simulated popup, never the live site."""
import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


import nvs_jsa as monitor


def item(title, url=""):
    return {"title": title, "url": url}


class MonitorTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        out = contextlib.redirect_stdout(io.StringIO())
        out.__enter__()
        self.addCleanup(out.__exit__, None, None, None)

    def test_keywords(self):
        for title in ("Junior Secretariat Assistant (HQ/RO)", "JSA (JNV cadre)",
                      "J. S. A. result", "J.S.A.", "Jr. Sectt. Asst.",
                      "Junior Secretarial Assistant", "कनिष्ठ सचिवालय सहायक", "जे.एस.ए.",
                      "Jr. Secretariat Assistant", "JSA2025"):
            with self.subTest(title=title):
                self.assertTrue(monitor.is_jsa(item(title)))
        self.assertTrue(monitor.is_jsa(item("Panel", "https://example.org/NVS_JSA_2025.pdf")))
        for title in ("TGT Recruitment", "PGT select panel", "JSAmerica", "Senior Secretariat Assistant",
                      "Transfer drive 2027", "Results of non-teaching posts"):
            self.assertFalse(monitor.is_jsa(item(title)))

    def test_baseline_new_update_reorder_restart(self):
        old = item("JSA result", "https://example.org/a.pdf")
        new = item("JSA result", "https://example.org/b.pdf")
        other = item("TGT computer science")
        self.assertEqual(monitor.record([old], self.folder), [])
        self.assertEqual(monitor.record([old, other], self.folder), [])
        self.assertEqual(monitor.record([new, old, other], self.folder), [new])
        self.assertEqual(monitor.record([other, new, new], self.folder), [])
        self.assertEqual(monitor.record([item("JSA   RESULT", old["url"] + "?ts=56")], self.folder), [])
        revised = item("Revised JSA result", new["url"])
        self.assertEqual(monitor.record([revised], self.folder), [revised])
        self.assertEqual((self.folder / "alerts.txt").read_text().count("IST]"), 2)
        self.assertEqual(len(json.loads((self.folder / "seen.json").read_text())), 4)

    def test_general_notice_mode(self):
        monitor.record([item("Admission schedule")], self.folder, True)
        more = item("Notice about submission of preferences")
        self.assertEqual(monitor.record([more], self.folder, True), [more])

    def test_error_leaves_state_unchanged(self):
        monitor.record([item("JSA document verification")], self.folder)
        old = (self.folder / "seen.json").read_bytes()
        with self.assertRaises(ValueError):
            monitor.record([], self.folder)
        self.assertEqual(old, (self.folder / "seen.json").read_bytes())

    def test_failed_fetch_is_not_a_negative_result(self):
        with patch.object(monitor, "HERE", self.folder), patch.object(monitor, "fetch", side_effect=RuntimeError("HTTP 503")), patch("sys.argv", ["nvs_jsa.py", "--once"]):
            self.assertEqual(monitor.main(), 1)
        self.assertFalse((self.folder / "seen.json").exists())

    def test_loop_and_backoff(self):
        with patch.object(monitor, "HERE", self.folder), patch.object(monitor, "fetch", side_effect=[RuntimeError("timeout"), RuntimeError("timeout"), [item("TGT panel")]]), patch("sys.argv", ["nvs_jsa.py", "--minutes", "15", "--no-popup"]), patch("time.sleep", side_effect=[None, None, KeyboardInterrupt]) as sleep:
            with self.assertRaises(KeyboardInterrupt):
                monitor.main()
        self.assertEqual([x.args[0] for x in sleep.call_args_list], [900, 1800, 900])


# A simulated HTML fixture based on the screenshot, with synthetic test entries.
POPUP = """
<main>JSA archived story outside the popup</main>
<div role="dialog"><div><button aria-label="Close important notices"><svg></svg></button>
<h2>Important Notices</h2>
<p>Click the links below to view the latest notices.</p></div>
<div><span>Red: External Link</span><span>Blue: PDF Document</span></div>
<div class="scroll">%s</div><button>OK</button></div>
"""
SAMPLE = """
<div><svg></svg><span>Submission of preferences by selected candidates for allotment of JNVs</span></div>
<a href="/panel.pdf"><span>Select Panel for the post of Trained Graduate Teacher (Computer Science)</span></a>
<button><span>Junior Secretariat Assistant (HQ/RO) selection panel</span></button>
<div>Annual Transfer Drive 2027</div>
<a href="file/JSA_result.pdf">Download the final panel</a>
"""


class BoardTest(unittest.TestCase):
    def test_mixed_rows_and_relative_links(self):
        rows = monitor.parse_board(POPUP % SAMPLE, "https://example.org/nvs/")
        self.assertEqual(len(rows), 5, rows)
        self.assertEqual(len(list(filter(monitor.is_jsa, rows))), 2)
        self.assertIn(item("Download the final panel", "https://example.org/nvs/file/JSA_result.pdf"), rows)

    def test_delayed_loading(self):
        class SimulatedPage:
            url = "https://example.org/"
            elapsed = 0

            def content(self):
                if self.elapsed < 1:
                    return '<div id="root"></div>'
                if self.elapsed < 2:
                    return POPUP % "Loading..."
                return POPUP % SAMPLE

            def wait_for_timeout(self, ms):
                self.elapsed += ms / 1000

        page = SimulatedPage()
        with patch("time.monotonic", side_effect=lambda: page.elapsed):
            self.assertEqual(len(monitor.read_board(page, timeout=8)), 5)
            self.assertGreaterEqual(page.elapsed, 4)

    def test_missing_or_empty_modal(self):
        for markup in ("<body>Service unavailable</body>", POPUP % "Loading...",
                       POPUP % '<div style="display: none;">JSA old result 2025</div>',
                       '<div id="root"></div>', POPUP % "", POPUP % "No notices available"):
            self.assertEqual(monitor.parse_board(markup), [], markup)

    def test_text_only_without_dialog_role(self):
        markup = '<section><div><h3>Important Notices</h3></div><div><div><svg></svg>J.S.A. selection panel</div></div></section>'
        self.assertEqual(monitor.parse_board(markup), [item("J.S.A. selection panel")])

    def test_hindi(self):
        rows = monitor.parse_board("""<section>
          <h2>महत्वपूर्ण सूचनाएँ</h2>
          <p>कनिष्ठ सचिवालय सहायक के लिए चयन सूची</p></section>""")
        self.assertEqual(len(rows), 1)
        self.assertTrue(monitor.is_jsa(rows[0]))

    def test_untrusted_href_and_duplicate_rows(self):
        rows = monitor.parse_board(POPUP % ('<a href="javascript:void(0)">JSA shortlist</a>' * 2))
        self.assertEqual(rows, [item("JSA shortlist")])


if __name__ == "__main__":
    unittest.main(verbosity=2)
