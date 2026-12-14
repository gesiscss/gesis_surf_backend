"""
Tests for the export_mobile_data command.
"""

import json
import tempfile
from io import StringIO
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase

COMMAND = "core.management.commands.export_mobile_data"


def hit(index: str, doc_id: str, **source: Any) -> dict[str, Any]:
    """
    Return a search hit as the scan helper yields it.
    """
    return {"_index": index, "_id": doc_id, "_source": source}


class ExportMobileDataTests(TestCase):
    """
    Tests for the export_mobile_data command.
    """

    def run_command(self, *args: str, hits: list[Any] | None = None) -> Any:
        """
        Run the command with a fake scan; return (output, scan mock, files).
        """
        out = StringIO()
        with (
            tempfile.TemporaryDirectory() as directory,
            patch(f"{COMMAND}.connections.get_connection", MagicMock()),
            patch(f"{COMMAND}.scan") as scan,
        ):
            scan.side_effect = lambda *a, **k: iter(hits or [])
            call_command(
                "export_mobile_data", *args, "--output-dir", directory, stdout=out
            )
            files = {path.name: path.read_text() for path in Path(directory).iterdir()}
        return out.getvalue(), scan, files

    def test_writes_one_file_per_module(self) -> None:
        """
        Tests accessibility and vpn go to separate files with one JSON line
        per event.
        """
        hits = [
            hit("mobile_accessibility_app_2026_12", "a1", event="e1", user_id="u"),
            hit("mobile_accessibility_browser_2026_12", "a2", event="e2"),
        ]
        output, scan, files = self.run_command("--user", "u", hits=hits)

        self.assertEqual(scan.call_count, 2)
        self.assertEqual(len(files), 2)
        accessibility = next(
            text for name, text in files.items() if "_accessibility_" in name
        )
        self.assertTrue(any("_vpn_" in name for name in files))
        rows = [json.loads(line) for line in accessibility.splitlines()]
        self.assertEqual(rows[0]["_id"], "a1")
        self.assertEqual(rows[0]["_index"], "mobile_accessibility_app_2026_12")
        self.assertEqual(rows[0]["event"], "e1")
        self.assertIn("accessibility: 2 events", output)

    def test_query_filters_user_and_time(self) -> None:
        """
        Tests the query asks for the user, the time window and the monthly
        indexes of the module.
        """
        _output, scan, _files = self.run_command(
            "--user", "u", "--days", "2", "--module", "vpn"
        )

        scan.assert_called_once()
        kwargs = scan.call_args.kwargs
        self.assertEqual(kwargs["index"], "mobile_vpn_app_*,mobile_vpn_browser_*")
        self.assertTrue(kwargs["preserve_order"])
        filters = kwargs["query"]["query"]["bool"]["filter"]
        self.assertEqual(filters[0], {"term": {"user_id": "u"}})
        self.assertIn("received_at", filters[1]["range"])

    def test_unsafe_user_is_not_used_as_path(self) -> None:
        """
        Tests path characters in the user are replaced in the file name.
        """
        _output, _scan, files = self.run_command("--user", "../x", "--module", "vpn")

        self.assertEqual(len(files), 1)
        self.assertNotIn("/", next(iter(files)))

    def test_invalid_days(self) -> None:
        """
        Tests days must be a positive whole number.
        """
        for days in ("0", "-1", "abc"):
            with self.subTest(days=days), self.assertRaises(CommandError):
                self.run_command("--user", "u", "--days", days)
