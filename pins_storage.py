"""The one place Session Pins touches Hermes session storage.

Hermes moved session storage behind a public storage interface
(``persistence_assembly`` + ``persistence.conversation.sessions``) and turned
``hermes_state`` into a shrinking compatibility module. This adapter prefers
the storage interface and falls back to the legacy ``SessionDB`` class only on
older Hermes builds that predate it. Everything else in the plugin sees one
small, stable surface with the old dict row shapes:

    get(session_id) -> dict | None
    get_by_title(title) -> dict | None
    list(limit=..., **filters) -> list[dict]
    set_pinned(session_id, pinned) -> bool

Capabilities are detected by feature, never by version number, and a missing
one fails with a message naming exactly what is missing instead of guessing.
"""
from __future__ import annotations

from contextlib import contextmanager
import dataclasses
from pathlib import Path

ISSUES = "https://github.com/meowsigma/hermes-session-pins/issues"
REPO_METHODS = ("get", "get_by_title", "list_sessions", "set_pinned")
LEGACY_METHODS = ("get_session", "get_session_by_title", "list_sessions_rich", "set_session_pinned")


class StorageUnsupported(RuntimeError):
    """This Hermes build exposes no session-storage surface Session Pins can use."""


class StorageFailure(RuntimeError):
    """The store exists but could not be read or written just now."""


def _unsupported(missing: str) -> StorageUnsupported:
    return StorageUnsupported(
        "Session Pins can't use this Hermes version's session storage "
        f"(missing {missing}). Update Session Pins, or report it at {ISSUES}.")


def _modern():
    """The storage-interface modules, or None when this Hermes predates them."""
    try:
        import persistence_assembly as assembly
        from persistence.conversation import sessions as contracts
    except ImportError:
        return None
    needed = [(assembly, "open_persistence"), (assembly, "open_persistence_reader"), (assembly, "profile_scope"),
              (contracts, "SessionQuery"), (contracts, "SessionWindow"), (contracts, "SessionOrder")]
    for module, name in needed:
        if not hasattr(module, name):
            raise _unsupported(f"{module.__name__}.{name}")
    return assembly, contracts


def _legacy():
    try:
        from hermes_state import SessionDB
    except ImportError:
        return None
    # The compatibility stand-in refuses unknown attributes on instances, so
    # check the class: a real legacy SessionDB defines every method we need.
    missing = [name for name in LEGACY_METHODS if not callable(getattr(SessionDB, name, None))]
    return None if missing else SessionDB


def backend_name() -> str:
    """Which storage surface this Hermes offers: ``storage-interface`` or ``legacy``."""
    if _modern() is not None:
        return "storage-interface"
    if _legacy() is not None:
        return "legacy"
    raise _unsupported("persistence_assembly, and hermes_state.SessionDB has no session pins")


class _Interface:
    """Storage interface (Hermes v0.23+)."""

    def __init__(self, store, contracts):
        sessions = store.sessions
        for name in REPO_METHODS:
            if not callable(getattr(sessions, name, None)):
                raise _unsupported(f"store.sessions.{name}")
        self._sessions = sessions
        self._contracts = contracts
        self._fields = {field.name for field in dataclasses.fields(contracts.SessionQuery)}

    def get(self, session_id: str):
        record = self._sessions.get(session_id)
        return None if record is None else record.as_session_row()

    def get_by_title(self, title: str):
        record = self._sessions.get_by_title(title)
        return None if record is None else record.as_session_row()

    def list(self, *, limit: int = 20, compact_rows: bool = False, order_by_last_active: bool = False,
             **filters) -> list[dict]:
        c = self._contracts
        if order_by_last_active:
            filters["order"] = c.SessionOrder.LAST_ACTIVE
        # Every filter changes which chats are listed. Refuse instead of
        # silently dropping one that a future Hermes renamed.
        missing = sorted(set(filters) - self._fields)
        if missing:
            raise _unsupported("SessionQuery." + ", SessionQuery.".join(missing))
        window = c.SessionWindow(limit=None if limit is None or limit < 0 else limit)
        entries = self._sessions.list_sessions(c.SessionQuery(**filters), window, compact_rows=compact_rows)
        return [entry.as_list_row() for entry in entries]

    def set_pinned(self, session_id: str, pinned: bool) -> bool:
        return bool(self._sessions.set_pinned(session_id, pinned))


class _Legacy:
    """``hermes_state.SessionDB`` on Hermes builds before the storage interface."""

    def __init__(self, db):
        self._db = db

    def get(self, session_id: str):
        return self._db.get_session(session_id)

    def get_by_title(self, title: str):
        return self._db.get_session_by_title(title)

    def list(self, **filters) -> list[dict]:
        return self._db.list_sessions_rich(**filters)

    def set_pinned(self, session_id: str, pinned: bool) -> bool:
        return bool(self._db.set_session_pinned(session_id, pinned))


@contextmanager
def open_sessions(home: Path, *, writable: bool = False):
    """Sessions of the profile stored in ``home``. A reader never creates, migrates or repairs the store."""
    home = Path(home)
    modern = _modern()
    if modern is not None:
        assembly, contracts = modern
        from persistence import PersistenceError
        try:
            if writable:
                with assembly.open_persistence(assembly.profile_scope(home=home), eager=True) as store:
                    yield _Interface(store, contracts)
            else:
                # Name the database file: a home directory that is itself
                # called ``state.db`` would otherwise be read as the file.
                with assembly.open_persistence_reader(home / "state.db") as store:
                    yield _Interface(store, contracts)
        except PersistenceError as exc:
            # Locks, unavailable or quarantined stores: show, don't crash.
            raise StorageFailure(f"Hermes session storage is unavailable right now ({type(exc).__name__}). "
                                 "Try again in a moment.") from exc
        return
    legacy = _legacy()
    if legacy is None:
        raise _unsupported("persistence_assembly, and hermes_state.SessionDB has no session pins")
    with legacy(db_path=home / "state.db", read_only=not writable) as db:
        yield _Legacy(db)
