"""analysis_gui 검증.

    python -m pytest analysis_gui/tests -q          (저장소 폴더에서)

core: 예제 읽기, 경로 절대화, 실행 명령, 비교표.   GUI: 화면 없이(offscreen) 폼 ↔ YAML 동기화, 실제 해석 1건.
"""
import json
import os
import sys
import time

import pytest
import yaml

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, REPO)
from analysis_gui import core  # noqa: E402
from analysis_gui.fields import FORMS  # noqa: E402


# --------------------------------------------------------------------------- core

@pytest.mark.parametrize("key", list(core.SOLVERS))
def test_examples_load_with_absolute_geometry(key):
    for ex in core.SOLVERS[key].examples:
        d = core.load_example(key, ex)
        steps = []

        def walk(o):
            if isinstance(o, dict):
                for k, v in o.items():
                    if k == "step_file" and isinstance(v, str):
                        steps.append(v)
                    walk(v)
            elif isinstance(o, list):
                for v in o:
                    walk(v)
        walk(d)
        assert steps, f"{ex.label}: 형상 파일 경로가 없습니다"
        for s in steps:
            assert os.path.isabs(s) and os.path.exists(s), s


def test_form_paths_exist_in_examples():
    """주요 입력 폼의 항목 대부분이 예제 입력에 실제로 있는 키인지 (오타 방지)."""
    for key, specs in FORMS.items():
        d = core.load_example(key, core.SOLVERS[key].examples[0])
        fields = [f for f in specs if not isinstance(f, tuple)]
        found = [f for f in fields if core.get_path(d, f.path) is not None]
        assert len(found) >= 0.6 * len(fields), (key, [f.label for f in fields if f not in found])


def test_get_set_path():
    d = {"a": {"b": 1}, "l": [{"x": 1}]}
    assert core.get_path(d, ("a", "b")) == 1
    assert core.get_path(d, ("l", 0, "x")) == 1
    assert core.get_path(d, ("a", "zz", "q")) is None
    core.set_path(d, ("a", "c", "d"), 5)
    assert d["a"]["c"]["d"] == 5
    core.set_path(d, ("l", 0, "x"), 7)
    assert d["l"][0]["x"] == 7
    core.set_path(d, ("a", "b"), None)
    assert "b" not in d["a"]
    assert core.set_path(d, ("l", 3, "x"), 1) is False


def test_absolutize_keeps_missing_and_absolute(tmp_path):
    (tmp_path / "w.step").write_text("x")
    d = core.absolutize_paths({"geometry": {"step_file": "w.step"}, "a": {"input": "nope.yaml"},
                               "b": {"step_file": "/abs/x.step"}, "name": "w.step"}, str(tmp_path))
    assert d["geometry"]["step_file"] == str(tmp_path / "w.step")
    assert d["a"]["input"] == "nope.yaml"
    assert d["b"]["step_file"] == "/abs/x.step"
    assert d["name"] == "w.step"                  # 경로 키가 아니면 그대로


def test_prepare_run_commands(tmp_path):
    for key in core.SOLVERS:
        d = core.load_example(key, core.SOLVERS[key].examples[0])
        out = tmp_path / key
        prog, args, cwd = core.prepare_run(key, d, str(out), mode="two_way" if key == "coupled" else None)
        assert prog == sys.executable and os.path.isdir(cwd)
        if key == "structure":
            cfg = json.loads((out / core.RUN_INPUT_JSON).read_text(encoding="utf-8"))
            assert "step_file" not in cfg and args[2].endswith("bracket.step")
            assert args[args.index("-o") + 1] == str(out)
        else:
            cfg = yaml.safe_load((out / core.RUN_INPUT_YAML).read_text(encoding="utf-8"))
            assert cfg
            if key in ("fem_dynamics", "mbd"):
                assert cfg["output"]["dir"] == str(out)
                assert args[2:4] == ["dynfem", "run" if key == "fem_dynamics" else "mbd"]
            else:
                assert args[args.index("--out") + 1] == str(out)
        if key == "coupled":
            assert args[args.index("--mode") + 1] == "two_way"
            assert os.path.isabs(cfg["aero"]["input"]["geometry"]["step_file"])
            assert os.path.isabs(cfg["structure"]["input"]["step_file"])


