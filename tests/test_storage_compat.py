"""Session Pins must keep working as Hermes moves its session storage around."""
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import patch
import warnings

import pins_storage
import session_pins as pins
from tests.hermes_store import SessionDB

PLUGIN = Path(pins_storage.__file__).resolve().parent


class FakeLegacyDB:
    calls = []

    def __init__(self, db_path, read_only=False):
        self.read_only = read_only

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        pass

    def get_session(self, sid):
        return {"id": sid, "pinned": 0}

    def get_session_by_title(self, title):
        return None

    def list_sessions_rich(self, **filters):
        FakeLegacyDB.calls.append(filters)
        return []

    def set_session_pinned(self, sid, pinned):
        FakeLegacyDB.calls.append((sid, pinned))
        return True


class StandIn:
    """Like Hermes's compatibility SessionDB: no pin methods, refuses others."""

    def __getattr__(self, name):
        raise AttributeError(name)


def fake_hermes_state(cls):
    return types.SimpleNamespace(SessionDB=cls)


class StorageCompatTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="pins-storage-")
        self.home = Path(self.tmp.name)
        with SessionDB(db_path=self.home / "state.db") as db:
            db.create_session("chat", source="cli")
            db.append_message("chat", "user", "synthetic")
        FakeLegacyDB.calls = []

    def tearDown(self):
        self.tmp.cleanup()

    def test_only_the_adapter_touches_hermes_storage_modules(self):
        # One place to update when Hermes moves storage again.
        for path in PLUGIN.glob("*.py"):
            if path.name == "pins_storage.py":
                continue
            text = path.read_text(encoding="utf-8")
            for name in ("hermes_state", "persistence_assembly", "persistence.", "SessionDB"):
                self.assertNotIn(name, text, f"{path.name} reaches into Hermes storage directly")

    def test_current_hermes_uses_storage_interface_without_deprecation_warnings(self):
        try:
            import persistence_assembly  # noqa: F401
        except ImportError:
            self.skipTest("this Hermes predates the storage interface")
        self.assertEqual("storage-interface", pins_storage.backend_name())
        sys.modules.pop("hermes_state", None)
        with warnings.catch_warnings():
            warnings.simplefilter("error", DeprecationWarning)
            row = pins.set_pin("chat", True, exact=True, home=self.home)
            self.assertTrue(row["pinned"])
            self.assertEqual(["chat"], [r["id"] for r in pins.session_rows(home=self.home)])
        self.assertNotIn("hermes_state", sys.modules)

    def test_legacy_hermes_falls_back_to_session_db(self):
        with patch.object(pins_storage, "_modern", return_value=None), \
                patch.dict(sys.modules, {"hermes_state": fake_hermes_state(FakeLegacyDB)}):
            self.assertEqual("legacy", pins_storage.backend_name())
            with pins_storage.open_sessions(self.home, writable=True) as db:
                self.assertTrue(db.set_pinned("chat", True))
                self.assertEqual([], db.list(limit=-1, include_pinned=True))
        self.assertIn(("chat", True), FakeLegacyDB.calls)

    def test_stand_in_without_pins_gives_an_actionable_message_not_update_hermes(self):
        with patch.object(pins_storage, "_modern", return_value=None), \
                patch.dict(sys.modules, {"hermes_state": fake_hermes_state(StandIn)}), \
                patch.dict("os.environ", {"HERMES_HOME": str(self.home)}):
            message = pins.command_pin("", session_id="chat", platform="tui")
        self.assertIn("Session Pins can't use this Hermes version's session storage", message)
        self.assertIn("Update Session Pins", message)
        self.assertNotIn("Update Hermes first", message)

    def test_no_storage_surface_at_all_is_reported(self):
        with patch.object(pins_storage, "_modern", return_value=None), \
                patch.dict(sys.modules, {"hermes_state": None}), \
                patch.dict("os.environ", {"HERMES_HOME": str(self.home)}):
            message = pins.command_pins(None, "list", platform="cli")
        self.assertIn("missing persistence_assembly", message)

    def test_renamed_listing_filter_fails_loudly_instead_of_listing_wrong_chats(self):
        try:
            import persistence_assembly  # noqa: F401
        except ImportError:
            self.skipTest("this Hermes predates the storage interface")
        with pins_storage.open_sessions(self.home) as db:
            with self.assertRaisesRegex(pins_storage.StorageUnsupported, "SessionQuery.include_vanished"):
                db.list(limit=-1, include_vanished=True)

    def test_missing_repository_verb_is_named(self):
        try:
            import persistence_assembly  # noqa: F401
            from persistence.conversation import sessions as contracts
        except ImportError:
            self.skipTest("this Hermes predates the storage interface")
        store = types.SimpleNamespace(sessions=types.SimpleNamespace(
            get=lambda *_: None, get_by_title=lambda *_: None, list_sessions=lambda *_: ()))
        with self.assertRaisesRegex(pins_storage.StorageUnsupported, "store.sessions.set_pinned"):
            pins_storage._Interface(store, contracts)

    def test_storage_errors_become_command_messages_not_crashes(self):
        try:
            from persistence import StoreContention
        except ImportError:
            self.skipTest("this Hermes predates the storage interface")
        import persistence_assembly

        def contended(*args, **kwargs):
            raise StoreContention("synthetic lock")
        # Acquisition failure.
        with patch.object(persistence_assembly, "open_persistence_reader", side_effect=contended), \
                patch.dict("os.environ", {"HERMES_HOME": str(self.home)}):
            message = pins.command_pins(None, "list", platform="cli")
        self.assertIn("session storage is unavailable right now (StoreContention)", message)
        # Repository failure inside an open handle.
        with patch.object(pins_storage._Interface, "get", side_effect=contended), \
                patch.dict("os.environ", {"HERMES_HOME": str(self.home)}):
            message = pins.command_pin("status", session_id="chat", platform="tui")
        self.assertIn("unavailable right now", message)

    def test_home_directory_named_state_db_still_works(self):
        home = self.home / "nested" / "state.db"
        home.mkdir(parents=True)
        with SessionDB(db_path=home / "state.db") as db:
            db.create_session("odd-home", source="cli")
            db.append_message("odd-home", "user", "synthetic")
        row = pins.set_pin("odd-home", True, exact=True, home=home)
        self.assertTrue(row["pinned"])
        self.assertEqual(["odd-home"], [r["id"] for r in pins.session_rows(home=home)])


if __name__ == "__main__":
    unittest.main()
