"""Operator configuration: file, environment, and the contradictions we refuse.

The point of these tests is that an operator can be told *which key* is wrong
before the process binds a socket, so most of them assert on the message.
"""

import sys
from pathlib import Path

import pytest

from fixwire.config import (
    ConfigError,
    build_storage,
    load_config,
    resolve_message_handler,
)
from fixwire.core.factory import FIXMessageFactory
from fixwire.core.outbox import InMemoryOutbox
from fixwire.core.sequence import InMemorySequenceStore
from fixwire.core.session import FIXSession, SessionRole, SessionStatus
from fixwire.core.tags import MsgType
from fixwire.persistence import FileOutbox, FileSequenceStore

PLAINTEXT = """
[session]
sender_comp_id = "SERVER"
target_comp_id = "CLIENT"

[server]
require_tls = false
"""

TUNED = """
[transport]
kind = "ws"
host = "127.0.0.1"
port = 8765

[session]
sender_comp_id = "BANK"
target_comp_id = "VENUE"
heartbeat_interval = 15
logon_timeout = 7
logout_timeout = 7
max_retries = 4
retry_delay = 0.25
send_queue_size = 500
callback_queue_size = 200
reset_seq_num = true

[server]
require_tls = false
max_sessions = 10
"""

SECURE = """
[transport.tls]
ca_file = "ca.pem"
cert_file = "server.pem"
key_file = "server.key"
require_client_cert = true

[session]
sender_comp_id = "SERVER"
target_comp_id = "CLIENT"
"""


def _write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "fixwire.toml"
    path.write_text(text)
    return path


@pytest.fixture
def handler_module(tmp_path, monkeypatch):
    """Write an importable module into a temp package and import it by name."""

    def _write_module(name: str, body: str) -> str:
        (tmp_path / f"{name}.py").write_text(body)
        monkeypatch.syspath_prepend(str(tmp_path))
        # A previous test may have imported a same-named module; start clean.
        monkeypatch.delitem(sys.modules, name, raising=False)
        return name

    return _write_module


class TestLoadConfig:
    def test_a_file_supplies_the_identities(self, tmp_path):
        """Everything else has a default; who we are does not."""
        config = load_config(_write(tmp_path, PLAINTEXT), environ={})

        assert config.session.sender_comp_id == "SERVER"
        assert config.session.target_comp_id == "CLIENT"
        assert config.transport.kind == "tcp"
        assert config.transport.port == 9876
        assert config.server.require_tls is False

    def test_environment_overrides_the_file(self, tmp_path):
        """``FIXWIRE_A__B`` is the operator's escape hatch for any key."""
        # The file sets the same keys the environment does, so precedence is
        # observable rather than inferred.
        text = """
[transport]
port = 9876

[log]
level = "INFO"

[session]
sender_comp_id = "SERVER"
target_comp_id = "CLIENT"

[server]
require_tls = false
"""
        config = load_config(
            _write(tmp_path, text),
            environ={
                "FIXWIRE_TRANSPORT__PORT": "9999",
                "FIXWIRE_LOG__LEVEL": "debug",
            },
        )

        assert config.transport.port == 9999
        assert config.log.level == "DEBUG"

    def test_an_unknown_table_is_reported_by_name(self, tmp_path):
        """A misspelled section must not be silently dropped."""
        typo = PLAINTEXT + "\n[transprot]\nport = 1234\n"

        with pytest.raises(ConfigError, match="transprot"):
            load_config(_write(tmp_path, typo), environ={})

    def test_unrelated_environment_is_ignored(self, tmp_path):
        config = load_config(
            _write(tmp_path, PLAINTEXT),
            environ={"PATH": "/bin", "HOME": "/tmp", "FIXWIRE": ""},
        )

        assert config.session.target_comp_id == "CLIENT"

    def test_missing_identities_are_reported(self):
        """No file and no environment is a configuration error, not a crash."""
        with pytest.raises(ConfigError, match="session"):
            load_config(None, environ={})

    def test_a_missing_file_is_reported(self, tmp_path):
        with pytest.raises(ConfigError, match="not found"):
            load_config(tmp_path / "nope.toml", environ={})

    def test_invalid_toml_is_reported(self, tmp_path):
        with pytest.raises(ConfigError, match="not valid TOML"):
            load_config(_write(tmp_path, "this is not toml"), environ={})

    def test_an_unknown_key_is_reported_by_name(self, tmp_path):
        """``extra='forbid'`` is what makes a typo loud instead of inert."""
        typo = PLAINTEXT.replace("sender_comp_id", "sentor_comp_id")

        with pytest.raises(ConfigError, match="sentor_comp_id"):
            load_config(_write(tmp_path, typo), environ={})

    def test_a_port_out_of_range_is_reported(self, tmp_path):
        with pytest.raises(ConfigError, match="port"):
            load_config(
                _write(tmp_path, PLAINTEXT),
                environ={"FIXWIRE_TRANSPORT__PORT": "70000"},
            )

    def test_requiring_tls_without_certificates_is_refused(self, tmp_path):
        """Otherwise every connection would be silently refused at runtime."""
        insecure = PLAINTEXT.replace(
            "require_tls = false", "require_tls = true"
        )

        with pytest.raises(ConfigError, match="require_tls"):
            load_config(_write(tmp_path, insecure), environ={})

    def test_an_unknown_log_level_is_reported(self, tmp_path):
        with pytest.raises(ConfigError, match="level"):
            load_config(
                _write(tmp_path, PLAINTEXT),
                environ={"FIXWIRE_LOG__LEVEL": "LOUD"},
            )


