"""구조-동역학-공력 통합 해석 GUI (PySide6).

    python -m analysis_gui            (저장소 폴더에서)
    python analysis_gui/app.py

왼쪽에서 해석을 고르고 → 예제를 불러오거나 입력 파일을 열어 '주요 입력'/'전체 입력(YAML)' 을 고친 뒤 → [해석 실행].
해석은 각 솔버의 명령행을 별도 프로세스로 실행하므로 창이 멈추지 않고, [중지] 로 끝낼 수 있습니다.
실행 기록은 실시간으로, 결과(그림·report.md·summary.json)는 '결과' 탭에 나옵니다.
"""
from __future__ import annotations

import codecs
import datetime as _dt
import os
import re
import sys
import time

if __package__ in (None, ""):                       # python analysis_gui/app.py 로 실행할 때
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    __package__ = "analysis_gui"

from PySide6 import QtCore, QtGui, QtWidgets         # noqa: E402

from analysis_gui import core                        # noqa: E402
from analysis_gui.fields import FORMS                # noqa: E402
from analysis_gui.widgets import FormPanel, ResultViewer   # noqa: E402

Qt = QtCore.Qt
STAGE_RE = re.compile(r"^\s*\[(\d+)/(\d+)\]\s*(.*)")
PERCENT_RE = re.compile(r"진행\s+(\d+)%")
MODE_LABEL = {"one_way": "단방향", "two_way": "양방향"}


# --------------------------------------------------------------------------- 실행기

class JobRunner(QtCore.QObject):
    """명령 여러 개를 차례로 실행 (QProcess). 출력은 줄 단위로 line 신호."""
    line = QtCore.Signal(str)
    stage = QtCore.Signal(int, int, str)
    percent = QtCore.Signal(int)
    step_started = QtCore.Signal(str)
    finished = QtCore.Signal(bool, str)          # 성공 여부, 메시지

    def __init__(self, parent=None):
        super().__init__(parent)
        self.proc = None
        self.queue = []
        self.stopped = False
        self._dec = None
        self._buf = ""

    def running(self):
        return self.proc is not None

    def start(self, jobs):
        """jobs: [(label, program, args, cwd)]"""
        self.queue = list(jobs)
        self.stopped = False
        self._next()

    def stop(self):
        self.stopped = True
        self.queue = []
        if self.proc:
            self.proc.kill()

    def _next(self):
        if not self.queue:
            self.proc = None
            self.finished.emit(True, "완료")
            return
        label, prog, args, cwd = self.queue.pop(0)
        self.step_started.emit(label)
        self.line.emit(f"$ {os.path.basename(prog)} {' '.join(args)}\n  (실행 폴더: {cwd})")
        p = QtCore.QProcess(self)
        env = QtCore.QProcessEnvironment.systemEnvironment()
        for k, v in core.run_env().items():
            env.insert(k, v)
        p.setProcessEnvironment(env)
        p.setWorkingDirectory(cwd)
        p.setProcessChannelMode(QtCore.QProcess.MergedChannels)
        p.readyReadStandardOutput.connect(self._read)
        p.finished.connect(self._done)
        p.errorOccurred.connect(self._error)
        self._dec = codecs.getincrementaldecoder("utf-8")(errors="replace")
        self._buf = ""
        self.proc = p
        p.start(prog, args)

    def _read(self):
        if not self.proc:
            return
        self._buf += self._dec.decode(bytes(self.proc.readAllStandardOutput()))
        *lines, self._buf = self._buf.replace("\r\n", "\n").split("\n")
        for ln in lines:
            self.line.emit(ln)
            m = STAGE_RE.match(ln)
            if m:
                self.stage.emit(int(m.group(1)), int(m.group(2)), m.group(3))
            m = PERCENT_RE.search(ln)
            if m:
                self.percent.emit(int(m.group(1)))

    def _error(self, err):
        if err == QtCore.QProcess.FailedToStart and self.proc:
            self.line.emit(f"[실행 실패] {self.proc.errorString()}")
            self.proc = None
            self.finished.emit(False, "실행 실패")

    def _done(self, code, status):
        self._read()
        if self._buf:
            self.line.emit(self._buf)
            self._buf = ""
        if self.stopped:
            self.proc = None
            self.finished.emit(False, "사용자가 중지함")
        elif code != 0 or status != QtCore.QProcess.NormalExit:
            self.proc = None
            self.queue = []
            self.finished.emit(False, f"오류로 끝남 (종료 코드 {code})")
        else:
            self._next()


