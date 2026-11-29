"""Test-only fixture store: the old ``SessionDB`` method names over whichever
storage surface the installed Hermes offers, so fixtures run unchanged on
the storage interface and on legacy builds. Plugin code never imports this.
"""
from __future__ import annotations

from pathlib import Path
import tempfile

try:
    import persistence_assembly as _assembly
    from persistence.conversation import sessions as _sessions
    from persistence.conversation.messages import NewMessage as _NewMessage
except ImportError:  # Hermes before the storage interface
    _assembly = None


if _assembly is None:
    from hermes_state import SessionDB  # noqa: F401  (legacy builds carry every fixture method)
else:
    class SessionDB:
        MAX_TITLE_LENGTH = _sessions.MAX_TITLE_LENGTH
        CANONICAL_BOT_CHAT_TITLE = _sessions.CANONICAL_BOT_CHAT_TITLE

        def __init__(self, db_path, read_only: bool = False):
            home = Path(db_path).parent
            if read_only:
                self._context = _assembly.open_persistence_reader(Path(db_path))
                self._store = self._context.__enter__()
            else:
                self._context = None
                self._store = _assembly.open_persistence(_assembly.profile_scope(home=home), eager=True)
            self._media_dir = tempfile.TemporaryDirectory(prefix="pins-test-media-")
            self._media = self._media_dir.name

        def close(self):
            if self._context is not None:
                self._context.__exit__(None, None, None)
                self._context = None
            elif self._store is not None:
                self._store.close()
            self._store = None
            self._media_dir.cleanup()

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            self.close()

        @property
        def _s(self):
            return self._store.sessions

        def create_session(self, session_id, source, **kwargs):
            return self._s.create(_sessions.NewSession(session_id=session_id, source=source, **kwargs))

        def end_session(self, session_id, reason):
            self._s.end(session_id, reason)

        def append_message(self, session_id, role, content=None):
            return self._store.messages.append(session_id, _NewMessage.from_live({"role": role, "content": content}))

        def get_messages(self, session_id):
            return [row.as_wire_row() for row in self._store.messages.read_transcript(session_id)]

        def delete_session(self, session_id):
            return bool(self._s.delete(session_id, media_root=self._media))

        def get_session(self, session_id):
            record = self._s.get(session_id)
            return None if record is None else record.as_session_row()

        def get_session_title(self, session_id):
            return self._s.get_title(session_id)

        def set_session_title(self, session_id, title):
            return self._s.set_title(session_id, title)

        def set_session_pinned(self, session_id, pinned):
            return self._s.set_pinned(session_id, pinned)

        def set_session_hidden(self, session_id, hidden):
            return self._s.set_hidden(session_id, hidden)

        def set_session_archived(self, session_id, archived, notify=True):
            return self._s.set_archived(session_id, archived, notify=notify)