def test_prepare_run_missing_step(tmp_path):
    with pytest.raises(ValueError):
        core.prepare_run("structure", {"loads": []}, str(tmp_path))


def test_compare_against_saved_wing_pylon():
    """저장소의 wing_pylon 단방향/양방향 결과로 비교표를 만들면 comparison.md (compare_modes.py) 값과 같아야 함."""
    base = os.path.join(REPO, "multiphysics", "examples", "wing_pylon")
    one = core.load_coupled_summary(os.path.join(base, "results"))
    two = core.load_coupled_summary(os.path.join(base, "results_two_way"))
    if not (one and two):
        pytest.skip("저장된 연동 결과 없음")
    rows = {r[0]: r for r in core.compare_coupled(one, two)[0]}
    assert rows["최대 von Mises [MPa]"][1] == pytest.approx(3.546, rel=2e-3)
    assert rows["최대 von Mises [MPa]"][2] == pytest.approx(13.8, rel=2e-3)
    assert rows["날개 최대 피치 [deg]"][1] == pytest.approx(5.759, rel=2e-3)   # results.csv 에서 채운 값
    assert rows["구조 최대 힘 [N]"][3] == pytest.approx(3.14, rel=5e-3)


def test_flatten_scalars():
    rows = dict(core.flatten_scalars({"a": 1.23456, "b": {"c": [1, 2, 3], "d": list(range(10))}, "e": None}))
    assert rows == {"a": "1.235", "b.c": "[1, 2, 3]"}


# --------------------------------------------------------------------------- GUI (화면 없이)

@pytest.fixture(scope="module")
def qapp():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    QtWidgets = pytest.importorskip("PySide6.QtWidgets")
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def test_window_and_form_yaml_sync(qapp):
    from analysis_gui.app import MainWindow
    w = MainWindow()
    assert set(w.pages) == set(core.SOLVERS)
    p = w.pages["coupled"]
    ed = next(e for e in p.form.editors if e.spec.path == ("aero", "input", "flow", "velocity"))
    ed.w.setText("35")
    ed.w.editingFinished.emit()
    assert p.data["aero"]["input"]["flow"]["velocity"] == 35.0
    assert core.parse_yaml(p.yaml_edit.toPlainText())["aero"]["input"]["flow"]["velocity"] == 35.0
    # YAML 탭에서 고치면 폼에 반영
    txt = p.yaml_edit.toPlainText().replace("alpha: 6.0", "alpha: 4.0")
    p.yaml_edit.setPlainText(txt)
    assert p.apply_yaml()
    a = next(e for e in p.form.editors if e.spec.path == ("aero", "input", "flow", "alpha"))
    assert a.w.text() == "4"
    # 표 편집: 하중 행의 force 값을 바꾸면 입력 dict 에 반영
    s = w.pages["structure"]
    t = next(e for e in s.form.editors if e.spec.path == ("loads",)).w
    col = t.columns.index("force")
    t.table.item(0, col).setText("[0, 0, -1000]")
    assert s.data["loads"][0]["force"] == [0, 0, -1000]
    assert s.data["loads"][0]["select"]                         # 다른 키는 유지
    w.close()


def test_run_structure_example_end_to_end(qapp, tmp_path):
    """GUI 페이지로 L형 브래킷 정적 해석을 실제로 실행 (step_fea, 약 30 s)."""
    pytest.importorskip("gmsh")
    pytest.importorskip("pyamg")
    from analysis_gui.app import AnalysisPage
    p = AnalysisPage("structure")
    p.out_edit.setText(str(tmp_path))
    core.set_path(p.data, ("mesh", "size"), 6.0)
    p._sync_yaml()
    p.run()
    t0 = time.time()
    while p.runner.running() and time.time() - t0 < 300:
        qapp.processEvents()
        time.sleep(0.05)
    log = p.log_view.toPlainText()
    assert "완료" in p.progress.format(), log[-2000:]
    S = core.find_summary(p.run_dir)
    assert S and S["최대 von Mises (MPa)"] > 0
    assert p.viewer.key_table.rowCount() > 3
    assert any(f.endswith(".png") for f in core.list_result_files(p.run_dir))
