"""Regression tests for monthly Wavelet index creation."""

import gc
import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import MagicMock, patch
from uuid import uuid4

from core.indexes.base_index import BaseIndex
from core.indexes.facebook_reels_index import FacebookReelsIndex
from django.dispatch import Signal
from elasticsearch import BadRequestError
from elasticsearch_dsl import Document, Index, Keyword, connections
from wavelets.apps import WaveletsConfig


class MonthlyIndexTests(unittest.TestCase):
    """Exercise monthly index creation and migration registration."""

    def test_normal_save_creates_mapping_before_first_write(self):
        """Create the declared mapping before saving the first document."""
        index = MagicMock()
        index.exists.return_value = False
        events = []
        index.create.side_effect = lambda **kwargs: events.append("created")
        with (
            patch.object(
                FacebookReelsIndex._index,  # pylint: disable=protected-access
                "clone",
                return_value=index,
            ) as clone,
            patch.object(
                Document,
                "save",
                side_effect=lambda **kwargs: events.append("saved") or "saved",
            ) as save,
        ):
            document = FacebookReelsIndex()
            result = document.save(using="test-connection")

        self.assertEqual(result, "saved")
        clone.assert_called_once_with(name=FacebookReelsIndex.get_current_index())
        index.exists.assert_called_once_with(using="test-connection")
        index.create.assert_called_once_with(using="test-connection")
        self.assertEqual(events, ["created", "saved"])
        save.assert_called_once_with(
            using="test-connection",
            index=FacebookReelsIndex.get_current_index(),
            validate=True,
            skip_empty=True,
            return_doc_meta=False,
        )

    def test_simultaneous_creator_is_accepted_but_other_errors_propagate(self):
        """Only suppress the expected concurrent index-creation error."""
        index = MagicMock()
        index.exists.return_value = False
        index.create.side_effect = BadRequestError(
            "already exists",
            meta=MagicMock(),
            body={"error": {"type": "resource_already_exists_exception"}},
        )
        with patch.object(
            FacebookReelsIndex._index,  # pylint: disable=protected-access
            "clone",
            return_value=index,
        ):
            FacebookReelsIndex.ensure_monthly_index("facebook_reels_index_2026_12")
            index.create.side_effect = BadRequestError(
                "invalid mapping",
                meta=MagicMock(),
                body={"error": {"type": "mapper_parsing_exception"}},
            )
            with self.assertRaises(BadRequestError):
                FacebookReelsIndex.ensure_monthly_index("facebook_reels_index_2026_12")

    def test_existing_monthly_index_is_not_recreated(self):
        """Preserve existing indices and update mappings only when requested."""
        index = MagicMock()
        index.exists.return_value = True
        with patch.object(
            FacebookReelsIndex._index,  # pylint: disable=protected-access
            "clone",
            return_value=index,
        ):
            FacebookReelsIndex.ensure_monthly_index("facebook_reels_index_2026_12")
            FacebookReelsIndex.ensure_monthly_index(
                "facebook_reels_index_2026_12", update_mapping=True
            )
            index.put_mapping.side_effect = BadRequestError(
                "incompatible mapping",
                meta=MagicMock(),
                body={"error": {"type": "illegal_argument_exception"}},
            )
            with self.assertRaises(BadRequestError):
                FacebookReelsIndex.ensure_monthly_index(
                    "facebook_reels_index_2026_12", update_mapping=True
                )
        index.create.assert_not_called()
        self.assertEqual(index.put_mapping.call_count, 2)

    def test_explicit_index_remains_caller_managed(self):
        """Do not initialize indices explicitly supplied by the caller."""
        with (
            patch.object(FacebookReelsIndex, "ensure_monthly_index") as ensure,
            patch.object(Document, "save") as save,
        ):
            FacebookReelsIndex().save(index="caller-index")
        ensure.assert_not_called()
        self.assertEqual(save.call_args.kwargs["index"], "caller-index")

    def test_migration_setup_registers_facebook_reels(self):
        """Keep the receiver alive and initialize current and next-month reels."""
        signal = Signal()

        with (
            patch("wavelets.apps.post_migrate", signal),
            patch("wavelets.apps.connections.create_connection"),
        ):
            WaveletsConfig("wavelets", __import__("wavelets")).ready()
        gc.collect()

        with (
            patch.object(BaseIndex, "create_current_month_index"),
            patch.object(FacebookReelsIndex, "create_current_month_index") as reels,
            patch.object(BaseIndex, "ensure_monthly_index"),
            patch.object(FacebookReelsIndex, "ensure_monthly_index") as reels_next,
        ):
            signal.send(sender=None)
            signal.send(sender=None)
        reels.assert_called_once_with()
        self.assertTrue(
            reels_next.call_args.args[0].startswith("facebook_reels_index_")
        )
        self.assertTrue(reels_next.call_args.kwargs["update_mapping"])


@unittest.skipUnless(
    os.environ.get("SURF_TEST_ES_URL"), "isolated Elasticsearch not configured"
)
class MonthlyIndexIntegrationTests(unittest.TestCase):
    """Check creation races against an explicitly configured isolated server."""

    def test_concurrent_first_writes_create_the_expected_mapping(self):
        """Create mapped indices before concurrent writes and startup."""
        index_base = f"surf-test-{uuid4().hex}"

        class ProbeIndex(BaseIndex):
            """Use a unique index name without affecting application indices."""

            post_id = Keyword()

            class Index(BaseIndex.Index):
                """Set the test index prefix."""

                name = index_base

        alias = f"surf-test-{uuid4().hex}"
        client = connections.create_connection(
            alias=alias, hosts=[os.environ["SURF_TEST_ES_URL"]]
        )
        index_name = ProbeIndex.get_current_index()
        self.addCleanup(connections.remove_connection, alias)
        self.addCleanup(
            client.indices.delete, index=index_name, ignore_unavailable=True
        )
        barrier = Barrier(4)
        original_exists = Index.exists

        def wait_for_all_creators(index, *args, **kwargs):
            exists = original_exists(index, *args, **kwargs)
            if not exists:
                barrier.wait(timeout=30)
            return exists

        def save_document(number):
            ProbeIndex(post_id=f"post-{number}").save(using=alias, refresh=True)

        with patch.object(Index, "exists", wait_for_all_creators):
            with ThreadPoolExecutor(max_workers=4) as executor:
                list(executor.map(save_document, range(4)))

        mapping = client.indices.get_mapping(index=index_name)[index_name]["mappings"][
            "properties"
        ]
        self.assertEqual(mapping["post_id"]["type"], "keyword")
        self.assertEqual(mapping["domain_session_id"]["type"], "keyword")
        self.assertEqual(client.count(index=index_name)["count"], 4)

        next_index = f"{index_base}_2030_12"
        self.addCleanup(
            client.indices.delete, index=next_index, ignore_unavailable=True
        )
        barrier = Barrier(4)
        with patch.object(Index, "exists", wait_for_all_creators):
            with ThreadPoolExecutor(max_workers=4) as executor:
                list(
                    executor.map(
                        lambda _: ProbeIndex.ensure_monthly_index(
                            next_index, using=alias, update_mapping=True
                        ),
                        range(4),
                    )
                )
        next_mapping = client.indices.get_mapping(index=next_index)[next_index][
            "mappings"
        ]["properties"]
        self.assertEqual(next_mapping["post_id"]["type"], "keyword")


if __name__ == "__main__":
    unittest.main()
