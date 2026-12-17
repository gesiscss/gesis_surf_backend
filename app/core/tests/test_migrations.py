"""Regression tests for domain-constraint migration rollback."""

from unittest.mock import Mock

from django.db.migrations.exceptions import IrreversibleError
from django.db.migrations.loader import MigrationLoader
from django.test import SimpleTestCase


class DomainConstraintMigrationTests(SimpleTestCase):
    """Prevent restoring the unsafe full-text uniqueness constraint."""

    def test_reverse_is_rejected_before_any_schema_changes(self):
        """Refuse rollback without first dropping the fingerprint constraint."""
        loader = MigrationLoader(None)
        key = ("core", "0007_d9_fingerprint_unique_domain_in_tab")
        migration = loader.get_migration(*key)
        state = loader.project_state(key)
        schema_editor = Mock(atomic_migration=False)
        with self.assertRaises(IrreversibleError):
            migration.unapply(state, schema_editor)
        self.assertEqual(schema_editor.method_calls, [])
