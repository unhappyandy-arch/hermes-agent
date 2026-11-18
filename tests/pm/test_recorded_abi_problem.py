"""``abi_tag`` 的消费点：``recorded_abi_problem``（t_f8d88965 ③）。

找茬 t_7486642d §四-3 查明：``python``/``abi_tag`` 由 ``pm/install.py``（登记时设默认值）
与 ``pm/lock.py``（写进 facts.json）写入，全仓**没有任何读取点**——一旦登记进一条错 ABI
的记录，``_runtime_state_matches`` 命中即短路，坏记录被无限静默沿用。

本文件钉住消费点的判据：记录与本解释器不一致必须返回可行动的问题描述；一致、无记录、
记录里没有 abi_tag 的旧形态都不许误报（误报会把健康环境挡在门外）。
"""
from __future__ import annotations

import sys

from pm.environments import install_state_dir, recorded_abi_problem, runtime_facts_path
from pm.lock import Facts


def _checkout(tmp_path):
    root = tmp_path / "checkout"
    root.mkdir()
    return root


def _current_version() -> str:
    return ".".join(str(part) for part in sys.version_info[:3])


def _venv(root, *, version: str, name: str = "gen1"):
    """一个只有 pyvenv.cfg 的生成环境：消费点只读版本，不扫 site-packages。"""
    venv = install_state_dir(root) / "environments" / name / "venv"
    (venv / "Lib" / "site-packages").mkdir(parents=True)
    (venv / "pyvenv.cfg").write_text(f"home = fixture\nversion_info = {version}\n", encoding="utf-8")
    return venv


def _record(root, venv, **fields):
    Facts(runtime_facts_path(root)).record_state("venv", "stamp:1", ["all"], environment=venv, **fields)


def test_a_recorded_abi_tag_of_another_interpreter_is_consumed(tmp_path):
    """facts.json 记着别的 ABI 标签 = update 换了 Python，必须报出来（消费点存在）。"""
    root = _checkout(tmp_path)
    venv = _venv(root, version=_current_version())
    _record(root, venv, abi_tag="cpython-999", python=_current_version())

    problem = recorded_abi_problem(root, venv)

    assert problem, "记录的 abi_tag 与本解释器不一致却被放行——abi_tag 仍是只写不读"
    assert "abi_tag" in problem and "cpython-999" in problem, problem


def test_the_healthy_record_passes_silently(tmp_path):
    """本解释器登记的健康环境不得误报（误伤正常路径）。"""
    root = _checkout(tmp_path)
    venv = _venv(root, version=_current_version())
    _record(root, venv, abi_tag=sys.implementation.cache_tag, python=_current_version())

    assert recorded_abi_problem(root, venv) is None


def test_a_recorded_python_of_another_minor_is_consumed(tmp_path):
    root = _checkout(tmp_path)
    venv = _venv(root, version=_current_version())
    _record(root, venv, python="9.9.9")

    problem = recorded_abi_problem(root, venv)

    assert problem and "9.9.9" in problem, problem


def test_a_record_without_abi_tag_falls_back_to_the_venv_version(tmp_path):
    """补丁前写下的老记录没有 abi_tag：仍要能看出环境不是本解释器建的。"""
    root = _checkout(tmp_path)
    venv = _venv(root, version="3.99.9")
    _record(root, venv)

    problem = recorded_abi_problem(root, venv)

    assert problem and "3.99" in problem, problem


def test_no_record_at_all_is_not_a_false_alarm(tmp_path):
    """没有 facts.json（或没有 venv 记录）时只按 pyvenv.cfg 判；同版本=不指控。"""
    root = _checkout(tmp_path)
    venv = _venv(root, version=_current_version())

    assert recorded_abi_problem(root, venv) is None