class TestEngineMapping:
    def test_session_settings_reach_the_engine_dataclass(self, tmp_path):
        config = load_config(_write(tmp_path, TUNED), environ={})

        session = config.session_config(SessionRole.ACCEPTOR)

        assert session.sender_comp_id == "BANK"
        assert session.target_comp_id == "VENUE"
        assert session.role is SessionRole.ACCEPTOR
        assert session.heartbeat_interval == 15
        assert session.logon_timeout == 7
        assert session.logout_timeout == 7
        assert session.max_retries == 4
        assert session.retry_delay == 0.25
        assert session.send_queue_size == 500
        assert session.callback_queue_size == 200
        assert session.reset_seq_num is True

    def test_server_settings_reach_the_engine_dataclass(self, tmp_path):
        config = load_config(_write(tmp_path, TUNED), environ={})

        server = config.server_config()

        assert server.max_sessions == 10
        assert server.require_tls is False

    def test_tls_settings_reach_the_engine_dataclass(self, tmp_path):
        """Verification and the server side are decisions, not knobs."""
        config = load_config(_write(tmp_path, SECURE), environ={})

        tls = config.tls_config(server_side=True)

        assert tls is not None
        assert tls.server_side is True
        assert tls.verify is True
        assert tls.require_client_cert is True
        assert tls.cert_file == Path("server.pem")
        assert tls.ca_file == Path("ca.pem")

    def test_no_tls_section_means_plaintext(self, tmp_path):
        config = load_config(_write(tmp_path, PLAINTEXT), environ={})

        assert config.tls_config(server_side=True) is None


