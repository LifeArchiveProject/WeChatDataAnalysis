from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from wechat_decrypt_tool import native_core_broker


def test_windows_and_macos_broker_first_start_has_a_sixty_second_default_budget() -> None:
    with (
        patch.dict(os.environ, {}, clear=True),
        patch.object(native_core_broker.sys, "platform", "darwin"),
    ):
        assert native_core_broker._startup_timeout_seconds() == 60.0

    with (
        patch.dict(os.environ, {}, clear=True),
        patch.object(native_core_broker.sys, "platform", "win32"),
    ):
        assert native_core_broker._startup_timeout_seconds() == 60.0


def test_broker_startup_timeout_environment_still_overrides_platform_default() -> None:
    with (
        patch.dict(
            os.environ,
            {native_core_broker.ENV_NATIVE_CORE_STARTUP_TIMEOUT_MS: "7000"},
            clear=True,
        ),
        patch.object(native_core_broker.sys, "platform", "darwin"),
    ):
        assert native_core_broker._startup_timeout_seconds() == 7.0


def test_broker_log_tail_is_bounded_to_the_current_run(tmp_path: Path) -> None:
    log_path = tmp_path / "native-core-broker.log"
    previous = b"old sensitive output\n"
    log_path.write_bytes(
        previous
        + b"wechatdb_broker ready endpoint=\\\\.\\pipe\\secret\n"
        + b"Broker stopped: I/O error\n"
    )

    tail = native_core_broker._broker_log_tail(log_path, len(previous))

    assert "old sensitive output" not in tail
    assert "endpoint=<redacted>" in tail
    assert "Broker stopped: I/O error" in tail


def test_broker_startup_timeout_preserves_last_native_error() -> None:
    process = SimpleNamespace(poll=lambda: None)
    with (
        patch.object(
            native_core_broker.time,
            "monotonic",
            side_effect=[0.0, 0.0, 0.0, 1.0],
        ),
        patch.object(native_core_broker.time, "sleep"),
        patch.object(
            native_core_broker,
            "NativeCoreClient",
            side_effect=native_core_broker.NativeCoreUnavailableError("I/O error (-4)"),
        ),
    ):
        try:
            native_core_broker._wait_until_ready(
                process,
                client_path=Path("wechatdb_client.dll"),
                endpoint="test-endpoint",
                timeout=0.5,
            )
        except native_core_broker.NativeCoreUnavailableError as exc:
            assert "Last native error: I/O error (-4)" in str(exc)
        else:
            raise AssertionError("broker startup timeout must fail")


_IDENTITY_FAILURE = b"Cannot create device identity: broker unavailable\n"


@pytest.mark.parametrize(
    ("platform", "source", "code", "output", "expect_hint"),
    [
        ("macos", True, 4, _IDENTITY_FAILURE, True),
        ("macos", True, 4, None, True),
        ("macos", True, 4, b"Different failure\n", False),
        ("macos", True, 1, b"", False),
        ("macos", False, 4, _IDENTITY_FAILURE, False),
        ("windows", True, 4, _IDENTITY_FAILURE, False),
    ],
)
def test_security_server_hint_uses_current_broker_failure(
    tmp_path, monkeypatch, platform, source, code, output, expect_hint
) -> None:
    broker = tmp_path / "wechatdb_broker"
    broker.touch()
    (tmp_path / native_core_broker._client_name()).touch()
    manifest = SimpleNamespace(
        platform=platform, source_runtime=source, development_build=False, build_id="test"
    )
    monkeypatch.setattr(native_core_broker, "_process", None)
    monkeypatch.setattr(
        native_core_broker, "_required_native_core_build_manifest", lambda path: manifest
    )
    env = {native_core_broker.ENV_NATIVE_CORE_BROKER: str(broker)}
    if output is not None:
        env["WECHAT_TOOL_DATA_DIR"] = str(tmp_path)
        (tmp_path / "logs").mkdir()
        (tmp_path / "logs/native-core-broker.log").write_bytes(_IDENTITY_FAILURE)
    process = Mock(pid=1234, returncode=code)
    process.poll.return_value = code

    def launch(command, *, stdout, **kwargs):
        if output is not None:
            stdout.write(output)
        return process

    monkeypatch.setattr(native_core_broker.subprocess, "Popen", launch)
    with (
        patch.dict(os.environ, env, clear=True),
        pytest.raises(native_core_broker.NativeCoreUnavailableError) as caught,
    ):
        native_core_broker.ensure_native_core_broker(export_only=True)

    process.wait.assert_called_once()
    assert f"exited during startup with code {code}" in str(caught.value)
    notes = getattr(caught.value, "__notes__", [])
    if expect_hint:
        assert len(notes) == 1
        assert "com.apple.SecurityServer" in notes[0]
        assert "mach-lookup" in notes[0]
        assert str(tmp_path) not in notes[0]
    else:
        assert not notes