# --------------------------------------------------------------------------- 해석 페이지

class AnalysisPage(QtWidgets.QWidget):
    status = QtCore.Signal(str)

    def __init__(self, solver_key, parent=None):
        super().__init__(parent)
        self.key = solver_key
        self.solver = core.SOLVERS[solver_key]
        self.data = {}
        self.input_path = None           # 마지막으로 열거나 저장한 입력 파일
        self.yaml_dirty = False
        self.run_dir = None
        self.t0 = None
        self.runner = JobRunner(self)
        self.runner.line.connect(self._log)
        self.runner.stage.connect(self._stage)
        self.runner.percent.connect(self._percent)
        self.runner.step_started.connect(lambda s: self.stage_label.setText(s))
        self.runner.finished.connect(self._finished)
        self.timer = QtCore.QTimer(self)
        self.timer.timeout.connect(self._tick)
        self._build()
        if self.solver.examples:
            self.load_example(0)

    # ---- 화면
    def _build(self):
        lay = QtWidgets.QVBoxLayout(self)
        title = QtWidgets.QLabel(f"<span style='font-size:16pt;font-weight:600'>{self.solver.title}</span>")
        desc = QtWidgets.QLabel(self.solver.description)
        desc.setWordWrap(True)
        desc.setStyleSheet("color:#556")
        lay.addWidget(title)
        lay.addWidget(desc)

        bar = QtWidgets.QHBoxLayout()
        bar.addWidget(QtWidgets.QLabel("예제:"))
        self.example_combo = QtWidgets.QComboBox()
        for ex in self.solver.examples:
            self.example_combo.addItem(ex.label)
        bar.addWidget(self.example_combo, 1)
        b = QtWidgets.QPushButton("예제 불러오기")
        b.clicked.connect(lambda: self.load_example(self.example_combo.currentIndex()))
        bar.addWidget(b)
        bar.addSpacing(12)
        for text, fn in (("입력 열기…", self.open_input), ("입력 저장…", self.save_input)):
            b = QtWidgets.QPushButton(text)
            b.clicked.connect(fn)
            bar.addWidget(b)
        if self.key in ("aero", "structure"):
            b = QtWidgets.QPushButton("전용 GUI 열기")
            b.setToolTip("이 솔버에 원래 있던 상세 GUI (aero_gui.py / fea_gui.py) 를 따로 엽니다")
            b.clicked.connect(self.open_native_gui)
            bar.addWidget(b)
        lay.addLayout(bar)
        self.file_label = QtWidgets.QLabel()
        self.file_label.setStyleSheet("color:#778")
        lay.addWidget(self.file_label)

        split = QtWidgets.QSplitter(Qt.Horizontal)
        lay.addWidget(split, 1)

        # 왼쪽: 입력 + 실행
        left = QtWidgets.QWidget()
        lv = QtWidgets.QVBoxLayout(left)
        lv.setContentsMargins(0, 0, 0, 0)
        self.input_tabs = QtWidgets.QTabWidget()
        self.form = FormPanel(FORMS[self.key])
        self.form.edited.connect(self._form_edited)
        self.yaml_edit = QtWidgets.QPlainTextEdit()
        self.yaml_edit.setFont(QtGui.QFontDatabase.systemFont(QtGui.QFontDatabase.FixedFont))
        self.yaml_edit.setLineWrapMode(QtWidgets.QPlainTextEdit.NoWrap)
        self.yaml_edit.textChanged.connect(self._yaml_changed)
        yw = QtWidgets.QWidget()
        yl = QtWidgets.QVBoxLayout(yw)
        yl.setContentsMargins(0, 0, 0, 0)
        yl.addWidget(self.yaml_edit)
        yrow = QtWidgets.QHBoxLayout()
        self.yaml_state = QtWidgets.QLabel("")
        yrow.addWidget(self.yaml_state, 1)
        b = QtWidgets.QPushButton("적용")
        b.clicked.connect(self.apply_yaml)
        yrow.addWidget(b)
        yl.addLayout(yrow)
        self.input_tabs.addTab(self.form, "주요 입력")
        self.input_tabs.addTab(yw, "전체 입력 (YAML)")
        self.input_tabs.currentChanged.connect(self._tab_changed)
        lv.addWidget(self.input_tabs, 1)
        lv.addWidget(self._run_box())
        split.addWidget(left)

        # 오른쪽: 기록 + 결과
        self.out_tabs = QtWidgets.QTabWidget()
        self.log_view = QtWidgets.QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setFont(QtGui.QFontDatabase.systemFont(QtGui.QFontDatabase.FixedFont))
        self.log_view.setMaximumBlockCount(20000)
        res = QtWidgets.QWidget()
        rv = QtWidgets.QVBoxLayout(res)
        rv.setContentsMargins(0, 0, 0, 0)
        rrow = QtWidgets.QHBoxLayout()
        rrow.addWidget(QtWidgets.QLabel("실행 결과:"))
        self.runs_combo = QtWidgets.QComboBox()
        self.runs_combo.currentIndexChanged.connect(self._run_selected)
        rrow.addWidget(self.runs_combo, 1)
        for text, fn in (("새로고침", self.refresh_runs), ("다른 폴더…", self.open_result_dir),
                         ("폴더 열기", self.reveal_run_dir)):
            b = QtWidgets.QPushButton(text)
            b.clicked.connect(fn)
            rrow.addWidget(b)
        rv.addLayout(rrow)
        self.viewer = ResultViewer(self.key)
        rv.addWidget(self.viewer, 1)
        self.out_tabs.addTab(res, "결과")
        self.out_tabs.addTab(self.log_view, "실행 기록")
        split.addWidget(self.out_tabs)
        split.setStretchFactor(0, 4)
        split.setStretchFactor(1, 6)
        split.setSizes([520, 820])

    def _run_box(self):
        box = QtWidgets.QGroupBox("실행")
        g = QtWidgets.QGridLayout(box)
        g.addWidget(QtWidgets.QLabel("결과 위치"), 0, 0)
        self.out_edit = QtWidgets.QLineEdit(os.path.join(core.DEFAULT_RUNS_DIR, self.key))
        self.out_edit.setToolTip("실행할 때마다 이 폴더 아래에 날짜_시각 폴더를 새로 만듭니다")
        self.out_edit.editingFinished.connect(self.refresh_runs)
        g.addWidget(self.out_edit, 0, 1, 1, 3)
        b = QtWidgets.QToolButton()
        b.setText("…")
        b.clicked.connect(self._pick_out)
        g.addWidget(b, 0, 4)
        row = 1
        self.mode_buttons = {}
        if self.key == "coupled":
            g.addWidget(QtWidgets.QLabel("연동 방식"), row, 0)
            mb = QtWidgets.QHBoxLayout()
            self.mode_group = QtWidgets.QButtonGroup(self)
            for k, text, tip in (("one_way", "단방향", "공력 → 동역학 → 구조 차례로 하중 전달"),
                                 ("two_way", "양방향", "매 시간 단계 받음각·구조 변형 되먹임"),
                                 ("both", "둘 다 + 비교", "같은 입력으로 두 방식을 차례로 풀고 비교표")):
                rb = QtWidgets.QRadioButton(text)
                rb.setToolTip(tip)
                self.mode_group.addButton(rb)
                self.mode_buttons[k] = rb
                mb.addWidget(rb)
            self.mode_buttons["one_way"].setChecked(True)
            self.no_plots = QtWidgets.QCheckBox("그림 생략 (빠름)")
            mb.addStretch(1)
            mb.addWidget(self.no_plots)
            g.addLayout(mb, row, 1, 1, 4)
            row += 1
        self.run_btn = QtWidgets.QPushButton("▶  해석 실행")
        self.run_btn.setStyleSheet("QPushButton{font-weight:600;padding:6px 14px}")
        self.run_btn.clicked.connect(self.run)
        self.stop_btn = QtWidgets.QPushButton("■  중지")
        self.stop_btn.setEnabled(False)
        self.stop_btn.clicked.connect(self.runner.stop)
        self.progress = QtWidgets.QProgressBar()
        self.progress.setTextVisible(True)
        self.progress.setFormat("대기")
        self.progress.setValue(0)
        g.addWidget(self.run_btn, row, 0, 1, 2)
        g.addWidget(self.stop_btn, row, 2)
        g.addWidget(self.progress, row, 3, 1, 2)
        self.stage_label = QtWidgets.QLabel("")
        self.stage_label.setStyleSheet("color:#446")
        g.addWidget(self.stage_label, row + 1, 0, 1, 5)
        g.setColumnStretch(3, 1)
        return box

    # ---- 입력
    def set_data(self, data, path=None, note=""):
        self.data = data
        self.form.load(self.data)
        self._sync_yaml()
        self.input_path = path
        self.file_label.setText(note or (f"입력: {path}" if path else ""))
        self.refresh_runs()

    def load_example(self, i):
        if not (0 <= i < len(self.solver.examples)):
            return
        ex = self.solver.examples[i]
        try:
            data = core.load_example(self.key, ex)
        except Exception as e:                                         # noqa: BLE001
            QtWidgets.QMessageBox.warning(self, "예제", f"예제를 읽지 못했습니다:\n{e}")
            return
        self.set_data(data, None, f"예제: {ex.label}  ({ex.path})")
        self.status.emit(f"예제 불러옴: {ex.label}")

    def open_input(self):
        flt = "입력 파일 (*.yaml *.yml *.json);;모든 파일 (*)"
        p, _ = QtWidgets.QFileDialog.getOpenFileName(self, "입력 열기", os.path.dirname(self.input_path or core.REPO), flt)
        if not p:
            return
        try:
            data, base = core.load_input(p, self.key)
            data = core.absolutize_paths(data, base)
        except Exception as e:                                         # noqa: BLE001
            QtWidgets.QMessageBox.warning(self, "입력 열기", f"읽지 못했습니다:\n{e}")
            return
        self.set_data(data, p)

    def save_input(self):
        if not self.apply_yaml():
            return
        ext = "json" if self.solver.fmt == "json" else "yaml"
        start = self.input_path or os.path.join(core.REPO, f"{self.key}_input.{ext}")
        p, _ = QtWidgets.QFileDialog.getSaveFileName(self, "입력 저장", start, f"*.{ext};;*.yaml;;*.json")
        if p:
            core.save_input(self.data, p)
            self.input_path = p
            self.file_label.setText(f"입력: {p}")
            self.status.emit(f"저장: {p}")

    def open_native_gui(self):
        if self.key == "aero":
            script = os.path.join(core.REPO, "aero_analysis", "aero_gui.py")
        else:
            script = os.path.join(core.REPO, "structural_fea", "fea_gui.py")
        args = [script]
        if self.key == "aero" and self.input_path:
            args.append(self.input_path)
        if self.key == "structure" and self.data.get("step_file"):
            args.append(self.data["step_file"])
        QtCore.QProcess.startDetached(sys.executable, args, os.path.dirname(script))

    def _form_edited(self):
        self._sync_yaml()

    def _sync_yaml(self):
        self.yaml_edit.blockSignals(True)
        self.yaml_edit.setPlainText(core.dump_yaml(self.data))
        self.yaml_edit.blockSignals(False)
        self.yaml_dirty = False
        self.yaml_state.setText("")

    def _yaml_changed(self):
        self.yaml_dirty = True
        self.yaml_state.setText("고친 내용이 아직 적용되지 않았습니다 (탭을 바꾸거나 실행하면 적용)")

    def apply_yaml(self):
        """YAML 탭에서 고친 내용을 입력에 반영. 문법 오류면 False."""
        if not self.yaml_dirty:
            return True
        try:
            d = core.parse_yaml(self.yaml_edit.toPlainText())
        except Exception as e:                                         # noqa: BLE001
            QtWidgets.QMessageBox.warning(self, "YAML 오류", f"전체 입력을 읽지 못했습니다:\n{e}")
            self.input_tabs.setCurrentIndex(1)
            return False
        self.data = d
        self.form.load(self.data)
        self.yaml_dirty = False
        self.yaml_state.setText("적용됨")
        return True

    def _tab_changed(self, i):
        if i == 0:
            self.apply_yaml()

    # ---- 실행
    def _pick_out(self):
        d = QtWidgets.QFileDialog.getExistingDirectory(self, "결과 위치", self.out_edit.text())
        if d:
            self.out_edit.setText(d)
            self.refresh_runs()

    def selected_mode(self):
        for k, b in self.mode_buttons.items():
            if b.isChecked():
                return k
        return None

    def run(self):
        if self.runner.running():
            return
        if not self.apply_yaml():
            return
        stamp = _dt.datetime.now().strftime("%Y%m%d_%H%M%S")
        mode = self.selected_mode()
        name = stamp + (f"_{mode}" if mode else "")
        run_dir = os.path.join(self.out_edit.text().strip() or os.path.join(core.DEFAULT_RUNS_DIR, self.key), name)
        jobs = []
        try:
            if mode == "both":
                for m in ("one_way", "two_way"):
                    prog, args, cwd = core.prepare_run(self.key, self.data, os.path.join(run_dir, m), m,
                                                       self.no_plots.isChecked())
                    jobs.append((f"{MODE_LABEL[m]} 연동 해석", prog, args, cwd))
            else:
                prog, args, cwd = core.prepare_run(self.key, self.data, run_dir, mode,
                                                   self.no_plots.isChecked() if mode else False)
                jobs.append((self.solver.title + (f" — {MODE_LABEL[mode]}" if mode else ""), prog, args, cwd))
        except Exception as e:                                         # noqa: BLE001
            QtWidgets.QMessageBox.warning(self, "실행 준비", str(e))
            return
        self.run_dir = run_dir
        self.mode_running = mode
        self.log_view.clear()
        self.out_tabs.setCurrentWidget(self.log_view)
        self._log(f"결과 폴더: {run_dir}")
        self.run_btn.setEnabled(False)
        self.stop_btn.setEnabled(True)
        self.progress.setRange(0, 0)
        self.progress.setFormat("실행 중")
        self.t0 = time.time()
        self.timer.start(1000)
        self.status.emit(f"{self.solver.title} 실행 중…")
        self.runner.start(jobs)

    def _log(self, s):
        self.log_view.appendPlainText(s)

    def _stage(self, k, n, text):
        self.progress.setRange(0, n)
        self.progress.setValue(k - 1)
        self.progress.setFormat(f"{k}/{n} 단계")
        prefix = self.stage_label.text().split("  ·  ")[0]
        self.stage_label.setText(f"{prefix}  ·  [{k}/{n}] {text}")

    def _percent(self, v):
        self.progress.setRange(0, 100)
        self.progress.setValue(v)
        self.progress.setFormat(f"{v}%")

    def _tick(self):
        if self.t0:
            el = int(time.time() - self.t0)
            self.progress.setFormat(self.progress.format().split(" (")[0] + f" ({el // 60}:{el % 60:02d})")

    def _finished(self, ok, msg):
        self.timer.stop()
        el = time.time() - (self.t0 or time.time())
        self.run_btn.setEnabled(True)
        self.stop_btn.setEnabled(False)
        self.progress.setRange(0, 1)
        self.progress.setValue(1 if ok else 0)
        self.progress.setFormat(f"{'완료' if ok else '실패'} ({el:.0f} s)")
        if ok and self.mode_running == "both":
            self._write_comparison()
        self._log(f"\n=== {msg} ({el:.1f} s) ===")
        self.status.emit(f"{self.solver.title}: {msg}")
        self.refresh_runs(select=self.run_dir)
        if ok:
            self.out_tabs.setCurrentIndex(0)

    def _write_comparison(self):
        one, two = (core.load_coupled_summary(os.path.join(self.run_dir, m)) for m in ("one_way", "two_way"))
        if one and two:
            _, md = core.compare_coupled(one, two, self.data.get("name", ""))
            with open(os.path.join(self.run_dir, "comparison.md"), "w", encoding="utf-8") as f:
                f.write(md)
            self._log(f"비교표: {os.path.join(self.run_dir, 'comparison.md')}")

    # ---- 결과
    def refresh_runs(self, select=None):
        base = self.out_edit.text().strip()
        cur = select or self.runs_combo.currentData()
        self.runs_combo.blockSignals(True)
        self.runs_combo.clear()
        dirs = []
        if os.path.isdir(base):
            dirs = sorted((d for d in os.listdir(base) if os.path.isdir(os.path.join(base, d))), reverse=True)
        for d in dirs:
            self.runs_combo.addItem(d, os.path.join(base, d))
        if cur and self.runs_combo.findData(cur) < 0 and os.path.isdir(cur):
            self.runs_combo.insertItem(0, cur, cur)
        self.runs_combo.blockSignals(False)
        i = self.runs_combo.findData(cur) if cur else 0
        if self.runs_combo.count():
            self.runs_combo.setCurrentIndex(max(i, 0))
            self._run_selected()
        else:
            self.viewer.load_dir(None)

    def _run_selected(self, *_):
        d = self.runs_combo.currentData()
        if d:
            self.viewer.load_dir(d)

    def open_result_dir(self):
        d = QtWidgets.QFileDialog.getExistingDirectory(self, "결과 폴더", self.out_edit.text())
        if d:
            self.runs_combo.insertItem(0, d, d)
            self.runs_combo.setCurrentIndex(0)

    def reveal_run_dir(self):
        d = self.runs_combo.currentData() or self.out_edit.text()
        if d and os.path.isdir(d):
            QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(d))