class TestStorageMapping:
    """``[storage]`` turns a directory into a durable store, or not at all."""

    def test_directories_build_file_backed_stores(self, tmp_path):
        """A configured directory means the state survives a restart."""
        # Arrange
        text = PLAINTEXT + f"""
[storage]
sequence_dir = "{tmp_path / 'seq'}"
outbox_dir = "{tmp_path / 'outbox'}"
outbox_max_messages = 500
"""
        config = load_config(_write(tmp_path, text), environ={})

        # Act
        storage = build_storage(config)

        # Assert
        assert isinstance(storage.sequence_store, FileSequenceStore)
        assert isinstance(storage.outbox, FileOutbox)

    def test_unset_directories_leave_the_in_memory_default(self, tmp_path):
        """No directory is a deliberate choice, not a missing one."""
        config = load_config(_write(tmp_path, PLAINTEXT), environ={})

        storage = build_storage(config)

        assert storage.sequence_store is None
        assert storage.outbox is None

    def test_the_stores_are_shared_by_every_session(self, tmp_path):
        """One instance per process: they are keyed by session identity."""
        # Arrange
        text = PLAINTEXT + f"""
[storage]
sequence_dir = "{tmp_path / 'seq'}"
outbox_dir = "{tmp_path / 'outbox'}"
"""
        config = load_config(_write(tmp_path, text), environ={})
        storage = build_storage(config)

        # Act
        first = config.session_config(SessionRole.ACCEPTOR, storage=storage)
        second = config.session_config(SessionRole.ACCEPTOR, storage=storage)

        # Assert: both stores, not just the sequence one, are shared
        assert first.sequence_store is second.sequence_store
        assert first.sequence_store is storage.sequence_store
        assert first.outbox is second.outbox
        assert first.outbox is storage.outbox

    def test_absent_storage_keeps_the_engine_defaults(self, tmp_path):
        """A session built without storage still works, in memory."""
        config = load_config(_write(tmp_path, PLAINTEXT), environ={})

        session = config.session_config(SessionRole.ACCEPTOR)

        assert isinstance(session.sequence_store, InMemorySequenceStore)
        assert isinstance(session.outbox, InMemoryOutbox)

    def test_outbox_max_messages_below_the_floor_is_refused(self, tmp_path):
        """FileOutbox silently floors at 2; a smaller value must be an error."""
        text = PLAINTEXT + "\n[storage]\noutbox_max_messages = 1\n"

        with pytest.raises(ConfigError, match="outbox_max_messages"):
            load_config(_write(tmp_path, text), environ={})

    def test_each_directory_is_independent(self, tmp_path):
        """Persisting sequences must not force the outbox to disk too."""
        # Arrange
        text = PLAINTEXT + f"""
[storage]
sequence_dir = "{tmp_path / 'seq'}"
"""
        config = load_config(_write(tmp_path, text), environ={})

        # Act
        storage = build_storage(config)
        session = config.session_config(SessionRole.ACCEPTOR, storage=storage)

        # Assert: the sequence store is durable, the outbox is the default
        assert isinstance(storage.sequence_store, FileSequenceStore)
        assert storage.outbox is None
        assert session.sequence_store is storage.sequence_store
        assert isinstance(session.outbox, InMemoryOutbox)

    def test_fsync_reaches_both_stores(self, tmp_path):
        """The durability decision is one setting, not per-store footwork."""
        # Arrange
        text = PLAINTEXT + f"""
[storage]
sequence_dir = "{tmp_path / 'seq'}"
outbox_dir = "{tmp_path / 'outbox'}"
fsync = true
"""
        config = load_config(_write(tmp_path, text), environ={})

        # Act
        storage = build_storage(config)

        # Assert: reading the private flag is the point -- this is about
        # wiring, not store behaviour.
        assert storage.sequence_store._fsync is True
        assert storage.outbox._fsync is True

    def test_fsync_is_off_unless_asked_for(self, tmp_path):
        """The cheap default must reach the stores too."""
        text = PLAINTEXT + f"""
[storage]
sequence_dir = "{tmp_path / 'seq'}"
outbox_dir = "{tmp_path / 'outbox'}"
"""
        config = load_config(_write(tmp_path, text), environ={})

        storage = build_storage(config)

        assert storage.sequence_store._fsync is False
        assert storage.outbox._fsync is False

    def test_outbox_max_messages_reaches_the_store(self, tmp_path):
        """The cap is the store's, so the configured value must land there."""
        text = PLAINTEXT + f"""
[storage]
outbox_dir = "{tmp_path / 'outbox'}"
outbox_max_messages = 500
"""
        config = load_config(_write(tmp_path, text), environ={})

        storage = build_storage(config)

        assert storage.outbox._max == 500

    def test_storage_directories_can_come_from_the_environment(self, tmp_path):
        """Every key should be reachable without editing the file."""
        config = load_config(
            _write(tmp_path, PLAINTEXT),
            environ={
                "FIXWIRE_STORAGE__SEQUENCE_DIR": str(tmp_path / "seq")
            },
        )

        storage = build_storage(config)

        assert isinstance(storage.sequence_store, FileSequenceStore)


class TestStorageRestart:
    @pytest.mark.asyncio
    async def test_a_restarted_session_resumes_the_sequence(self, tmp_path):
        """The whole reason ``[storage]`` exists: no reused numbers."""
        # Arrange: a configuration that persists sequences to a directory
        text = PLAINTEXT + f"""
[storage]
sequence_dir = "{tmp_path / 'seq'}"
"""
        config = load_config(_write(tmp_path, text), environ={})

        first = FIXSession(
            config.session_config(
                SessionRole.INITIATOR, storage=build_storage(config)
            )
        )
        first.status = SessionStatus.LOGGED_ON
        await first.send(
            FIXMessageFactory.create_heartbeat("SERVER", "CLIENT", 0)
        )

        # Act: a fresh process builds its own storage over the same directory
        restarted = FIXSession(
            config.session_config(
                SessionRole.INITIATOR, storage=build_storage(config)
            )
        )
        await restarted.connect()

        # Assert: the Logon continues at 2 instead of reusing 1
        logon = restarted._send_queue.get_nowait()
        assert logon.msg_type == MsgType.LOGON
        assert logon.sequence == 2

    @pytest.mark.asyncio
    async def test_a_restarted_process_keeps_the_outbox(self, tmp_path):
        """A resend after a restart must still find the original bytes."""
        # Arrange: a configuration that persists the outbox to a directory
        text = PLAINTEXT + f"""
[storage]
outbox_dir = "{tmp_path / 'outbox'}"
"""
        config = load_config(_write(tmp_path, text), environ={})

        first = FIXSession(
            config.session_config(
                SessionRole.INITIATOR, storage=build_storage(config)
            )
        )
        first.status = SessionStatus.LOGGED_ON
        await first.send(
            FIXMessageFactory.create_heartbeat("SERVER", "CLIENT", 0)
        )

        # Act: a fresh process reads the journal back from disk
        restarted = build_storage(config)

        # Assert: sequence 1 is still stored, ready to be replayed
        records = await restarted.outbox.get_records(("SERVER", "CLIENT"), 1)
        assert [seq for seq, _ in records] == [1]
        assert b"35=0" in records[0][1]


