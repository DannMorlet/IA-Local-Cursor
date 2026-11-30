from __future__ import annotations

import base64
import hashlib
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from matick_cloud.graffiti_bridge import GraffitiBridge, GraffitiError, GraffitiUnavailable


class GraffitiBridgeTests(unittest.TestCase):
    def test_query_passes_user_text_as_a_single_argument(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            bridge = GraffitiBridge(Path(directory))
            with patch.object(bridge, "_run", return_value="resultado") as run:
                self.assertEqual(bridge.query("auth flow"), "resultado")
            run.assert_called_once_with(
                ["query", "auth flow"],
                timeout=60,
                output_limit=bridge.MAX_RESULT_BYTES,
            )

    def test_query_rejects_empty_or_oversized_input(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            bridge = GraffitiBridge(Path(directory))
            with self.assertRaises(ValueError):
                bridge.query("  ")
            with self.assertRaises(ValueError):
                bridge.query("x" * (bridge.MAX_QUERY_CHARS + 1))

    def test_missing_executable_is_reported(self) -> None:
        with tempfile.TemporaryDirectory() as directory, patch(
            "matick_cloud.graffiti_bridge.shutil.which", return_value=None
        ), patch.dict(os.environ, {"LOCALAPPDATA": directory}):
            bridge = GraffitiBridge(Path(directory))
            with self.assertRaises(GraffitiUnavailable):
                bridge.query("auth flow")

    def test_map_ticket_is_single_use_and_keeps_selected_theme(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            bridge = GraffitiBridge(Path(directory))
            ticket, expires = bridge.issue_map_ticket("dark")

            self.assertEqual(expires, bridge.MAP_TICKET_TTL_S)
            self.assertEqual(bridge.consume_map_ticket(ticket), "dark")
            self.assertIsNone(bridge.consume_map_ticket(ticket))

    def test_expired_map_ticket_cannot_be_used(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            bridge = GraffitiBridge(Path(directory))
            with patch("matick_cloud.graffiti_bridge.time.monotonic", return_value=10):
                ticket, _ = bridge.issue_map_ticket("light")
            with patch("matick_cloud.graffiti_bridge.time.monotonic", return_value=71):
                self.assertIsNone(bridge.consume_map_ticket(ticket))

    def test_map_document_uses_matick_colors_and_keeps_scripts_restricted(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            map_path = Path(directory) / ".graffiti" / "map.html"
            map_path.parent.mkdir()
            map_path.write_text(
                '<!doctype html><html><head><meta http-equiv="Content-Security-Policy" '
                'content="default-src \'none\'; script-src \'sha256-abc=\' \'sha256-def=\'; '
                'style-src \'sha256-style=\'"></head><body><div class="panel"></div>'
                '<canvas id="c"></canvas><script>ctx.fillStyle="#0b0f17";'
                'ctx.fillStyle="#e6edf3";</script></body></html>',
                encoding="utf-8",
            )
            bridge = GraffitiBridge(Path(directory))

            document, policy = bridge.map_document("light")

            self.assertNotIn("http-equiv=\"Content-Security-Policy\"", document)
            self.assertIn("background:#fffef9", document)
            self.assertIn("rgba(255,253,247,.97)", document)
            script = 'ctx.fillStyle="#fffef9";ctx.fillStyle="#28251b";'
            digest = base64.b64encode(hashlib.sha256(script.encode("utf-8")).digest()).decode("ascii")
            self.assertIn("script-src 'sha256-" + digest + "'", policy)
            self.assertNotIn("#e6edf3", document)
            self.assertIn("setTimeout(fit,50)", document)
            self.assertIn("style-src 'unsafe-inline'", policy)
            self.assertIn("connect-src 'none'", policy)
            self.assertIn("frame-ancestors 'self'", policy)

    def test_map_document_rejects_missing_script_hashes(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            map_path = Path(directory) / ".graffiti" / "map.html"
            map_path.parent.mkdir()
            map_path.write_text(
                '<html><head><meta http-equiv="Content-Security-Policy" '
                'content="default-src \'none\'; script-src \'self\'"></head></html>',
                encoding="utf-8",
            )
            bridge = GraffitiBridge(Path(directory))

            with self.assertRaises(GraffitiError):
                bridge.map_document("light")


if __name__ == "__main__":
    unittest.main()