@patch.object(native_core_broker.sys, "platform", "win32")
def test_broker_validates_controlled_distribution_against_client_artifact(
    tmp_path: Path,
) -> None:
    broker_path = tmp_path / "wechatdb_broker.exe"
    client_path = tmp_path / "wechatdb_client.dll"
    broker_path.write_bytes(b"broker")
    client_path.write_bytes(b"client")
    manifest = object()
    process = SimpleNamespace(poll=lambda: None)
    original = (
        native_core_broker._process,
        native_core_broker._owned_endpoint,
        native_core_broker._owned_database_roots,
        native_core_broker._owned_database_disabled,
        native_core_broker._active_operations,
    )
    try:
        native_core_broker._process = None
        native_core_broker._owned_endpoint = ""
        native_core_broker._owned_database_roots = ()
        native_core_broker._owned_database_disabled = False
        native_core_broker._active_operations = 0
        with (
            patch.object(
                native_core_broker,
                "resolve_native_core_broker",
                return_value=broker_path,
            ),
            patch.object(
                native_core_broker,
                "_required_native_core_build_manifest",
                return_value=manifest,
            ) as require_manifest,
            patch.object(native_core_broker, "_new_endpoint", return_value="test-endpoint"),
            patch.object(native_core_broker, "_resolve_broker_trust_key", return_value=""),
            patch.object(native_core_broker, "_broker_child_environment", return_value={}),
            patch.object(
                native_core_broker,
                "_broker_log_file",
                return_value=native_core_broker.subprocess.DEVNULL,
            ),
            patch.object(native_core_broker.subprocess, "Popen", return_value=process),
            patch.object(native_core_broker, "_wait_until_ready"),
            patch.object(native_core_broker, "close_native_core_client"),
            patch.object(native_core_broker, "_install_owned_environment"),
        ):
            assert native_core_broker.ensure_native_core_broker(export_only=True) == (
                "test-endpoint"
            )

        require_manifest.assert_called_once_with(client_path)
    finally:
        (
            native_core_broker._process,
            native_core_broker._owned_endpoint,
            native_core_broker._owned_database_roots,
            native_core_broker._owned_database_disabled,
            native_core_broker._active_operations,
        ) = original


def test_last_export_only_operation_stops_owned_broker() -> None:
    original = (
        native_core_broker._process,
        native_core_broker._owned_database_disabled,
        native_core_broker._active_operations,
    )
    try:
        native_core_broker._process = object()
        native_core_broker._owned_database_disabled = True
        native_core_broker._active_operations = 1
        operation = native_core_broker.NativeCoreManagedOperation("test-endpoint")

        with patch.object(native_core_broker, "stop_native_core_broker") as stop:
            operation.close()

        stop.assert_called_once_with()
        assert native_core_broker._active_operations == 0
    finally:
        (
            native_core_broker._process,
            native_core_broker._owned_database_disabled,
            native_core_broker._active_operations,
        ) = original


@pytest.mark.parametrize("state", ["absent", "dead", "export", "database"])
def test_export_preference_selects_mode_without_replacing_live_broker(monkeypatch, state):
    process = None if state == "absent" else Mock()
    if process is not None:
        process.poll.return_value = 1 if state == "dead" else None
    monkeypatch.setattr(native_core_broker, "_process", process)
    monkeypatch.setattr(native_core_broker, "_owned_database_disabled", state == "export")
    monkeypatch.setattr(native_core_broker, "_active_operations", 0)
    with (
        patch.object(native_core_broker, "ensure_native_core_broker", return_value="endpoint") as ensure,
        patch.object(native_core_broker, "stop_native_core_broker"),
    ):
        with native_core_broker.managed_native_core_operation(prefer_export_only=True):
            assert native_core_broker._active_operations == 1
        assert native_core_broker._active_operations == 0
    ensure.assert_called_once_with(database_root=None, export_only=state != "database")


def test_strict_export_only_still_rejects_busy_database_broker(monkeypatch):
    process = Mock()
    process.poll.return_value = None
    monkeypatch.setattr(native_core_broker, "_process", process)
    monkeypatch.setattr(native_core_broker, "_owned_database_disabled", False)
    monkeypatch.setattr(native_core_broker, "_active_operations", 1)
    with pytest.raises(native_core_broker.NativeCoreUnavailableError, match="BUSY with 1"):
        native_core_broker.managed_native_core_operation(export_only=True)
    assert native_core_broker._active_operations == 1


@pytest.mark.parametrize("options", [{"export_only": True}, {"database_root": Path("unused")}])
def test_export_preference_rejects_conflicting_requirements(options):
    with pytest.raises(native_core_broker.NativeCoreProtocolError, match="cannot be combined"):
        native_core_broker.managed_native_core_operation(prefer_export_only=True, **options)
