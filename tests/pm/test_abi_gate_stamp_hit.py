"""B2 闸门：stamp 命中（``current=True``）不得跳过 ABI 复核（t_f8d88965 ①）。

找茬 t_7486642d §四-1：``_runtime_state_matches`` 命中 → ``current=True`` →
``_commit_selection`` 的 ``if not current:`` 整块跳过，B2 闸与 ``record_state`` 零执行。
于是「一次错 ABI 登记」被后续每次 ``pm install``／``hermes update`` 的同步静默沿用。

本文件走真实同步链（``pm.sync_venv`` → ``_sync_locked`` → ``_commit_selection``），
按假包自己的 ``expected_stamp`` 记一条 committed 环境，使 stamp 真命中（不 monkeypatch
匹配函数），再让这条记录带上与本解释器不符的 ABI：
  * 不一致 → 必须 fail-closed 拒绝沿用，并指向 ``pm install --repair``；
  * 一致 → 必须照旧静默（不重建、不报错），不许误伤健康路径。
"""
from __future__ import annotations

import sys

import pytest

from pm import install
from pm.environments import install_state_dir, runtime_facts_path
from pm.install import InstallError
from pm.lock import Facts

from tests.hermes_cli import test_first_generation_carries_legacy_extras as _legacy

# 复用「有 pre-PM venv、还没有 PM facts」的树 + 假 venv 包（真 sync 链，假构建后端）。
legacy_tree = pytest.fixture(_legacy.legacy_tree.__wrapped__)


def _current_version() -> str:
    return ".".join(str(part) for part in sys.version_info[:3])


def _commit(root, *, version: str, name: str = "gen1", abi_tag=None, python=None):
    """按假包的真实 stamp 记一条 committed 环境：``_runtime_state_matches`` 会真命中。"""
    package = install.get_package("venv")
    venv = install_state_dir(root) / "environments" / name / "venv"
    (venv / "Lib" / "site-packages").mkdir(parents=True)
    (venv / "pyvenv.cfg").write_text(f"home = fixture\nversion_info = {version}\n", encoding="utf-8")
    fields = {}
    if abi_tag is not None:
        fields["abi_tag"] = abi_tag
    if python is not None:
        fields["python"] = python
    Facts(runtime_facts_path(root)).record_state(
        "venv", package.expected_stamp(["all"]), ["all"], environment=venv, **fields)
    return venv


def _recorded_abi_tag(root):
    return (Facts(runtime_facts_path(root)).get("venv") or {}).get("abi_tag")


def test_a_stamp_hit_with_a_foreign_recorded_abi_is_refused(legacy_tree):
    """RED（修前）：stamp 命中 → 整块跳过 → 错 ABI 记录被静默沿用，不抛任何错。"""
    import pm

    _commit(legacy_tree, version=_current_version(), abi_tag="cpython-999", python=_current_version())

    with pytest.raises(InstallError) as raised:
        pm.sync_venv([], explicit=True)

    message = str(raised.value)
    assert "abi_tag" in message or "ABI" in message, message
    assert "--repair" in message, message
    # 坏记录没有被"沿用后重写"，也没有被悄悄刷新成健康标签。
    assert _recorded_abi_tag(legacy_tree) == "cpython-999"


def test_a_stamp_hit_with_a_foreign_venv_version_is_refused(legacy_tree):
    """老记录没有 abi_tag（补丁前写的）：仍按 pyvenv.cfg 版本 fail-closed。"""
    import pm

    _commit(legacy_tree, version="3.99.9")

    with pytest.raises(InstallError) as raised:
        pm.sync_venv([], explicit=True)

    assert "--repair" in str(raised.value), str(raised.value)


def test_a_stamp_hit_on_a_healthy_record_stays_a_silent_noop(legacy_tree):
    """健康环境（本机 ABI 正确）必须照常无告警、不重建。"""
    import pm

    _commit(legacy_tree, version=_current_version(),
            abi_tag=sys.implementation.cache_tag, python=_current_version())

    pm.sync_venv([], explicit=True)

    assert install.get_package("venv").applied == [], "健康环境被重建了：B2 复核误伤正常路径"
    assert _recorded_abi_tag(legacy_tree) == sys.implementation.cache_tag