class TestMessageHandlerResolution:
    """``[server] on_message`` is resolved at startup, not per message."""

    def test_a_module_reference_resolves_to_the_callable(self, handler_module):
        """A well-formed reference yields the function itself."""
        # Arrange
        module = handler_module(
            "ok_handlers",
            "async def on_message(session, msg):\n    return None\n",
        )

        # Act
        handler = resolve_message_handler(f"{module}:on_message")

        # Assert
        assert callable(handler)
        assert handler.__name__ == "on_message"

    def test_a_missing_module_is_a_configuration_error(self):
        """The operator is told what could not be imported."""
        with pytest.raises(ConfigError, match="cannot import"):
            resolve_message_handler("no_such_module_for_fixwire:on_message")

    def test_a_missing_attribute_is_a_configuration_error(
        self, handler_module
    ):
        module = handler_module("attr_handlers", "x = 1\n")

        with pytest.raises(ConfigError, match="no attribute"):
            resolve_message_handler(f"{module}:on_message")

    def test_a_non_callable_attribute_is_refused(self, handler_module):
        """Pointing at a constant would fail only when the first order came."""
        module = handler_module("value_handlers", "on_message = 'nope'\n")

        with pytest.raises(ConfigError, match="not callable"):
            resolve_message_handler(f"{module}:on_message")

    def test_a_malformed_reference_is_refused_at_load(self, tmp_path):
        """The shape is checked before any import is attempted."""
        text = PLAINTEXT.replace(
            "require_tls = false",
            'require_tls = false\non_message = "missing-the-colon"',
        )

        with pytest.raises(ConfigError, match="on_message"):
            load_config(_write(tmp_path, text), environ={})

    def test_the_reference_can_come_from_the_environment(self, tmp_path):
        """Every key is reachable without editing the file."""
        config = load_config(
            _write(tmp_path, PLAINTEXT),
            environ={"FIXWIRE_SERVER__ON_MESSAGE": "mod:handler"},
        )

        assert config.server.on_message == "mod:handler"


class TestLogSettings:
    """A file sink is opt-in; rotation without one is refused."""

    def test_a_file_destination_and_rotation_are_accepted(self, tmp_path):
        # Arrange
        text = PLAINTEXT + f"""
[log]
file = "{tmp_path / 'fixwire.log'}"
max_bytes = 1024
backup_count = 3
"""

        # Act
        config = load_config(_write(tmp_path, text), environ={})

        # Assert
        assert config.log.file == tmp_path / "fixwire.log"
        assert config.log.max_bytes == 1024
        assert config.log.backup_count == 3

    def test_rotation_without_a_file_is_refused(self, tmp_path):
        """stdout cannot rotate; reject rather than ignore the setting."""
        text = PLAINTEXT + "\n[log]\nmax_bytes = 1024\n"

        with pytest.raises(ConfigError, match="max_bytes"):
            load_config(_write(tmp_path, text), environ={})

    def test_a_negative_rotation_size_is_refused(self, tmp_path):
        text = PLAINTEXT + '\n[log]\nfile = "fixwire.log"\nmax_bytes = -1\n'

        with pytest.raises(ConfigError, match="max_bytes"):
            load_config(_write(tmp_path, text), environ={})

    def test_the_log_file_can_come_from_the_environment(self, tmp_path):
        """Every key should be reachable without editing the file."""
        config = load_config(
            _write(tmp_path, PLAINTEXT),
            environ={"FIXWIRE_LOG__FILE": str(tmp_path / "fixwire.log")},
        )

        assert config.log.file == tmp_path / "fixwire.log"