# --------------------------------------------------------------------------- 시작 화면

HOME_HTML = """
<h2>구조 · 동역학 · 공력 통합 해석</h2>
<p>이 저장소의 솔버를 한 창에서 <b>단독</b>으로, 또는 <b>연동</b>해서 실행합니다.
왼쪽 목록에서 해석을 고르세요.</p>
<table cellpadding="6" style="border-collapse:collapse">
<tr><th align="left">해석</th><th align="left">솔버</th><th align="left">주요 결과</th></tr>
<tr><td>구조 해석 (정적)</td><td>structural_fea/step_fea (Tet10)</td><td>von Mises 응력, 변위, 안전율</td></tr>
<tr><td>구조 동역학 (FEM)</td><td>dynamics_fem: dynfem run</td><td>고유진동수·모드, 과도·조화 응답</td></tr>
<tr><td>다물체 동역학 (MBD)</td><td>dynamics_fem: dynfem mbd</td><td>부품 운동, 조인트 반력, 에너지</td></tr>
<tr><td>공력 해석</td><td>aero_analysis (패널법)</td><td>CL·CD·Cm, 표면 Cp, 영역별 하중</td></tr>
<tr><td><b>연동 해석</b></td><td>multiphysics: 공력 ⇄ MBD ⇄ step_fea</td>
    <td>단방향/양방향, 하중 이력, 임계 시각 응력, 두 방식 비교</td></tr>
</table>
<h3>사용 순서</h3>
<ol>
<li><b>예제 불러오기</b> 또는 <b>입력 열기</b> (각 솔버의 YAML/JSON 입력 형식 그대로)</li>
<li><b>주요 입력</b> 탭에서 값 수정 — 목록(하중·조인트 등)은 표에서, 그 밖의 모든 항목은 <b>전체 입력 (YAML)</b> 탭에서</li>
<li><b>▶ 해석 실행</b> — 실행 기록이 실시간으로 나오고, 끝나면 <b>결과</b> 탭에 핵심 값 · 그림 · report.md</li>
<li>실행마다 결과 폴더가 새로 생기므로 위쪽 '실행 결과' 목록에서 이전 결과와 바꿔 볼 수 있습니다.</li>
</ol>
<p style="color:#667">연동 해석의 '둘 다 + 비교' 는 같은 입력을 단방향·양방향으로 차례로 풀고 비교표(comparison.md)를 만듭니다.</p>
"""


