"""Regression tests for monthly Wavelet index creation."""

import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import MagicMock, patch
from uuid import uuid4

from core.indexes.base_index import BaseIndex
from core.indexes.facebook_reels_index import FacebookReelsIndex
from elasticsearch import BadRequestError
from elasticsearch_dsl import Document, Index, Keyword, connections
from wavelets.apps import WaveletsConfig


class MonthlyIndexTests(unittest.TestCase):
    def test_normal_save_creates_mapping_before_first_write(self):
        index = MagicMock()
        index.exists.return_value = False
        events = MagicMock()
        events.attach_mock(index, "index")
        with (
            patch.object(
                FacebookReelsIndex._index, "clone", return_value=index
            ) as clone,
            patch.object(Document, "save", return_value="saved") as save,
        ):
            events.attach_mock(save, "save")
            document = FacebookReelsIndex()
            result = document.save(using="test-connection")

        self.assertEqual(result, "saved")
        clone.assert_called_once_with(name=FacebookReelsIndex.get_current_index())
        index.exists.assert_called_once_with(using="test-connection")
        index.create.assert_called_once_with(using="test-connection")
        self.assertLess(
            events.mock_calls.index(
                unittest.mock.call.index.create(using="test-connection")
            ),
            events.mock_calls.index(
                unittest.mock.call.save(
                    using="test-connection",
                    index=FacebookReelsIndex.get_current_index(),
                    validate=True,
                    skip_empty=True,
                    return_doc_meta=False,
                )
            ),
        )

    def test_simultaneous_creator_is_accepted_but_other_errors_propagate(self):
        index = MagicMock()
        index.exists.return_value = False
        index.create.side_effect = BadRequestError(
            "already exists",
            meta=MagicMock(),
            body={"error": {"type": "resource_already_exists_exception"}},
        )
        with patch.object(FacebookReelsIndex._index, "clone", return_value=index):
            FacebookReelsIndex.ensure_monthly_index("facebook_reels_index_2026_12")
            index.create.side_effect = BadRequestError(
                "invalid mapping",
                meta=MagicMock(),
                body={"error": {"type": "mapper_parsing_exception"}},
            )
            with self.assertRaises(BadRequestError):
                FacebookReelsIndex.ensure_monthly_index("facebook_reels_index_2026_12")

    def test_existing_monthly_index_is_not_recreated(self):
        index = MagicMock()
        index.exists.return_value = True
        with patch.object(FacebookReelsIndex._index, "clone", return_value=index):
            FacebookReelsIndex.ensure_monthly_index("facebook_reels_index_2026_12")
            FacebookReelsIndex.ensure_monthly_index(
                "facebook_reels_index_2026_12", update_mapping=True
            )
        index.create.assert_not_called()
        index.put_mapping.assert_called_once_with(using=None)

    def test_explicit_index_remains_caller_managed(self):
        with (
            patch.object(FacebookReelsIndex, "ensure_monthly_index") as ensure,
            patch.object(Document, "save") as save,
        ):
            FacebookReelsIndex().save(index="caller-index")
        ensure.assert_not_called()
        self.assertEqual(save.call_args.kwargs["index"], "caller-index")

    def test_migration_setup_registers_facebook_reels(self):
        registered = []

        def capture_receiver(*args, **kwargs):
            def decorate(function):
                registered.append(function)
                return function

            return decorate

        with (
            patch("wavelets.apps.receiver", side_effect=capture_receiver),
            patch("wavelets.apps.connections.create_connection"),
        ):
            WaveletsConfig("wavelets", __import__("wavelets")).ready()

        with (
            patch.object(BaseIndex, "create_current_month_index"),
            patch.object(FacebookReelsIndex, "create_current_month_index") as reels,
            patch.object(BaseIndex, "ensure_monthly_index"),
            patch.object(FacebookReelsIndex, "ensure_monthly_index") as reels_next,
        ):
            registered[0](sender=None)
        reels.assert_called_once_with()
        self.assertTrue(
            reels_next.call_args.args[0].startswith("facebook_reels_index_")
        )
        self.assertTrue(reels_next.call_args.kwargs["update_mapping"])


@unittest.skipUnless(
    os.environ.get("SURF_TEST_ES_URL"), "isolated Elasticsearch not configured"
)
class MonthlyIndexIntegrationTests(unittest.TestCase):
    def test_concurrent_first_writes_create_the_expected_mapping(self):
        index_base = f"surf-test-{uuid4().hex}"

        class ProbeIndex(BaseIndex):
            post_id = Keyword()

            class Index(BaseIndex.Index):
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
