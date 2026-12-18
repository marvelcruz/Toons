import io
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from zipfile import ZIP_DEFLATED, ZipFile

import streamlit as st
from openpyxl import Workbook
from streamlit.testing.v1 import AppTest

import db
import workflow


class WorkspaceSecurityTests(unittest.TestCase):
    def test_anonymous_app_stops_before_workspace(self):
        with (
            patch.object(db, "using_supabase", return_value=True),
            patch.object(db, "init_db") as init_db,
            patch.object(workflow, "_api_key") as provider_credentials,
        ):
            app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py")).run()
        self.assertEqual(len(app.exception), 0)
        self.assertEqual(app.title[0].value, "Sign in to ToonScripture")
        self.assertEqual([button.label for button in app.button], ["Sign in"])
        init_db.assert_not_called()
        provider_credentials.assert_not_called()

    def test_non_admin_session_is_not_retained(self):
        client = Mock()
        client.auth.get_user.return_value = SimpleNamespace(user=SimpleNamespace(id="user"))
        client.table.return_value.select.return_value.eq.return_value.limit.return_value.execute.return_value.data = []
        state = {}
        with patch.object(st, "session_state", state), patch.object(db, "_cloud_client", return_value=client):
            with self.assertRaises(PermissionError):
                db.auth_sign_in("person@example.com", "test-password")
            self.assertIsNone(db.auth_current_admin())
        self.assertEqual(state, {})
        client.auth.sign_out.assert_called_once_with({"scope": "local"})

    def test_admin_revocation_and_sign_out_clear_browser_session(self):
        client = Mock()
        user = SimpleNamespace(id="admin")
        client.auth.get_user.return_value = SimpleNamespace(user=user)
        memberships = client.table.return_value.select.return_value.eq.return_value.limit.return_value
        memberships.execute.side_effect = [
            SimpleNamespace(data=[{"user_id": user.id}]),
            SimpleNamespace(data=[{"user_id": user.id}]),
            SimpleNamespace(data=[]),
        ]
        state = {}
        with patch.object(st, "session_state", state), patch.object(db, "_cloud_client", return_value=client):
            self.assertIs(db.auth_sign_in("admin@example.com", "test-password"), user)
            self.assertIs(db.auth_current_admin(), user)
            with self.assertRaises(PermissionError):
                db.auth_current_admin()
            state["private_cache"] = "cached workspace"
            db.auth_sign_out()
            with self.assertRaises(PermissionError):
                db._client()
        self.assertEqual(state, {})

    def test_provider_call_is_denied_when_quota_is_exhausted(self):
        client = Mock()
        client.rpc.return_value.execute.return_value.data = False
        with (
            patch("streamlit.runtime.scriptrunner.get_script_run_ctx", return_value=object()),
            patch.object(db, "_client", return_value=client),
            patch("requests.post") as request,
        ):
            with self.assertRaisesRegex(RuntimeError, "daily ToonScripture AI request allowance"):
                workflow._provider_post("https://example.invalid")
        request.assert_not_called()

    def test_workbook_expansion_limit_runs_before_xml_parser(self):
        contents = io.BytesIO()
        with ZipFile(contents, "w", ZIP_DEFLATED) as archive:
            archive.writestr("xl/worksheets/sheet1.xml", "x" * 1024)
        with patch.object(db, "MAX_CATALOG_EXPANDED_BYTES", 512), patch.object(db, "load_workbook") as parser:
            with self.assertRaisesRegex(ValueError, "expanded planning spreadsheet"):
                db.import_spreadsheet(contents.getvalue())
        parser.assert_not_called()

    def test_workbook_row_limit_rejects_before_persisting(self):
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "Master Checklist"
        for row in [["Name"], ["Ruth"], ["Esther"]]:
            sheet.append(row)
        contents = io.BytesIO()
        workbook.save(contents)
        with patch.object(db, "MAX_CATALOG_ROWS", 1), patch.object(db, "_save_catalog_rows") as save:
            with self.assertRaisesRegex(ValueError, "data rows"):
                db.import_spreadsheet(contents.getvalue())
        save.assert_not_called()

    def test_small_valid_workbook_still_imports(self):
        workbook = Workbook()
        workbook.active.title = "Master Checklist"
        workbook.active.append(["Name", "Testament"])
        workbook.active.append(["Ruth", "Old"])
        contents = io.BytesIO()
        workbook.save(contents)
        with patch.object(db, "_save_catalog_rows") as save:
            db.import_spreadsheet(contents.getvalue())
        people, series = save.call_args.args
        self.assertEqual([person["name"] for person in people], ["Ruth"])
        self.assertEqual(series, [])