class HomePage(QtWidgets.QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        lay = QtWidgets.QHBoxLayout(self)
        t = QtWidgets.QTextBrowser()
        t.setHtml(HOME_HTML)
        t.setOpenExternalLinks(True)
        lay.addWidget(t, 5)
        img = os.path.join(core.REPO, "multiphysics", "examples", "wing_pylon", "results_visual", "01_data_flow.png")
        if os.path.exists(img):
            from analysis_gui.widgets import ImageView
            iv = ImageView()
            iv.show_file(img)
            lay.addWidget(iv, 6)


# --------------------------------------------------------------------------- 주 창

class MainWindow(QtWidgets.QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("COLAB 통합 해석 — 구조 · 동역학 · 공력")
        self.resize(1500, 920)
        self.nav = QtWidgets.QListWidget()
        self.nav.setFixedWidth(230)
        self.nav.setIconSize(QtCore.QSize(18, 18))
        self.stack = QtWidgets.QStackedWidget()
        self.pages = {}

        def header(text):
            it = QtWidgets.QListWidgetItem(text)
            it.setFlags(Qt.NoItemFlags)
            f = it.font()
            f.setBold(True)
            it.setFont(f)
            it.setForeground(QtGui.QColor("#667"))
            self.nav.addItem(it)

        def add(text, w, key=None):
            it = QtWidgets.QListWidgetItem("   " + text)
            it.setData(Qt.UserRole, self.stack.count())
            self.nav.addItem(it)
            self.stack.addWidget(w)
            if key:
                self.pages[key] = w
                w.status.connect(lambda s: self.statusBar().showMessage(s, 8000))
            return it

        home = add("시작", HomePage())
        header("단독 해석")
        for k in ("structure", "fem_dynamics", "mbd", "aero"):
            add(core.SOLVERS[k].title.split(" (")[0], AnalysisPage(k), k)
        header("연동 해석")
        add("공력 ⇄ 동역학 ⇄ 구조", AnalysisPage("coupled"), "coupled")
        self.nav.currentItemChanged.connect(self._nav)
        self.nav.setCurrentItem(home)

        central = QtWidgets.QWidget()
        h = QtWidgets.QHBoxLayout(central)
        h.setContentsMargins(6, 6, 6, 6)
        h.addWidget(self.nav)
        h.addWidget(self.stack, 1)
        self.setCentralWidget(central)
        self.statusBar().showMessage(f"저장소: {core.REPO}")

        m = self.menuBar().addMenu("파일")
        m.addAction("입력 열기…", lambda: self._page_call("open_input"))
        m.addAction("입력 저장…", lambda: self._page_call("save_input"))
        m.addAction("결과 폴더 열기…", lambda: self._page_call("open_result_dir"))
        m.addSeparator()
        m.addAction("끝내기", self.close)
        hm = self.menuBar().addMenu("도움말")
        hm.addAction("정보", lambda: QtWidgets.QMessageBox.information(
            self, "정보", "COLAB 통합 해석 GUI\n\n솔버: structural_fea, dynamics_fem, aero_analysis, multiphysics\n"
                         f"Python {sys.version.split()[0]}, Qt {QtCore.qVersion()}"))

    def show_page(self, key):
        w = self.pages[key]
        for i in range(self.nav.count()):
            it = self.nav.item(i)
            if it.data(Qt.UserRole) == self.stack.indexOf(w):
                self.nav.setCurrentItem(it)

    def _nav(self, it, _prev):
        if it is not None and it.data(Qt.UserRole) is not None:
            self.stack.setCurrentIndex(it.data(Qt.UserRole))

    def _page_call(self, name):
        w = self.stack.currentWidget()
        if isinstance(w, AnalysisPage):
            getattr(w, name)()
        else:
            self.statusBar().showMessage("왼쪽에서 해석을 먼저 고르세요.", 5000)

    def closeEvent(self, e):
        busy = [p for p in self.pages.values() if p.runner.running()]
        if busy:
            r = QtWidgets.QMessageBox.question(self, "끝내기", "실행 중인 해석이 있습니다. 중지하고 끝낼까요?")
            if r != QtWidgets.QMessageBox.Yes:
                e.ignore()
                return
            for p in busy:
                p.runner.stop()
        e.accept()


def main(argv=None):
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv if argv is None else argv)
    app.setApplicationName("COLAB 통합 해석")
    app.setStyle("Fusion")
    w = MainWindow()
    w.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
