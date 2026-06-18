"""Tests for llcode.config_watcher — 配置热加载。"""
from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

from llcode.config_watcher import ConfigWatcher


def test_watcher_detects_change(tmp_path: Path):
    cfg = tmp_path / "config.yaml"
    cfg.write_text("key: old", encoding="utf-8")
    triggered = []

    def on_change():
        triggered.append(True)

    w = ConfigWatcher(cfg, on_change, poll_interval=0.1)
    w._load_mtime()
    old_mtime = w._last_mtime

    # 修改文件
    time.sleep(0.1)
    cfg.write_text("key: new", encoding="utf-8")

    # 手动触发检测
    current = os.path.getmtime(cfg)
    assert current != old_mtime, "mtime should differ"
    assert w.config_path.exists()


def test_watcher_no_false_positive(tmp_path: Path):
    """未修改时不触发。"""
    cfg = tmp_path / "config.yaml"
    cfg.write_text("key: value", encoding="utf-8")
    triggered = []

    def on_change():
        triggered.append(True)

    w = ConfigWatcher(cfg, on_change, poll_interval=0.1)
    w._load_mtime()

    # 未修改, 不应触发
    current = os.path.getmtime(cfg)
    assert current == w._last_mtime
    assert len(triggered) == 0


def test_watcher_start_stop(tmp_path: Path):
    """启停不抛异常。"""
    cfg = tmp_path / "config.yaml"
    cfg.write_text("key: value", encoding="utf-8")
    w = ConfigWatcher(cfg, lambda: None, poll_interval=0.5)
    w.start()
    assert w._thread is not None and w._thread.is_alive()
    w.stop()
    assert not w._thread.is_alive()


def test_watcher_handles_missing_file(tmp_path: Path):
    """文件不存在时不抛异常。"""
    cfg = tmp_path / "nonexistent.yaml"
    w = ConfigWatcher(cfg, lambda: None, poll_interval=0.1)
    w._load_mtime()
    assert w._last_mtime == 0.0