import hashlib
import io
import os
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from botocore.exceptions import ClientError
import psycopg
from psycopg.rows import dict_row
from streamlit.testing.v1 import AppTest

import db
from google_auth import google_admin_subject
from migrate_to_neon import copy_object, referenced_paths, row_query, scoped_inventory, selected_scope
from neon_store import NeonWorkspace


class Identity(dict):
    is_logged_in = True


class NeonMigrationTests(unittest.TestCase):
    def test_google_authorizes_only_the_verified_unexpired_admin(self):
        identity = Identity(
            sub="google-user", exp=101, email="admin@gmail.com",
            email_verified=True, iss="https://accounts.google.com",
        )
        with patch.dict(os.environ, {"TOONS_GOOGLE_ADMIN_EMAIL": "ADMIN@gmail.com"}, clear=True):
            self.assertEqual(google_admin_subject(identity, now=100), "google-user")
            self.assertIsNone(google_admin_subject(identity, now=101))
            self.assertIsNone(google_admin_subject(Identity(identity, email_verified=False), now=100))
            self.assertIsNone(google_admin_subject(Identity(identity, email="other@gmail.com"), now=100))

    def test_neon_login_gate_runs_before_any_database_access(self):
        with (
            patch.dict(os.environ, {"TOONS_BACKEND": "neon"}),
            patch.object(db, "init_db") as init,
        ):
            app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py")).run()
        self.assertEqual(len(app.exception), 0)
        self.assertEqual([button.label for button in app.button], ["Sign in with Google"])
        init.assert_not_called()

    def test_file_copy_verifies_destination_bytes_and_keeps_content_type(self):
        source = Mock()
        target = Mock()
        data = b"narration bytes"
        source.get_object.return_value = {
            "Body": io.BytesIO(data), "ETag": '"abc"', "ContentType": "audio/wav",
        }
        target.get_object.side_effect = [
            ClientError({"Error": {"Code": "NoSuchKey"}}, "GetObject"),
            {"Body": io.BytesIO(data)},
        ]
        target.put_object.side_effect = lambda **kwargs: self.assertEqual(kwargs["Body"].read(), data)
        self.assertEqual(
            copy_object(source, target, "source", "target", "episode/narration.wav", (len(data), '"abc"')),
            (len(data), hashlib.sha256(data).hexdigest()),
        )
        self.assertEqual(target.put_object.call_args.kwargs["ContentType"], "audio/wav")

    def test_file_copy_never_replaces_different_existing_file(self):
        source = Mock()
        target = Mock()
        source.get_object.return_value = {"Body": io.BytesIO(b"source"), "ETag": '"abc"'}
        target.get_object.return_value = {"Body": io.BytesIO(b"other")}
        with self.assertRaisesRegex(RuntimeError, "differs from the source"):
            copy_object(source, target, "source", "target", "file.png", (6, '"abc"'))
        target.put_object.assert_not_called()

    def test_usage_history_can_keep_legacy_uuid_or_integer_ids(self):
        statement = row_query("ai_usage_events", ["id", "outcome"]).as_string()
        self.assertIn("id::text AS id", statement)
        self.assertTrue(statement.endswith("ORDER BY id::text"))

    def test_project_scope_keeps_linked_rows_and_verified_files(self):
        tables = {
            "projects": {"id", "story_name", "bible_reference", "target_minutes", "script_json", "scenes_json"},
            "project_catalog_links": {}, "project_assets": {}, "references_library": {},
            "catalog_people": {}, "catalog_series": {},
        }
        source = Mock()
        source.execute.side_effect = [
            [{"id": "toons123"}],
            [{"catalog_person_id": "person7", "catalog_series_id": "series1"}],
            [{"project_id": "toons123", "storage_path": "toons123/audio.wav"}],
            [{"project_id": "toons123", "image_path": "toons123/reference.png", "metadata_json": {}}],
        ]
        scope = selected_scope(source, tables, ["toons123"])
        self.assertEqual(scope["projects"], ("id", {"toons123"}))
        self.assertEqual(scope["catalog_people"], ("id", {"person7"}))
        self.assertEqual(scope["project_assets"], ("project_id", {"toons123"}))
        keys = {"toons123/audio.wav": (5, "a"), "toons123/reference.png": (4, "b"), "other/image.png": (3, "c")}
        self.assertEqual(set(scoped_inventory(keys, referenced_paths(source, scope))),
                         {"toons123/audio.wav", "toons123/reference.png"})

    def test_file_reference_outside_the_selected_project_folder_stops_transfer(self):
        source = Mock()
        source.execute.return_value = [
            {"project_id": "toons123", "image_path": "other/image.png", "metadata_json": {}},
        ]
        with self.assertRaisesRegex(RuntimeError, "does not match its Toons project folder"):
            referenced_paths(source, {"references_library": ("project_id", {"toons123"})})

    def test_workspace_client_forbids_unsigned_in_neon_mode(self):
        with (
            patch.dict(os.environ, {"TOONS_BACKEND": "neon"}),
            patch("streamlit.user", SimpleNamespace(is_logged_in=False)),
        ):
            with self.assertRaises(PermissionError):
                db._client()

    @unittest.skipUnless(os.getenv("TOONS_TEST_NEON_DSN"), "PostgreSQL integration database required")
    def test_neon_runtime_role_can_work_but_cannot_activate_the_workspace(self):
        def test_connect(dsn):
            return psycopg.connect(dsn, row_factory=dict_row)

        with (
            patch.dict(os.environ, {"TOONS_NEON_DATABASE_URL": os.environ["TOONS_TEST_NEON_DSN"]}),
            patch("neon_store.pg_connect", side_effect=test_connect),
        ):
            store = NeonWorkspace()
            self.assertFalse(store.migration_ready())
            self.assertTrue(store.consume_ai_request("example-google-user"))
            store.table("projects").insert({"id": "episode", "story_name": "Ruth"}).execute()
            store.table("projects").update({"script_json": {"hook": "Once"}}).eq("id", "episode").execute()
            project = store.table("projects").select("*").eq("id", "episode").execute().data[0]
            self.assertEqual(project["script_json"], {"hook": "Once"})
            self.assertEqual(store.table("projects").select("id").search_text(("story_name",), "%").execute().data, [])
            self.assertEqual(store.table("projects").select("id").search_text(("story_name",), "ruth").execute().data,
                             [{"id": "episode"}])
            with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                store.query("INSERT INTO toons_private.migration_check (id, verified, manifest) VALUES (1, true, '{}') RETURNING id")
