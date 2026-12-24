"""B1 闸门：committed 早退前必须复核 ABI（t_f8d88965 ②）。

找茬 t_7486642d §四-2：``gateway/run.py`` 的 ``if committed_venv(project_root) is not None:
return`` 无条件相信 facts.json——只要有 committed 记录就静默返回，B1 闸（legacy fallback
的 ``venv_abi_problem``）永不触发，错 ABI 的登记在启动路径上完全无声。

本文件钉住：committed 记录的 ABI 与本解释器不符时必须**告警且可行动**（指向
``pm install --repair``）并仍然不垫包；本解释器登记的健康记录必须保持零告警。
"""
from __future__ import annotations

import logging
import os
import sys

import pytest

from pm.environments import install_state_dir, runtime_facts_path
from pm.lock import Facts


def _current_version() -> str:
    return ".".join(str(part) for part in sys.version_info[:3])


def _generation(root, *, version: str, name: str = "gen1"):
    """一个 committed 生成环境（有 pyvenv.cfg、有 site-packages）。"""
    venv = install_state_dir(root) / "environments" / name / "venv"
    (venv / "Lib" / "site-packages").mkdir(parents=True)
    (venv / "pyvenv.cfg").write_text(f"home = fixture\nversion_info = {version}\n", encoding="utf-8")
    return venv


def _record(root, venv, **fields):
    Facts(runtime_facts_path(root)).record_state("venv", "stamp:1", ["all"], environment=venv, **fields)


def _startup(tmp_path, monkeypatch, root, generation):
    """按线上形态调启动垫包：committed 记录命中，走那条早退分支。"""
    import gateway.run as gateway_run

    monkeypatch.setattr("pm.environments.committed_venv", lambda _root: generation)
    monkeypatch.setattr(gateway_run, "project_root_str", lambda: str(root))
    monkeypatch.setattr(sys, "path", list(sys.path))
    monkeypatch.delenv("VIRTUAL_ENV", raising=False)
    monkeypatch.delenv("PYTHONPATH", raising=False)
    return gateway_run


def _warnings(caplog):
    return [record.getMessage() for record in caplog.records if record.levelno >= logging.WARNING]


@pytest.mark.platforms("windows")
def test_a_committed_generation_of_another_abi_is_not_trusted(tmp_path, monkeypatch, caplog):
    """RED（修前）：committed 命中就静默 return，一个告警都没有。"""
    root = tmp_path / "root"
    (root / "gateway").mkdir(parents=True)
    generation = _generation(root, version=_current_version())
    _record(root, generation, abi_tag="cpython-999", python=_current_version())
    gateway_run = _startup(tmp_path, monkeypatch, root, generation)

    with caplog.at_level(logging.DEBUG, logger="gateway.run"):
        gateway_run._ensure_windows_gateway_venv_imports()

    warnings = _warnings(caplog)
    assert warnings, "committed 早退仍然静默：B1 闸在启动路径上零触发"
    assert any("--repair" in message for message in warnings), warnings
    assert any("abi_tag" in message or "ABI" in message for message in warnings), warnings
    # 告警之外仍不垫包：错 ABI 的生成环境与 legacy 候选都不得进 sys.path。
    assert str(generation / "Lib" / "site-packages") not in sys.path
    assert "VIRTUAL_ENV" not in os.environ


@pytest.mark.platforms("windows")
def test_a_committed_generation_of_a_foreign_python_is_not_trusted(tmp_path, monkeypatch, caplog):
    """老记录没有 abi_tag（补丁前写的）：仍按 pyvenv.cfg 版本告警。"""
    root = tmp_path / "root"
    (root / "gateway").mkdir(parents=True)
    generation = _generation(root, version="3.99.9")
    _record(root, generation)
    gateway_run = _startup(tmp_path, monkeypatch, root, generation)

    with caplog.at_level(logging.DEBUG, logger="gateway.run"):
        gateway_run._ensure_windows_gateway_venv_imports()

    warnings = _warnings(caplog)
    assert warnings, "错 Python 版本的 committed 记录被静默信任"
    assert any("--repair" in message for message in warnings), warnings


@pytest.mark.platforms("windows")
def test_a_committed_generation_of_this_abi_stays_silent(tmp_path, monkeypatch, caplog):
    """健康环境（本机 ABI 正确）必须零告警、行为不变（不垫包、不设 VIRTUAL_ENV）。"""
    root = tmp_path / "root"
    (root / "gateway").mkdir(parents=True)
    generation = _generation(root, version=_current_version())
    _record(root, generation, abi_tag=sys.implementation.cache_tag, python=_current_version())
    legacy = root / "venv"
    (legacy / "Lib" / "site-packages").mkdir(parents=True)
    gateway_run = _startup(tmp_path, monkeypatch, root, generation)
    monkeypatch.setenv("VIRTUAL_ENV", str(legacy))

    with caplog.at_level(logging.DEBUG, logger="gateway.run"):
        gateway_run._ensure_windows_gateway_venv_imports()

    assert _warnings(caplog) == [], "健康环境被误伤：出现了本不该有的告警"
    assert str((legacy / "Lib" / "site-packages").resolve()) not in sys.path
    assert os.environ["VIRTUAL_ENV"] == str(legacy)
