"""Tests for daemon mode (llcode start/stop/status)."""
from __future__ import annotations

import os
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from llcode.daemon import (
    PID_FILE,
    LOG_FILE,
    _is_pid_alive,
    daemon_status,
    is_running,
    read_pid,
    remove_pid,
    write_pid,
)


class TestPidFile:
    def test_write_and_read_pid(self, tmp_path, monkeypatch):
        """Write and read PID file."""
        pid_file = tmp_path / "test.pid"
        monkeypatch.setattr("llcode.daemon.PID_FILE", pid_file)

        write_pid(12345)
        assert read_pid() == 12345

    def test_read_pid_missing_file(self, tmp_path, monkeypatch):
        """Missing PID file should return None."""
        pid_file = tmp_path / "nonexistent.pid"
        monkeypatch.setattr("llcode.daemon.PID_FILE", pid_file)

        assert read_pid() is None

    def test_read_pid_empty_file(self, tmp_path, monkeypatch):
        """Empty PID file should return None."""
        pid_file = tmp_path / "empty.pid"
        pid_file.write_text("")
        monkeypatch.setattr("llcode.daemon.PID_FILE", pid_file)

        assert read_pid() is None

    def test_read_pid_invalid_content(self, tmp_path, monkeypatch):
        """Invalid PID file content should return None."""
        pid_file = tmp_path / "invalid.pid"
        pid_file.write_text("not_a_number")
        monkeypatch.setattr("llcode.daemon.PID_FILE", pid_file)

        assert read_pid() is None

    def test_remove_pid(self, tmp_path, monkeypatch):
        """Remove PID file should delete it."""
        pid_file = tmp_path / "remove.pid"
        pid_file.write_text("99999")
        monkeypatch.setattr("llcode.daemon.PID_FILE", pid_file)

        remove_pid()
        assert not pid_file.exists()

    def test_remove_pid_nonexistent(self, tmp_path, monkeypatch):
        """Remove nonexistent PID file should not error."""
        pid_file = tmp_path / "nope.pid"
        monkeypatch.setattr("llcode.daemon.PID_FILE", pid_file)

        remove_pid()  # Should not raise

    def test_write_pid_creates_dir(self, tmp_path, monkeypatch):
        """Writing PID should create parent directory if needed."""
        pid_file = tmp_path / "subdir" / "test.pid"
        monkeypatch.setattr("llcode.daemon.PID_FILE", pid_file)

        write_pid(42)
        assert pid_file.exists()
        assert read_pid() == 42


class TestIsPidAlive:
    def test_current_process_is_alive(self):
        """Current process PID should be alive."""
        assert _is_pid_alive(os.getpid()) is True

    def test_impossible_pid_is_not_alive(self):
        """A very large PID should not be alive."""
        assert _is_pid_alive(999999999) is False


class TestIsRunning:
    def test_not_running_when_no_pid_file(self, tmp_path, monkeypatch):
        """No PID file means not running."""
        pid_file = tmp_path / "no.pid"
        monkeypatch.setattr("llcode.daemon.PID_FILE", pid_file)

        assert is_running() is False

    def test_running_when_pid_is_current(self, tmp_path, monkeypatch):
        """PID file with current process means running."""
        pid_file = tmp_path / "current.pid"
        pid_file.write_text(str(os.getpid()))
        monkeypatch.setattr("llcode.daemon.PID_FILE", pid_file)

        assert is_running() is True

    def test_not_running_when_pid_is_dead(self, tmp_path, monkeypatch):
        """PID file with dead process means not running."""
        pid_file = tmp_path / "dead.pid"
        pid_file.write_text("999999999")
        monkeypatch.setattr("llcode.daemon.PID_FILE", pid_file)

        assert is_running() is False


class TestDaemonStatus:
    def test_status_not_running(self, tmp_path, monkeypatch):
        """Status when no daemon is running."""
        pid_file = tmp_path / "status.pid"
        monkeypatch.setattr("llcode.daemon.PID_FILE", pid_file)

        status = daemon_status()
        assert status["running"] is False
        assert status["pid"] is None

    def test_status_running(self, tmp_path, monkeypatch):
        """Status when daemon is running (current process)."""
        pid_file = tmp_path / "status.pid"
        pid_file.write_text(str(os.getpid()))
        monkeypatch.setattr("llcode.daemon.PID_FILE", pid_file)

        status = daemon_status()
        assert status["running"] is True
        assert status["pid"] == os.getpid()


class TestStartDaemon:
    def test_start_fails_when_already_running(self, tmp_path, monkeypatch):
        """Starting when already running should return 1."""
        pid_file = tmp_path / "start.pid"
        pid_file.write_text(str(os.getpid()))
        monkeypatch.setattr("llcode.daemon.PID_FILE", pid_file)

        from llcode.daemon import start_daemon
        result = start_daemon()
        assert result == 1

    def test_start_daemon_launches_process(self, tmp_path, monkeypatch):
        """Starting daemon should launch a subprocess."""
        pid_file = tmp_path / "launch.pid"
        log_file = tmp_path / "launch.log"
        monkeypatch.setattr("llcode.daemon.PID_FILE", pid_file)
        monkeypatch.setattr("llcode.daemon.LOG_FILE", log_file)

        # Mock subprocess.Popen to avoid actually starting
        mock_proc = MagicMock()
        mock_proc.pid = 12345
        mock_proc.poll.return_value = None  # Still running

        with patch("llcode.daemon.subprocess.Popen", return_value=mock_proc) as mock_popen:
            from llcode.daemon import start_daemon
            result = start_daemon()

        assert result == 0
        assert mock_popen.called
        # PID file should be written
        assert pid_file.read_text() == "12345"


class TestStopDaemon:
    def test_stop_when_not_running(self, tmp_path, monkeypatch):
        """Stopping when not running should return 1."""
        pid_file = tmp_path / "stop.pid"
        monkeypatch.setattr("llcode.daemon.PID_FILE", pid_file)

        from llcode.daemon import stop_daemon
        result = stop_daemon()
        assert result == 1

    def test_stop_dead_process(self, tmp_path, monkeypatch):
        """Stopping a dead process should clean up PID file."""
        pid_file = tmp_path / "dead_stop.pid"
        pid_file.write_text("999999999")
        monkeypatch.setattr("llcode.daemon.PID_FILE", pid_file)

        from llcode.daemon import stop_daemon
        result = stop_daemon()
        assert result == 1
        # PID file should be cleaned up
        assert not pid_file.exists()


class TestCLIDaemonCommands:
    def test_start_command_has_foreground_flag(self):
        from llcode.cli import build_parser
        parser = build_parser()
        args = parser.parse_args(["start", "--foreground"])
        assert args.foreground is True

    def test_start_command_default_no_foreground(self):
        from llcode.cli import build_parser
        parser = build_parser()
        args = parser.parse_args(["start"])
        assert args.foreground is False

    def test_stop_command(self):
        from llcode.cli import build_parser
        parser = build_parser()
        args = parser.parse_args(["stop"])
        assert args.command == "stop"

    def test_status_command(self):
        from llcode.cli import build_parser
        parser = build_parser()
        args = parser.parse_args(["status"])
        assert args.command == "status"
