"""
Management command to export the mobile events of one user from Elasticsearch
as JSON lines files, one file per module (accessibility and vpn). The app and
browser indexes of a module go into the same file.
Run with: python manage.py export_mobile_data --user mobiletest1 --days 3
"""

import json
import re
from datetime import timedelta
from pathlib import Path
from typing import Any

from core.indexes.base_index import BaseIndex
from core.indexes.mobile_accessibility_index import (
    MobileAccessibilityAppIndex,
    MobileAccessibilityBrowserIndex,
)
from core.indexes.mobile_vpn_index import (
    MobileVpnAppIndex,
    MobileVpnBrowserIndex,
)
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone
from elasticsearch.helpers import scan
from elasticsearch_dsl import connections

MODULES: dict[str, tuple[type[BaseIndex], ...]] = {
    "accessibility": (MobileAccessibilityAppIndex, MobileAccessibilityBrowserIndex),
    "vpn": (MobileVpnAppIndex, MobileVpnBrowserIndex),
}


def index_patterns(index_classes: tuple[type[BaseIndex], ...]) -> list[str]:
    """
    Return the patterns of the monthly indexes (name_YYYY_MM) of the classes.
    """
    # pylint: disable=protected-access
    return [f"{index_class._index._name}_*" for index_class in index_classes]


def positive_days(value: str) -> int:
    """
    Return the number of days, which must be a positive integer.
    """
    try:
        days = int(value)
    except ValueError as error:
        raise CommandError(f"--days must be a whole number, got {value!r}.") from error
    if days < 1:
        raise CommandError("--days must be at least 1.")
    return days


class Command(BaseCommand):
    """Export the mobile events of one user of the last days."""

    help = (
        "Export the accessibility and vpn events of one user of the last "
        "--days days as JSON lines files, one file per module."
    )

    def add_arguments(self, parser: Any) -> None:
        """Define the command line arguments."""
        parser.add_argument(
            "--user",
            required=True,
            help="The user_id (login name) of the user, e.g. mobiletest1.",
        )
        parser.add_argument(
            "--days",
            default="3",
            help="Export the events received in the last N days (default: 3).",
        )
        parser.add_argument(
            "--module",
            choices=[*MODULES, "all"],
            default="all",
            help="Export one module only (default: all).",
        )
        parser.add_argument(
            "--output-dir",
            default="mobile_export",
            help="Directory for the files (default: ./mobile_export).",
        )

    def export_module(
        self, module: str, user: str, start: Any, end: Any, directory: Path
    ) -> None:
        """Write the events of one module to its file."""
        query = {
            "query": {
                "bool": {
                    "filter": [
                        {"term": {"user_id": user}},
                        {
                            "range": {
                                "received_at": {
                                    "gte": start.isoformat(),
                                    "lte": end.isoformat(),
                                }
                            }
                        },
                    ]
                }
            },
            "sort": ["received_at", "ts"],
        }
        safe_user = re.sub(r"[^A-Za-z0-9._-]", "_", user)
        path = directory / (f"{safe_user}_{module}_{start:%Y%m%d}_{end:%Y%m%d}.jsonl")

        count = 0
        client = connections.get_connection("default")
        with path.open("w", encoding="utf-8") as file:
            for hit in scan(
                client,
                query=query,
                index=",".join(index_patterns(MODULES[module])),
                preserve_order=True,
            ):
                row = {"_index": hit["_index"], "_id": hit["_id"], **hit["_source"]}
                file.write(json.dumps(row, ensure_ascii=False) + "\n")
                count += 1

        self.stdout.write(f"{module}: {count} events -> {path}")

    def handle(
        self, *args: Any, **options: Any
    ) -> None:  # pylint: disable=unused-argument
        """Entry point for the command."""
        user = options["user"]
        days = positive_days(options["days"])
        modules = list(MODULES) if options["module"] == "all" else [options["module"]]

        if not get_user_model().objects.filter(user_id=user).exists():
            self.stdout.write(
                self.style.WARNING(f"No user with user_id {user!r} in the database.")
            )

        end = timezone.now()
        start = end - timedelta(days=days)
        directory = Path(options["output_dir"])
        directory.mkdir(parents=True, exist_ok=True)

        self.stdout.write(
            f"User {user}, received {start:%Y-%m-%d %H:%M} to "
            f"{end:%Y-%m-%d %H:%M} UTC"
        )
        for module in modules:
            self.export_module(module, user, start, end, directory)
