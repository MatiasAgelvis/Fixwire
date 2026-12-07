"""Operator configuration: file, environment, and the contradictions we refuse.

The point of these tests is that an operator can be told *which key* is wrong
before the process binds a socket, so most of them assert on the message.
"""

from pathlib import Path

import pytest

from fixwire.config import ConfigError, load_config
from fixwire.core.session import SessionRole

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
