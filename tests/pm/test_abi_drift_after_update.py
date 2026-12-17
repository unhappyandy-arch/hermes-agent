"""「update 后 ABI 漂移」回归用例（t_f8d88965 ③）。

场景：一次 ``hermes update`` 用另一个 Python 接管/重建了依赖环境，facts.json 里仍留着
旧解释器写下的 ``python``/``abi_tag``。这正是「一次错 ABI 登记被无限静默沿用」的成型
路径（找茬 t_7486642d §3.2 Q1；``pm/environments.py`` 的 ``venv_python_version`` docstring
自承 update 会用不同 Python 重建依赖环境）。

单条命令跑两侧（下次升级后直接复跑）::

    venv/Scripts/python.exe -m pytest tests/pm/test_abi_drift_after_update.py -q

  * 登记侧（B2）：``pm.sync_venv`` 在 stamp 命中时不得沿用漂移记录 → InstallError + --repair；
  * 启动侧（B1）：``_ensure_windows_gateway_venv_imports`` 的 committed 早退前必须告警且不垫包。
"""
from __future__ import annotations

import logging
import os
import sys

import pytest

from pm import install
from pm.environments import install_state_dir, runtime_facts_path
from pm.install import InstallError
from pm.lock import Facts

from tests.hermes_cli import test_first_generation_carries_legacy_extras as _legacy

legacy_tree = pytest.fixture(_legacy.legacy_tree.__wrapped__)


def _current_version() -> str:
    return ".".join(str(part) for part in sys.version_info[:3])


def _drifted_environment(root, *, version: str | None = None):
    """facts.json 记着「旧解释器」的 ABI，物理环境是本解释器版本（漂移态）。"""
    package = install.get_package("venv") if root.joinpath("pyproject.toml").is_file() else None
    venv = install_state_dir(root) / "environments" / "gen1" / "venv"
    (venv / "Lib" / "site-packages").mkdir(parents=True)
    (venv / "pyvenv.cfg").write_text(
        f"home = fixture\nversion_info = {version or _current_version()}\n", encoding="utf-8")
    stamp = package.expected_stamp(["all"]) if package is not None else "stamp:1"
    Facts(runtime_facts_path(root)).record_state(
        "venv", stamp, ["all"], environment=venv,
        python="9.9.9", abi_tag="cpython-999")
    return venv


def test_recorded_abi_drift_is_refused_by_the_registration_gate(legacy_tree):
    """B2：stamp 命中＋记录漂移 → 拒绝沿用（修前是静默 no-op）。"""
    import pm

    _drifted_environment(legacy_tree)

    with pytest.raises(InstallError) as raised:
        pm.sync_venv([], explicit=True)

    assert "--repair" in str(raised.value), str(raised.value)


@pytest.mark.platforms("windows")
def test_recorded_abi_drift_is_not_trusted_at_gateway_startup(tmp_path, monkeypatch, caplog):
    """B1：committed 记录的 ABI 漂移 → 启动垫包前告警（修前是静默 return）。"""
    import gateway.run as gateway_run

    root = tmp_path / "root"
    (root / "gateway").mkdir(parents=True)
    generation = _drifted_environment(root)

    monkeypatch.setattr("pm.environments.committed_venv", lambda _root: generation)
    monkeypatch.setattr(gateway_run, "project_root_str", lambda: str(root))
    monkeypatch.setattr(sys, "path", list(sys.path))
    monkeypatch.delenv("VIRTUAL_ENV", raising=False)
    monkeypatch.delenv("PYTHONPATH", raising=False)

    with caplog.at_level(logging.DEBUG, logger="gateway.run"):
        gateway_run._ensure_windows_gateway_venv_imports()

    warnings = [record.getMessage() for record in caplog.records if record.levelno >= logging.WARNING]
    assert warnings, "committed 早退仍然静默：漂移记录被无条件信任"
    assert any("--repair" in message for message in warnings), warnings
    assert "VIRTUAL_ENV" not in os.environ
