"""STEP 공력 해석 GUI (Qt: PySide6 / PyQt6).

실행:  python aero_gui.py

왼쪽 탭에서 ① 형상 ② 공력 조건 ③ 기준값 ④ 해석 설정 ⑤ 관심 영역 ⑥ 출력 을 입력하고
[메시 미리보기] 로 메시·ROI 를 확인한 뒤 [해석 실행] 을 누르면, 오른쪽에 결과 그림(확대·회전 가능)과
계수 표가 나타납니다. 입력은 YAML 로 저장/불러오기 할 수 있고 명령행(run_aero.py)과 같은 형식입니다.
"""
import copy
import json
import os
import subprocess
import sys
import traceback

import matplotlib

# pyplot 은 파일용 Agg 로 두고, 그림은 FigureCanvasQTAgg 로 직접 창에 붙입니다(떠도는 창 방지).
matplotlib.use("Agg")
import matplotlib.colors                                                                 # noqa: E402
import matplotlib.lines                                                                  # noqa: E402
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg, NavigationToolbar2QT   # noqa: E402
from matplotlib.backends.qt_compat import QtCore, QtGui, QtWidgets                      # noqa: E402
from matplotlib.figure import Figure                                                     # noqa: E402
import numpy as np                                                                       # noqa: E402

from . import plots, roi as roi_mod                                                      # noqa: E402
from .config import DEFAULTS, PRESETS, flow_state, load_config                                    # noqa: E402

Signal = getattr(QtCore, "Signal", None) or getattr(QtCore, "pyqtSignal")
Qt = QtCore.Qt
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXAMPLE = os.path.join(HERE, "examples", "wing_body.yaml")

UNITS = [("m", 1.0), ("mm", 0.001), ("cm", 0.01), ("inch", 0.0254), ("ft", 0.3048)]
AXES = [("+x", "+x"), ("-x", "−x"), ("+y", "+y"), ("-y", "−y"), ("+z", "+z"), ("-z", "−z")]
BODY_TYPES = [("auto", "자동 (형상을 보고 판단)"), ("aircraft", "항공기·날개·핀 달린 로켓"),
              ("ground_vehicle", "자동차·기차 (지면 위)"), ("ground_mounted", "건물·구조물 (땅에 붙음)"),
              ("bluff", "뭉툭한 물체 (공중: 구, 상자 …)"), ("streamlined", "유선형 물체 (비행선, 동체 …)")]
TRI = [("auto", "자동"), ("on", "켬"), ("off", "끔")]
GROUND_Z = [("auto", "자동 (형상 최저점 바로 아래)"), ("contact", "땅에 붙음 (바닥면 제거)"), ("value", "직접 입력")]
FILE_FILTER = ("형상 파일 (*.step *.stp *.iges *.igs *.brep *.stl *.STEP *.STP *.IGES *.IGS *.STL);;"
               "STEP (*.step *.stp *.STEP *.STP);;IGES (*.iges *.igs *.IGES *.IGS);;STL (*.stl *.STL);;모든 파일 (*)")


def tri_value(key):
    return {"auto": "auto", "on": True, "off": False}[key]


def tri_key(v):
    if isinstance(v, str):
        return "auto" if v.lower() == "auto" else ("on" if v.lower() in ("true", "on", "yes") else "off")
    return "on" if v else "off"
ROI_TYPES = [("box", "상자 (box)"), ("sphere", "구 (sphere)"), ("cylinder", "원기둥 (cylinder)"),
             ("faces", "STEP 면 번호 (faces)"), ("all", "전체 (all)")]
METHODS = [("auto", "자동 (마하수로 선택)"), ("panel", "패널법 (아음속)"), ("newtonian", "수정 Newton법 (초·극초음속)")]
COMPRESS = [("karman-tsien", "Karman-Tsien"), ("prandtl-glauert", "Prandtl-Glauert"), ("none", "보정 안 함")]
WAKE_DIR = [("body", "기체 x축 방향 (권장)"), ("freestream", "자유류 방향")]
JUNCTION = [("trim", "접합부 뒷전 제외 (권장)"), ("none", "처리 안 함")]
AREA_KIND = [("auto", "자동 (양력 해석이면 위, 아니면 정면)"), ("planform", "위 투영 (항공기)"),
             ("frontal", "정면 투영 (자동차·물체)")]
SHADOW = [("zero", "0 (고전 Newton)"), ("vacuum", "-1/M² (진공 근사)")]
PLOTS = [("surface", "전체 Cp"), ("roi", "ROI 확대"), ("sections", "단면 Cp"), ("loads", "영역별 하중"),
         ("distribution", "하중 분포"), ("sweep", "받음각 스윕"), ("cf", "전체 표면마찰")]
FIG_TITLES = [("01_surface_cp", "Cp 전체"), ("02_roi_", "ROI: "), ("03_sections_", "단면: "),
              ("04_loads", "영역별 하중"), ("05_distribution_", "분포: "), ("06_sweep", "α 스윕"),
              ("07_surface_cf", "Cf 전체")]


# ====================================================================== 작은 위젯 도우미
def num(value=0.0, lo=-1e9, hi=1e9, dec=4, step=None, suffix="", tip=""):
    w = QtWidgets.QDoubleSpinBox()
    w.setRange(lo, hi)
    w.setDecimals(dec)
    w.setValue(value)
    w.setSingleStep(step if step else 10 ** (-min(dec, 3) + 1) if dec > 0 else 1)
    w.setKeyboardTracking(False)
    w.setAccelerated(True)
    if suffix:
        w.setSuffix(" " + suffix)
    if tip:
        w.setToolTip(tip)
    w.setMinimumWidth(90)
    return w


def inum(value=0, lo=0, hi=10 ** 9, step=1, tip=""):
    w = QtWidgets.QSpinBox()
    w.setRange(lo, hi)
    w.setValue(value)
    w.setSingleStep(step)
    w.setKeyboardTracking(False)
    if tip:
        w.setToolTip(tip)
    return w


def combo(items, tip=""):
    w = QtWidgets.QComboBox()
    for key, label in items:
        w.addItem(label, key)
    if tip:
        w.setToolTip(tip)
    return w


def set_combo(w, key):
    i = w.findData(key)
    if i >= 0:
        w.setCurrentIndex(i)


def check(text, on=False, tip=""):
    w = QtWidgets.QCheckBox(text)
    w.setChecked(on)
    if tip:
        w.setToolTip(tip)
    return w


def hrow(*widgets, stretch=True):
    box = QtWidgets.QWidget()
    lay = QtWidgets.QHBoxLayout(box)
    lay.setContentsMargins(0, 0, 0, 0)
    for w in widgets:
        if isinstance(w, str):
            lay.addWidget(QtWidgets.QLabel(w))
        else:
            lay.addWidget(w)
    if stretch:
        lay.addStretch(1)
    return box


class Vec3(QtWidgets.QWidget):
    """x, y, z 세 칸 입력."""
    changed = Signal()

    def __init__(self, v=(0, 0, 0), dec=4, suffix="m", tip=""):
        super().__init__()
        lay = QtWidgets.QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.w = []
        for k, c in enumerate("xyz"):
            lay.addWidget(QtWidgets.QLabel(c))
            s = num(v[k], dec=dec, tip=tip)
            s.setMinimumWidth(66)
            s.valueChanged.connect(self.changed.emit)
            lay.addWidget(s)
            self.w.append(s)
        if suffix:
            lay.addWidget(QtWidgets.QLabel(suffix))

    def value(self):
        return [round(s.value(), 10) for s in self.w]

    def set(self, v):
        for s, x in zip(self.w, v):
            s.blockSignals(True)
            s.setValue(float(x))
            s.blockSignals(False)


def form_page(*groups):
    """그룹박스들을 세로로 쌓은 스크롤 페이지."""
    page = QtWidgets.QWidget()
    lay = QtWidgets.QVBoxLayout(page)
    for g in groups:
        lay.addWidget(g)
    lay.addStretch(1)
    sc = QtWidgets.QScrollArea()
    sc.setWidgetResizable(True)
    sc.setWidget(page)
    sc.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
    sc.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    return sc


def group(title, rows, note=None):
    g = QtWidgets.QGroupBox(title)
    f = QtWidgets.QFormLayout(g)
    f.setFieldGrowthPolicy(QtWidgets.QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
    if note:
        lab = QtWidgets.QLabel(note)
        lab.setWordWrap(True)
        lab.setStyleSheet("color:#666666")
        f.addRow(lab)
    for r in rows:
        if isinstance(r, tuple):
            f.addRow(r[0], r[1])
        else:
            f.addRow(r)
    return g


def _plain(o):
    """numpy 값을 YAML/JSON 으로 저장할 수 있는 기본 파이썬 형으로."""
    if isinstance(o, dict):
        return {k: _plain(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_plain(v) for v in o]
    if isinstance(o, np.generic):
        return o.item()
    return o


def parse_list(text, typ=float):
    out = []
    for tok in text.replace(";", ",").replace(" ", ",").split(","):
        tok = tok.strip()
        if tok:
            out.append(typ(tok))
    return out


# ====================================================================== 작업 스레드
class Worker(QtCore.QThread):
    log = Signal(str)
    progress = Signal(float, str)
    done = Signal(object)
    failed = Signal(str)

    def __init__(self, fn):
        super().__init__()
        self.fn = fn
        self.stop = False

    def emit_log(self, msg):
        if self.stop:
            from .solver import Cancelled
            raise Cancelled("사용자가 중지했습니다.")
        self.log.emit(str(msg))

    def run(self):
        try:
            self.done.emit(self.fn(self))
        except Exception as e:      # 결과를 GUI 로 넘김
            from .solver import Cancelled
            if isinstance(e, Cancelled):
                self.failed.emit("__cancelled__")
            else:
                self.failed.emit(f"{e}\n\n{traceback.format_exc()}")


# ====================================================================== 그림 탭
ZOOMS = [("fit", "폭에 맞춤"), (0.75, "75 %"), (1.0, "100 %"), (1.25, "125 %"), (1.5, "150 %")]


class FigureTab(QtWidgets.QWidget):
    """결과 그림 한 장: 저장된 PNG 와 같은 배치로, 폭에 맞춰 축소/확대해 보여 줍니다."""
    BASE_DPI = 100.0

    def __init__(self, fig, path=None):
        super().__init__()
        self.fig, self.path = fig, path
        self.w_in, self.h_in = fig.get_size_inches()
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(2, 2, 2, 2)
        self.canvas = FigureCanvasQTAgg(fig)
        self.scroll = QtWidgets.QScrollArea()
        self.scroll.setWidget(self.canvas)
        self.scroll.setAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
        self.scroll.setStyleSheet("QScrollArea{background:white; border:none}")
        self.zoom = combo(ZOOMS, "그림 크기")
        self.zoom.currentIndexChanged.connect(self.apply_scale)
        bar = NavigationToolbar2QT(self.canvas, self)
        bar.addSeparator()
        bar.addWidget(QtWidgets.QLabel(" 크기 "))
        bar.addWidget(self.zoom)
        if path:
            b = QtWidgets.QToolButton()
            b.setText("PNG 열기")
            b.setToolTip(path)
            b.clicked.connect(lambda: QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(path)))
            bar.addWidget(b)
        lay.addWidget(bar)
        lay.addWidget(self.scroll, 1)
        QtCore.QTimer.singleShot(0, self.apply_scale)

    def apply_scale(self):
        z = self.zoom.currentData()
        if z == "fit":
            avail = max(self.scroll.viewport().width() - 6, 300)
            dpi = avail / self.w_in
        else:
            dpi = self.BASE_DPI * float(z)
        dpi = float(np.clip(dpi, 30, 300))
        self.fig._original_dpi = dpi
        self.fig.set_dpi(dpi * self.canvas.device_pixel_ratio)
        self.canvas.setFixedSize(int(self.w_in * dpi), int(self.h_in * dpi))
        self.canvas.draw_idle()

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        if self.zoom.currentData() == "fit":
            if not hasattr(self, "_rt"):
                self._rt = QtCore.QTimer(self)
                self._rt.setSingleShot(True)
                self._rt.timeout.connect(self.apply_scale)
            self._rt.start(120)


# ====================================================================== 메인 창
class MainWindow(QtWidgets.QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("STEP 공력 해석")
        self.resize(1500, 920)
        self.cfg_path = None
        self.rois = []           # ROI dict 목록 (sections/distribution 포함)
        self.mesh = None
        self.mesh_key = None
        self.res = None
        self.worker = None
        self._loading = False

        self._build_toolbar()
        left = self._build_inputs()
        right = self._build_results()
        split = QtWidgets.QSplitter(Qt.Orientation.Horizontal)
        split.addWidget(left)
        split.addWidget(right)
        split.setStretchFactor(0, 0)
        split.setStretchFactor(1, 1)
        split.setSizes([470, 1030])
        self.setCentralWidget(split)
        self._build_log()
        self.statusBar().addPermanentWidget(self.prog, 0)
        self.statusBar().showMessage("STEP 파일을 고르고 [메시 미리보기] → [해석 실행] 순서로 진행하세요.")

        if os.path.exists(EXAMPLE):
            self.load_cfg_file(EXAMPLE, quiet=True)
        else:
            self.new_cfg()

    # ------------------------------------------------------------ 도구 모음
    def _build_toolbar(self):
        tb = self.addToolBar("main")
        tb.setMovable(False)
        tb.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        st = self.style()
        SP = QtWidgets.QStyle.StandardPixmap

        def act(text, icon, slot, tip, key=None):
            a = QtGui.QAction(st.standardIcon(icon), text, self)
            a.triggered.connect(slot)
            a.setToolTip(tip)
            if key:
                a.setShortcut(QtGui.QKeySequence(key))
            tb.addAction(a)
            return a

        act("새 설정", SP.SP_FileIcon, self.new_cfg, "입력을 기본값으로 초기화", "Ctrl+N")
        act("열기", SP.SP_DialogOpenButton, self.open_cfg, "YAML/JSON 설정 파일 열기", "Ctrl+O")
        act("저장", SP.SP_DialogSaveButton, self.save_cfg, "현재 입력을 YAML 로 저장", "Ctrl+S")
        act("예제", SP.SP_FileDialogContentsView, lambda: self.load_cfg_file(EXAMPLE),
            "날개-동체 예제 불러오기")
        tb.addSeparator()
        self.a_mesh = act("메시 미리보기", SP.SP_FileDialogDetailedView, self.preview_mesh,
                          "STEP 을 읽어 표면 메시와 ROI 를 확인 (F5)", "F5")
        self.a_run = act("해석 실행", SP.SP_MediaPlay, self.run, "공력 해석 실행 (F9)", "F9")
        self.a_stop = act("중지", SP.SP_MediaStop, self.stop, "실행 중인 작업 중지")
        self.a_stop.setEnabled(False)
        tb.addSeparator()
        act("결과 폴더 열기", SP.SP_DirOpenIcon, self.open_out_dir, "결과 PNG/CSV 가 저장된 폴더 열기")
        for a in tb.actions():
            w = tb.widgetForAction(a)
            if w is not None and a is self.a_run:
                w.setStyleSheet("QToolButton{font-weight:bold; color:#1757ac}")

    # ------------------------------------------------------------ 입력 탭
    def _build_inputs(self):
        self.tabs_in = QtWidgets.QTabWidget()
        self.tabs_in.addTab(self._tab_geometry(), "① 형상")
        self.tabs_in.addTab(self._tab_flow(), "② 공력 조건")
        self.tabs_in.addTab(self._tab_reference(), "③ 기준값")
        self.tabs_in.addTab(self._tab_analysis(), "④ 해석 설정")
        self.tabs_in.addTab(self._tab_roi(), "⑤ 관심 영역")
        self.tabs_in.addTab(self._tab_output(), "⑥ 출력")
        self.tabs_in.setMinimumWidth(440)
        return self.tabs_in

    def _tab_geometry(self):
        self.e_step = QtWidgets.QLineEdit()
        self.e_step.setPlaceholderText("형상 파일 (.step .stp .iges .igs .brep .stl)")
        b = QtWidgets.QPushButton("찾기…")
        b.clicked.connect(self.browse_step)
        self.c_unit = QtWidgets.QComboBox()
        self.c_unit.addItem("자동 (파일 단위)", "auto")
        self.c_unit.setToolTip("STEP·IGES 는 파일에 적힌 단위를 씁니다. STL 은 단위 정보가 없어 크기로 추정합니다.")
        for name, sc in UNITS:
            self.c_unit.addItem(name, sc)
        self.c_unit.addItem("사용자 지정", None)
        self.s_scale = num(1.0, 1e-9, 1e9, 6, tip="STEP 좌표 × 배율 = m")
        self.c_unit.currentIndexChanged.connect(self._unit_changed)
        self.k_fuse = check("여러 솔리드를 하나로 합치기", True, "날개·동체가 따로 된 STEP 이면 켜 두세요")
        self.c_fwd = combo(AXES, "파일 좌표에서 '앞 → 뒤'(유동이 흘러가는 쪽) 방향 축")
        self.c_up = combo(AXES, "파일 좌표에서 '위' 방향 축")
        set_combo(self.c_up, "+z")
        self.v_rot = Vec3((0, 0, 0), 2, "°", "형상 중심 기준 추가 회전 (x 롤, y 피치(+ 기수 들기), z 요)")
        self.v_trans = Vec3((0, 0, 0), 4, "m", "평행 이동")
        self.k_heal = check("형상 치유 (열린 면·틈이 있을 때)", False)
        self.k_auto_size = check("요소 크기 자동", False, "형상 크기에서 자동으로 정합니다")
        self.s_smin = num(0.003, 1e-6, 1e6, 4, suffix="m")
        self.s_smax = num(0.06, 1e-6, 1e6, 4, suffix="m")
        self.k_auto_size.toggled.connect(lambda on: (self.s_smin.setEnabled(not on), self.s_smax.setEnabled(not on)))
        self.i_curv = inum(12, 0, 200, tip="곡률이 큰 곳(앞전, 동체)에서 원 한 바퀴당 요소 수. 0 = 끔")
        self.i_maxp = inum(8000, 200, 60000, 500, tip="이 수를 넘으면 모든 크기를 같은 비율로 키워 다시 만듭니다")
        self.l_mem = QtWidgets.QLabel()
        self.l_mem.setStyleSheet("color:#666666")
        self.i_maxp.valueChanged.connect(self._mem_label)
        self._mem_label()
        self.l_mesh = QtWidgets.QLabel("메시를 아직 만들지 않았습니다.")
        self.l_mesh.setWordWrap(True)
        bm = QtWidgets.QPushButton("메시 미리보기 (F5)")
        bm.clicked.connect(self.preview_mesh)
        return form_page(
            group("형상 파일", [hrow(self.e_step, b, stretch=False),
                               ("단위", hrow(self.c_unit, "배율", self.s_scale)),
                               self.k_fuse, self.k_heal],
                  "STEP, IGES, BREP (CAD) 또는 STL (삼각형 메시). 닫힌 솔리드면 어떤 형상이든 됩니다."),
            group("형상 방향", [("앞→뒤 축", hrow(self.c_fwd, "위 축", self.c_up)), ("추가 회전", self.v_rot),
                              ("이동", self.v_trans)],
                  "해석 좌표: x = 앞→뒤(유동 방향), y = 오른쪽, z = 위. 파일이 y 가 위인 형상이면 '위 축'을 +y 로. "
                  "[메시 미리보기] 로 방향을 확인하세요."),
            group("표면 메시", [self.k_auto_size, ("최소 크기", self.s_smin), ("최대 크기", self.s_smax),
                              ("곡률 분할 수", self.i_curv), ("최대 패널 수", self.i_maxp), self.l_mem],
                  "관심 영역만 촘촘하게 하려면 ⑤ 관심 영역에서 '국부 메시 크기'를 쓰세요."),
            group("메시 정보", [self.l_mesh, bm]))

    def _mem_label(self):
        n = self.i_maxp.value()
        self.l_mem.setText(f"패널법 메모리 ≈ {16 * n * n / 2**30:.2f} GB (패널 {n}개 기준)")

    def _unit_changed(self):
        sc = self.c_unit.currentData()
        self.s_scale.setEnabled(sc is None)
        if isinstance(sc, float):
            self.s_scale.setValue(sc)

    def _tab_flow(self):
        self.r_mach = QtWidgets.QRadioButton("마하수")
        self.r_vel = QtWidgets.QRadioButton("속도")
        self._speed_grp = QtWidgets.QButtonGroup(self)       # 서로 다른 행에 있어도 하나만 선택
        self._speed_grp.addButton(self.r_mach)
        self._speed_grp.addButton(self.r_vel)
        self.r_mach.setChecked(True)
        self.s_mach = num(0.3, 0.0001, 50, 4, 0.05)
        self.s_vel = num(100.0, 0.01, 20000, 2, 5, "m/s")
        self.r_mach.toggled.connect(self._speed_mode)
        self.s_alt = num(0.0, -2000, 84000, 1, 100, "m", "ISA 표준대기 고도")
        self.k_atm = check("대기 상태 직접 지정 (ISA 대신)", False)
        self.s_T = num(288.15, 50, 3000, 2, 1, "K")
        self.s_p = num(101325, 1, 1e8, 1, 100, "Pa")
        self.k_atm.toggled.connect(lambda on: (self.s_T.setEnabled(on), self.s_p.setEnabled(on)))
        self.s_alpha = num(4.0, -90, 90, 2, 1, "°", "받음각 (상세 그림을 그릴 값)")
        self.s_beta = num(0.0, -90, 90, 2, 1, "°", "옆미끄럼각")
        self.k_sweep = check("받음각 스윕 사용", True)
        self.s_a0 = num(-2, -90, 90, 2, 1, "°")
        self.s_a1 = num(8, -90, 90, 2, 1, "°")
        self.s_da = num(2, 0.01, 90, 2, 0.5, "°")
        self.k_sweep.toggled.connect(lambda on: [w.setEnabled(on) for w in (self.s_a0, self.s_a1, self.s_da)])
        self.l_state = QtWidgets.QLabel()
        self.l_state.setTextFormat(Qt.TextFormat.RichText)
        self.l_state.setStyleSheet("background:#f4f8fd; padding:8px; border-radius:4px")
        for w in (self.s_mach, self.s_vel, self.s_alt, self.s_T, self.s_p):
            w.valueChanged.connect(self._update_state)
        self.k_atm.toggled.connect(self._update_state)
        self.r_mach.toggled.connect(self._update_state)
        return form_page(
            group("속도", [hrow(self.r_mach, self.s_mach), hrow(self.r_vel, self.s_vel)]),
            group("대기", [("고도", self.s_alt), self.k_atm, ("온도", self.s_T), ("압력", self.s_p)]),
            group("자세", [("받음각 α", self.s_alpha), ("옆미끄럼각 β", self.s_beta)]),
            group("받음각 스윕", [self.k_sweep, ("시작", self.s_a0), ("끝", self.s_a1), ("간격", self.s_da)],
                  "패널법은 행렬을 한 번만 분해하므로 스윕 점이 많아도 빠릅니다."),
            group("자유류 상태 (자동 계산)", [self.l_state]))

    def _speed_mode(self):
        m = self.r_mach.isChecked()
        self.s_mach.setEnabled(m)
        self.s_vel.setEnabled(not m)

    def _update_state(self):
        try:
            st = flow_state(self._flow_dict())
            re = st["rho"] * st["V"] / st["mu"]
            regime = ("아음속 → 패널법" if st["M"] < 0.85 else "천음속 (정확도 낮음)" if st["M"] < 1.2
                      else "초음속 → 수정 Newton법" if st["M"] < 3 else "극초음속 → 수정 Newton법")
            self.l_state.setText(
                f"<b>M</b> = {st['M']:.3f} &nbsp; <b>V</b> = {st['V']:.2f} m/s &nbsp; "
                f"<b>a</b> = {st['a']:.1f} m/s<br><b>T</b> = {st['T']:.2f} K &nbsp; "
                f"<b>p</b> = {st['p']:.0f} Pa &nbsp; <b>ρ</b> = {st['rho']:.4f} kg/m³<br>"
                f"<b>q</b> = {st['q']:.1f} Pa &nbsp; <b>Re/m</b> = {re:.3e}<br>"
                f"<span style='color:#1757ac'>{regime}</span>")
        except Exception as e:
            self.l_state.setText(f"<span style='color:#dc3c3d'>{e}</span>")

    def _tab_reference(self):
        self.k_ref = {}
        self.s_area = num(0.486, 1e-9, 1e9, 5, suffix="m²")
        self.s_chord = num(0.28, 1e-9, 1e9, 5, suffix="m")
        self.s_span = num(1.8, 1e-9, 1e9, 5, suffix="m")
        self.v_mc = Vec3((0.777, 0, -0.02))
        self.c_area = combo(AREA_KIND, "자동일 때 기준 면적: 위에서 본 투영(날개) 또는 정면 투영(자동차 CD)")
        rows = []
        for key, w, lab in (("area", self.s_area, "기준 면적 S"), ("chord", self.s_chord, "기준 시위 c (Cm)"),
                            ("span", self.s_span, "기준 스팬 b (Cl, Cn)"), ("moment_center", self.v_mc, "모멘트 기준점")):
            k = check("자동", False, "메시에서 추정 (S: 투영 면적, c: x 길이, b: y 폭, 기준점: 형상 중심)")
            k.toggled.connect(lambda on, w=w: w.setEnabled(not on))
            self.k_ref[key] = k
            if key == "area":
                k.toggled.connect(self.c_area.setEnabled)
                self.c_area.setEnabled(False)
                k.setChecked(True)
                rows.append((lab, hrow(w, k, self.c_area)))
            elif key == "moment_center":
                rows += [(lab, w), ("", k)]
            else:
                rows.append((lab, hrow(w, k)))
        b = QtWidgets.QPushButton("메시에서 추정값 채우기")
        b.clicked.connect(self.fill_reference)
        return form_page(group("기준값", rows + [b],
                               "계수 = 힘 / (q·S), 모멘트 / (q·S·c 또는 b). 모멘트 부호: 롤 오른쪽 날개 내림 +, "
                               "피치 기수 들림 +, 요 기수 오른쪽 +."))

    def _tab_analysis(self):
        self.c_body = combo(BODY_TYPES, "고르면 아래 설정(양력, 지면, 후면 압력, 기준 면적 등)을 그 형상에 맞게 바꿉니다")
        self.c_body.currentIndexChanged.connect(lambda: self.apply_body_type(self.c_body.currentData()))
        self.c_method = combo(METHODS)
        self.c_lift = combo(TRI, "자동: 하류를 향한 날카로운 뒷전(날개, 핀)이 있으면 Kutta 조건 + 후류로 양력 계산")
        self.s_te = num(60, 1, 179, 1, 5, "°", "두 면 사이 각이 이보다 작은 하류 모서리를 뒷전으로 판정")
        self.s_wake = num(30, 1, 1000, 1, 5, "× 형상 크기")
        self.c_wake = combo(WAKE_DIR)
        self.c_junc = combo(JUNCTION, "날개 뿌리 후류가 동체 표면을 따라 흐르며 생기는 가짜 흡입을 막습니다")
        self.c_comp = combo(COMPRESS)
        self.k_visc = check("표면마찰 계산 (평판 상관식)", True)
        self.s_tr = num(5e5, 0, 1e9, 0, 1e5, tip="천이 Re_x")
        self.k_turb = check("완전 난류", False)
        self.k_turb.toggled.connect(lambda on: self.s_tr.setEnabled(not on))
        self.c_shadow = combo(SHADOW)
        self.k_ground = check("지면 효과 (움직이는 지면, 영상법)", False,
                              "지면 아래에 거울상 물체를 두어 지면을 표현합니다. 받음각 0° 에서만 가능합니다.")
        self.c_gz = combo(GROUND_Z, "자동: 바퀴 아래 등 형상 최저점 바로 아래. 땅에 붙음: 건물처럼 바닥면이 지면인 물체")
        self.s_gz = num(0.0, -1e6, 1e6, 4, 0.01, "m", "지면 높이 z (형상은 이보다 위에 있어야 함)")
        self.k_ground.toggled.connect(self._ground_widgets)
        self.c_gz.currentIndexChanged.connect(self._ground_widgets)
        self.c_base = combo(TRI, "퍼텐셜 유동은 박리를 계산하지 못하므로, 뒤를 향한 면에 박리 후류 압력을 직접 줍니다. "
                                 "자동: 뒤를 향한 뭉툭한 면이 정면 면적의 5 % 이상이면 켬")
        self.s_bcp = num(-0.2, -2.0, 1.0, 3, 0.05, tip="후면 Cp (자동차 -0.1 ~ -0.3, 건물·모서리 날카로운 물체 -0.3 ~ -0.5)")
        self.s_bang = num(30, 0, 89, 1, 5, "°", "법선이 자유류 방향과 이 각도 안에 있는 패널을 후면으로 봄")
        self.c_base.currentIndexChanged.connect(
            lambda: [w.setEnabled(self.c_base.currentData() != "off") for w in (self.s_bcp, self.s_bang)])
        self._ground_widgets()
        return form_page(
            group("형상 종류", [("형상 종류", self.c_body)],
                  "고르면 아래 설정이 그 형상에 맞게 바뀝니다. '자동'은 형상(날카로운 뒷전, 뭉툭한 뒷면)을 보고 "
                  "양력 해석·후면 압력·기준 면적을 정합니다. 지면 위 물체(자동차, 건물)는 직접 골라 주세요."),
            group("방법", [("해석 방법", self.c_method)],
                  "자동: M < 0.85 패널법, M ≥ 1.2 수정 Newton법. 천음속은 두 방법 모두 정확하지 않습니다."),
            group("패널법", [("양력 계산 (Kutta + 후류)", self.c_lift), ("뒷전 판정 각", self.s_te), ("후류 길이", self.s_wake),
                           ("후류 방향", self.c_wake), ("날개-동체 접합부", self.c_junc), ("압축성 보정", self.c_comp)]),
            group("점성", [self.k_visc, ("천이 Re_x", self.s_tr), self.k_turb]),
            group("지면·박리", [self.k_ground, ("지면 높이", hrow(self.c_gz, self.s_gz)),
                              ("후면(박리) 압력", self.c_base), ("후면 Cp", self.s_bcp), ("후면 판정 각", self.s_bang)],
                  "퍼텐셜 유동은 박리를 예측하지 못하므로 뭉툭한 뒷면의 압력항력은 '후면 압력' 모델(경험값)에 "
                  "따라 달라집니다."),
            group("수정 Newton법", [("그늘면 Cp", self.c_shadow)]))

    # ------------------------------------------------------------ ROI 탭
    def _tab_roi(self):
        self.l_roi = QtWidgets.QListWidget()
        self.l_roi.setMaximumHeight(130)
        self.l_roi.currentRowChanged.connect(self._roi_selected)
        badd, bdup, bdel = (QtWidgets.QPushButton(t) for t in ("추가", "복제", "삭제"))
        badd.clicked.connect(self.roi_add)
        bdup.clicked.connect(self.roi_dup)
        bdel.clicked.connect(self.roi_del)
        bshow = QtWidgets.QPushButton("메시에서 보기")
        bshow.clicked.connect(lambda: self.draw_preview(focus_roi=True))

        self.e_rname = QtWidgets.QLineEdit()
        self.c_rtype = combo(ROI_TYPES)
        self.v_min, self.v_max = Vec3(), Vec3()
        self.v_c = Vec3()
        self.s_r = num(0.1, 0, 1e6, 4, suffix="m")
        self.v_p0, self.v_p1 = Vec3(), Vec3()
        self.s_cr = num(0.1, 0, 1e6, 4, suffix="m")
        self.e_faces = QtWidgets.QLineEdit()
        self.e_faces.setPlaceholderText("예: 2, 3   (메시 미리보기 → '면 번호' 보기로 확인)")
        bfill = QtWidgets.QPushButton("형상 전체 범위로")
        bfill.clicked.connect(self.roi_fill_bbox)
        self.st_type = QtWidgets.QStackedWidget()
        for rows in ([("최소 (min)", self.v_min), ("최대 (max)", self.v_max), bfill],
                     [("중심", self.v_c), ("반지름", self.s_r)],
                     [("축 시작 p0", self.v_p0), ("축 끝 p1", self.v_p1), ("반지름", self.s_cr)],
                     [("면 번호", self.e_faces)],
                     [QtWidgets.QLabel("모든 패널")]):
            w = QtWidgets.QWidget()
            f = QtWidgets.QFormLayout(w)
            f.setContentsMargins(0, 0, 0, 0)
            for r in rows:
                f.addRow(*r) if isinstance(r, tuple) else f.addRow(r)
            self.st_type.addWidget(w)
        self.k_msize = check("국부 메시 크기", False, "이 영역의 패널 크기를 따로 지정 (촘촘하게)")
        self.s_msize = num(0.02, 1e-6, 1e6, 4, suffix="m")
        self.k_norm = check("법선 방향 필터 (예: 윗면만)", False)
        self.v_norm = Vec3((0, 0, 1), 2, "")
        self.s_ndot = num(0.0, -1, 1, 2, 0.1, tip="법선·방향 ≥ 이 값인 패널만")
        self.k_sec = check("단면 Cp 그림", False)
        self.c_secax = combo([("y", "y = 일정 (날개 시위 방향)"), ("x", "x = 일정 (동체 둘레)"), ("z", "z = 일정 (수직꼬리)")])
        self.e_secpos = QtWidgets.QLineEdit()
        self.e_secpos.setPlaceholderText("위치 [m], 예: 0.2, 0.45, 0.7")
        self.k_dist = check("축 방향 하중 분포 그림", False)
        self.c_distax = combo([("y", "y (스팬 방향)"), ("x", "x (길이 방향)"), ("z", "z")])
        self.i_bins = inum(25, 2, 500)

        for w in (self.v_min, self.v_max, self.v_c, self.v_p0, self.v_p1, self.v_norm):
            w.changed.connect(self._roi_edited)
        for w in (self.s_r, self.s_cr, self.s_msize, self.s_ndot):
            w.valueChanged.connect(self._roi_edited)
        for w in (self.e_rname, self.e_faces, self.e_secpos):
            w.editingFinished.connect(self._roi_edited)
        for w in (self.k_msize, self.k_norm, self.k_sec, self.k_dist):
            w.toggled.connect(self._roi_edited)
        for w in (self.c_rtype, self.c_secax, self.c_distax):
            w.currentIndexChanged.connect(self._roi_edited)
        self.i_bins.valueChanged.connect(self._roi_edited)
        self.c_rtype.currentIndexChanged.connect(self.st_type.setCurrentIndex)

        self.g_edit = group("선택한 영역", [
            ("이름", self.e_rname), ("형식", self.c_rtype), self.st_type,
            hrow(self.k_msize, self.s_msize), self.k_norm, ("방향", self.v_norm), ("최소 내적", self.s_ndot)],
            "좌표는 m 단위(단위 변환 후)입니다. 패널 중심이 영역 안이면 포함됩니다.")
        self.g_out = group("이 영역의 추가 그림", [self.k_sec, ("단면 축", self.c_secax), ("단면 위치", self.e_secpos),
                                            self.k_dist, ("분포 축", self.c_distax), ("구간 수", self.i_bins)])
        return form_page(group("관심 영역 목록", [self.l_roi, hrow(badd, bdup, bdel, bshow)]),
                         self.g_edit, self.g_out)

    def _tab_output(self):
        self.e_out = QtWidgets.QLineEdit()
        b = QtWidgets.QPushButton("찾기…")
        b.clicked.connect(self.browse_out)
        self.i_dpi = inum(150, 50, 600, 25)
        self.k_plots = {k: check(lab, True) for k, lab in PLOTS}
        self.k_csv = check("패널별 결과 CSV 저장 (panels.csv)", True)
        self.k_png = check("그림을 PNG 로 저장", True)
        return form_page(group("저장", [("결과 폴더", hrow(self.e_out, b, stretch=False)), ("PNG 해상도", self.i_dpi),
                                      self.k_png, self.k_csv]),
                         group("그릴 그림", list(self.k_plots.values())))

    # ------------------------------------------------------------ 결과 영역
    def _build_results(self):
        self.tabs_out = QtWidgets.QTabWidget()
        self.tabs_out.setDocumentMode(True)
        # 미리보기
        pv = QtWidgets.QWidget()
        lay = QtWidgets.QVBoxLayout(pv)
        lay.setContentsMargins(2, 2, 2, 2)
        self.c_view = combo([("roi", "ROI 표시"), ("faces", "STEP 면 번호"), ("mesh", "메시만")])
        self.c_view.currentIndexChanged.connect(lambda: self.draw_preview())
        self.fig_pv = Figure(figsize=(9, 7), dpi=100)
        self.cv_pv = FigureCanvasQTAgg(self.fig_pv)
        top = hrow("보기:", self.c_view)
        lay.addWidget(top)
        lay.addWidget(NavigationToolbar2QT(self.cv_pv, pv))
        lay.addWidget(self.cv_pv, 1)
        self.tabs_out.addTab(pv, "메시 / ROI 미리보기")
        # 계수 표
        tbw = QtWidgets.QWidget()
        tl = QtWidgets.QVBoxLayout(tbw)
        self.c_case = QtWidgets.QComboBox()
        self.c_case.currentIndexChanged.connect(self._fill_table)
        self.b_refig = QtWidgets.QPushButton("이 받음각으로 그림 다시 그리기")
        self.b_refig.clicked.connect(self.replot_case)
        self.b_copy = QtWidgets.QPushButton("표 복사")
        self.b_copy.clicked.connect(self.copy_table)
        tl.addWidget(hrow("받음각:", self.c_case, self.b_refig, self.b_copy))
        self.tbl = QtWidgets.QTableWidget()
        self.tbl.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.tbl.setAlternatingRowColors(True)
        tl.addWidget(self.tbl, 1)
        self.l_sum = QtWidgets.QLabel()
        self.l_sum.setWordWrap(True)
        self.l_sum.setTextFormat(Qt.TextFormat.RichText)
        tl.addWidget(self.l_sum)
        self.tabs_out.addTab(tbw, "계수 표")
        self.n_fixed_tabs = self.tabs_out.count()
        self._draw_placeholder()
        return self.tabs_out

    def _build_log(self):
        self.log_box = QtWidgets.QPlainTextEdit()
        self.log_box.setReadOnly(True)
        self.log_box.setMaximumBlockCount(5000)
        f = QtGui.QFontDatabase.systemFont(QtGui.QFontDatabase.SystemFont.FixedFont)
        self.log_box.setFont(f)
        dock = QtWidgets.QDockWidget("실행 기록", self)
        dock.setWidget(self.log_box)
        dock.setFeatures(QtWidgets.QDockWidget.DockWidgetFeature.DockWidgetMovable |
                         QtWidgets.QDockWidget.DockWidgetFeature.DockWidgetFloatable)
        self.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, dock)
        self.resizeDocks([dock], [130], Qt.Orientation.Vertical)
        self.prog = QtWidgets.QProgressBar()
        self.prog.setMaximumWidth(260)
        self.prog.setRange(0, 100)
        self.prog.setValue(0)

    def log(self, msg):
        self.log_box.appendPlainText(msg)

    # ====================================================================== 설정 ↔ 위젯
    def _flow_dict(self):
        f = copy.deepcopy(DEFAULTS["flow"])
        if self.r_mach.isChecked():
            f["mach"] = self.s_mach.value()
        else:
            f["velocity"] = self.s_vel.value()
        f["altitude"] = self.s_alt.value()
        if self.k_atm.isChecked():
            f["temperature"], f["pressure"] = self.s_T.value(), self.s_p.value()
        f["alpha"], f["beta"] = self.s_alpha.value(), self.s_beta.value()
        if self.k_sweep.isChecked():
            a0, a1, da = self.s_a0.value(), self.s_a1.value(), self.s_da.value()
            f["alpha_sweep"] = [round(float(x), 6) for x in np.arange(a0, a1 + 1e-9, da)] if a1 >= a0 else None
        return f

    def raw_cfg(self):
        """위젯 → 설정 dict (YAML 저장 형식)."""
        auto = self.k_auto_size.isChecked()
        rois, secs, dists = [], [], []
        for r in self.rois:
            r = copy.deepcopy(r)
            sec, dist = r.pop("_section", None), r.pop("_dist", None)
            if sec:
                secs.append({"roi": r["name"], **sec})
            if dist:
                dists.append({"roi": r["name"], **dist})
            rois.append(r)
        ref = {k: (None if self.k_ref[k].isChecked() else v) for k, v in
               (("area", self.s_area.value()), ("chord", self.s_chord.value()), ("span", self.s_span.value()),
                ("moment_center", self.v_mc.value()))}
        if ref["area"] is None and self.c_area.currentData() != "auto":
            ref["area"] = self.c_area.currentData()
        return {
            "geometry": {"step_file": self.e_step.text().strip() or None,
                         "unit_scale": "auto" if self.c_unit.currentData() == "auto" else self.s_scale.value(),
                         "orientation": {"forward": self.c_fwd.currentData(), "up": self.c_up.currentData(),
                                         "rotate_deg": self.v_rot.value(), "translate": self.v_trans.value()},
                         "fuse": self.k_fuse.isChecked(), "heal": self.k_heal.isChecked(),
                         "mesh": {"size_min": None if auto else self.s_smin.value(),
                                  "size_max": None if auto else self.s_smax.value(),
                                  "curvature_points": self.i_curv.value(), "max_panels": self.i_maxp.value(),
                                  "refine": self._refine}},
            "flow": {k: v for k, v in self._flow_dict().items()},
            "reference": ref,
            "analysis": {"body_type": self.c_body.currentData(), "method": self.c_method.currentData(),
                         "lifting": tri_value(self.c_lift.currentData()),
                         "te_max_wedge_deg": self.s_te.value(), "wake_length": self.s_wake.value(),
                         "wake_direction": self.c_wake.currentData(), "junction": self.c_junc.currentData(),
                         "compressibility": self.c_comp.currentData(), "viscous": self.k_visc.isChecked(),
                         "transition_re": 0.0 if self.k_turb.isChecked() else self.s_tr.value(),
                         "newtonian_shadow": self.c_shadow.currentData(),
                         "ground": {"enabled": self.k_ground.isChecked(),
                                    "z": self.s_gz.value() if self.c_gz.currentData() == "value"
                                    else self.c_gz.currentData()},
                         "base_pressure": {"enabled": tri_value(self.c_base.currentData()), "cp": self.s_bcp.value(),
                                           "max_angle_deg": self.s_bang.value()},
                         "te_region": self._te_region},
            "roi": rois,
            "output": {"dir": self.e_out.text().strip() or "results", "dpi": self.i_dpi.value(), "show": False,
                       "plots": [k for k, w in self.k_plots.items() if w.isChecked()],
                       "sections": secs, "distribution": dists,
                       "save_panels_csv": self.k_csv.isChecked(), "save_figures": self.k_png.isChecked()},
        }

    def full_cfg(self):
        raw = self.raw_cfg()
        if not raw["geometry"]["step_file"]:
            raise ValueError("① 형상 탭에서 STEP 파일을 지정하세요.")
        if not os.path.exists(raw["geometry"]["step_file"]):
            raise ValueError(f"STEP 파일이 없습니다:\n{raw['geometry']['step_file']}")
        base = os.path.dirname(self.cfg_path) if self.cfg_path else os.getcwd()
        if not os.path.isabs(raw["output"]["dir"]):
            raw["output"]["dir"] = os.path.join(base, raw["output"]["dir"])
        return load_config(raw)

    def apply_cfg(self, cfg):
        """설정 dict → 위젯."""
        self._loading = True
        g, m, f, r, a, o = (cfg["geometry"], cfg["geometry"]["mesh"], cfg["flow"], cfg["reference"],
                            cfg["analysis"], cfg["output"])
        self.e_step.setText(g["step_file"] or "")
        if str(g["unit_scale"]).lower() == "auto":
            self.c_unit.setCurrentIndex(0)
            self.s_scale.setEnabled(False)
        else:
            sc = float(g["unit_scale"])
            idx = next((i for i, (_, s) in enumerate(UNITS) if abs(s - sc) < 1e-12), len(UNITS)) + 1
            self.c_unit.setCurrentIndex(idx)
            self.s_scale.setValue(sc)
            self.s_scale.setEnabled(idx == len(UNITS) + 1)
        ori = g.get("orientation") or {}
        set_combo(self.c_fwd, str(ori.get("forward", "+x")).lower())
        set_combo(self.c_up, str(ori.get("up", "+z")).lower())
        self.v_rot.set(ori.get("rotate_deg") or (0, 0, 0))
        self.v_trans.set(ori.get("translate") or (0, 0, 0))
        self.k_fuse.setChecked(bool(g["fuse"]))
        self.k_heal.setChecked(bool(g["heal"]))
        self.k_auto_size.setChecked(m["size_min"] is None and m["size_max"] is None)
        if m["size_min"] is not None:
            self.s_smin.setValue(m["size_min"])
        if m["size_max"] is not None:
            self.s_smax.setValue(m["size_max"])
        self.i_curv.setValue(int(m["curvature_points"] or 0))
        self.i_maxp.setValue(int(m["max_panels"]))
        self._refine = copy.deepcopy(m.get("refine") or [])
        self._te_region = copy.deepcopy(a.get("te_region"))

        if f["mach"] is not None:
            self.r_mach.setChecked(True)
            self.s_mach.setValue(float(f["mach"]))
        else:
            self.r_vel.setChecked(True)
            self.s_vel.setValue(float(f["velocity"]))
        self._speed_mode()
        self.s_alt.setValue(float(f["altitude"]))
        self.k_atm.setChecked(f["temperature"] is not None or f["pressure"] is not None)
        if f["temperature"] is not None:
            self.s_T.setValue(float(f["temperature"]))
        if f["pressure"] is not None:
            self.s_p.setValue(float(f["pressure"]))
        self.s_T.setEnabled(self.k_atm.isChecked())
        self.s_p.setEnabled(self.k_atm.isChecked())
        self.s_alpha.setValue(float(f["alpha"]))
        self.s_beta.setValue(float(f["beta"]))
        sw = f["alpha_sweep"]
        self.k_sweep.setChecked(bool(sw))
        if sw:
            sw = sorted(float(x) for x in sw)
            self.s_a0.setValue(sw[0])
            self.s_a1.setValue(sw[-1])
            self.s_da.setValue(np.diff(sw).min() if len(sw) > 1 else 1.0)

        area = r["area"]
        set_combo(self.c_area, area if area in ("planform", "frontal") else "auto")
        for key, w in (("area", self.s_area), ("chord", self.s_chord), ("span", self.s_span)):
            auto = r[key] is None or isinstance(r[key], str)
            self.k_ref[key].setChecked(auto)
            if not auto:
                w.setValue(float(r[key]))
        self.k_ref["moment_center"].setChecked(r["moment_center"] is None)
        if r["moment_center"] is not None:
            self.v_mc.set(r["moment_center"])

        self.c_body.blockSignals(True)
        set_combo(self.c_body, a.get("body_type") or "auto")
        self.c_body.blockSignals(False)
        set_combo(self.c_method, a["method"])
        set_combo(self.c_lift, tri_key(a["lifting"]))
        self.s_te.setValue(float(a["te_max_wedge_deg"]))
        self.s_wake.setValue(float(a["wake_length"]))
        set_combo(self.c_wake, a.get("wake_direction", "body"))
        set_combo(self.c_junc, a.get("junction", "trim"))
        set_combo(self.c_comp, a["compressibility"])
        self.k_visc.setChecked(bool(a["viscous"]))
        self.k_turb.setChecked(float(a["transition_re"]) <= 0)
        if float(a["transition_re"]) > 0:
            self.s_tr.setValue(float(a["transition_re"]))
        set_combo(self.c_shadow, a["newtonian_shadow"])
        gr, bp = a.get("ground") or {}, a.get("base_pressure") or {}
        self.k_ground.setChecked(bool(gr.get("enabled")))
        z = gr.get("z", "auto")
        set_combo(self.c_gz, z if isinstance(z, str) else "value")
        if not isinstance(z, str):
            self.s_gz.setValue(float(z))
        self._ground_widgets()
        set_combo(self.c_base, tri_key(bp.get("enabled", "auto")))
        self.s_bcp.setValue(float(bp.get("cp", -0.2)))
        self.s_bang.setValue(float(bp.get("max_angle_deg", 30.0)))

        self.rois = []
        for roi in cfg["roi"]:
            rr = copy.deepcopy(roi)
            sec = next((s for s in o["sections"] if s["roi"] == roi["name"]), None)
            dist = next((s for s in o["distribution"] if s["roi"] == roi["name"]), None)
            if sec:
                rr["_section"] = {"axis": sec.get("axis", "y"), "positions": list(sec["positions"])}
            if dist:
                rr["_dist"] = {"axis": dist.get("axis", "y"), "bins": int(dist.get("bins", 30))}
            self.rois.append(rr)
        self._refresh_roi_list(0)

        self.e_out.setText(o["dir"])
        self.i_dpi.setValue(int(o["dpi"]))
        for k, w in self.k_plots.items():
            w.setChecked(k in o["plots"])
        self.k_csv.setChecked(bool(o["save_panels_csv"]))
        self.k_png.setChecked(bool(o.get("save_figures", True)))
        self._loading = False
        self._update_state()

    # ------------------------------------------------------------ 파일
    def new_cfg(self):
        cfg = copy.deepcopy(DEFAULTS)
        cfg["flow"]["mach"] = 0.3
        cfg["geometry"]["step_file"] = ""
        cfg["geometry"]["mesh"]["size_min"] = None
        cfg["geometry"]["mesh"]["size_max"] = None
        cfg["output"]["dir"] = os.path.join(os.getcwd(), "results")
        self.cfg_path = None
        self.apply_cfg(cfg)
        self.mesh = None
        self._draw_placeholder()
        self.setWindowTitle("STEP 공력 해석 — 새 설정")

    def open_cfg(self):
        p, _ = QtWidgets.QFileDialog.getOpenFileName(self, "설정 파일 열기", os.path.dirname(EXAMPLE),
                                                     "설정 (*.yaml *.yml *.json)")
        if p:
            self.load_cfg_file(p)

    def load_cfg_file(self, path, quiet=False):
        try:
            cfg = load_config(path)
        except Exception as e:
            QtWidgets.QMessageBox.critical(self, "설정 파일 오류", str(e))
            return
        self.cfg_path = path
        self.apply_cfg(cfg)
        self.mesh = None
        self._draw_placeholder()
        self.setWindowTitle(f"STEP 공력 해석 — {os.path.basename(path)}")
        if not quiet:
            self.log(f"설정 불러옴: {path}")

    def save_cfg(self):
        start = self.cfg_path or os.path.join(os.getcwd(), "aero_config.yaml")
        p, _ = QtWidgets.QFileDialog.getSaveFileName(self, "설정 저장", start, "YAML (*.yaml);;JSON (*.json)")
        if not p:
            return
        raw = _plain(self.raw_cfg())
        base = os.path.dirname(os.path.abspath(p))
        for sect, key in (("geometry", "step_file"), ("output", "dir")):
            v = raw[sect][key]
            if v and os.path.isabs(v):
                try:
                    rel = os.path.relpath(v, base)
                    if not rel.startswith(".."):      # 설정 파일 폴더 아래일 때만 상대 경로로
                        raw[sect][key] = rel
                except ValueError:       # 다른 드라이브 (Windows)
                    pass
        with open(p, "w", encoding="utf-8") as fh:
            if p.lower().endswith(".json"):
                json.dump(raw, fh, ensure_ascii=False, indent=2)
            else:
                import yaml
                yaml.safe_dump(raw, fh, allow_unicode=True, sort_keys=False, default_flow_style=None)
        self.cfg_path = p
        self.setWindowTitle(f"STEP 공력 해석 — {os.path.basename(p)}")
        self.log(f"설정 저장: {p}")

    def browse_step(self):
        start = os.path.dirname(self.e_step.text()) if self.e_step.text() else HERE
        p, _ = QtWidgets.QFileDialog.getOpenFileName(self, "형상 파일 선택", start, FILE_FILTER)
        if p:
            self.e_step.setText(p)
            self.mesh = None

    def browse_out(self):
        p = QtWidgets.QFileDialog.getExistingDirectory(self, "결과 폴더", self.e_out.text() or os.getcwd())
        if p:
            self.e_out.setText(p)

    def open_out_dir(self):
        try:
            d = self.full_cfg()["output"]["dir"]
        except Exception:
            d = self.e_out.text()
        os.makedirs(d, exist_ok=True)
        if sys.platform.startswith("win"):
            os.startfile(d)                                      # noqa: S606
        elif sys.platform == "darwin":
            subprocess.Popen(["open", d])
        else:
            subprocess.Popen(["xdg-open", d])

    # ------------------------------------------------------------ ROI 편집
    def _refresh_roi_list(self, select=None):
        self.l_roi.blockSignals(True)
        self.l_roi.clear()
        for i, r in enumerate(self.rois):
            it = QtWidgets.QListWidgetItem(f"{r['name']}   [{r.get('type', 'box')}]")
            pm = QtGui.QPixmap(12, 12)
            pm.fill(QtGui.QColor(plots.SERIES[i % len(plots.SERIES)]))
            it.setIcon(QtGui.QIcon(pm))
            self.l_roi.addItem(it)
        self.l_roi.blockSignals(False)
        if self.rois:
            self.l_roi.setCurrentRow(min(select or 0, len(self.rois) - 1))
            self._roi_selected(self.l_roi.currentRow())
        self.g_edit.setEnabled(bool(self.rois))
        self.g_out.setEnabled(bool(self.rois))

    def _roi_selected(self, i):
        if i < 0 or i >= len(self.rois):
            return
        r = self.rois[i]
        self._loading = True
        self.e_rname.setText(r["name"])
        set_combo(self.c_rtype, r.get("type", "box"))
        self.st_type.setCurrentIndex(self.c_rtype.currentIndex())
        self.v_min.set(r.get("min", [0, 0, 0]))
        self.v_max.set(r.get("max", [0, 0, 0]))
        self.v_c.set(r.get("center", [0, 0, 0]))
        self.s_r.setValue(float(r.get("radius", 0.1)))
        self.v_p0.set(r.get("p0", [0, 0, 0]))
        self.v_p1.set(r.get("p1", [1, 0, 0]))
        self.s_cr.setValue(float(r.get("radius", 0.1)))
        self.e_faces.setText(", ".join(str(x) for x in r.get("faces", [])))
        self.k_msize.setChecked(bool(r.get("mesh_size")))
        self.s_msize.setValue(float(r.get("mesh_size") or 0.02))
        self.k_norm.setChecked(r.get("normal") is not None)
        self.v_norm.set(r.get("normal") or [0, 0, 1])
        self.s_ndot.setValue(float(r.get("normal_min_dot", 0.0)))
        sec, dist = r.get("_section"), r.get("_dist")
        self.k_sec.setChecked(bool(sec))
        set_combo(self.c_secax, (sec or {}).get("axis", "y"))
        self.e_secpos.setText(", ".join(f"{x:g}" for x in (sec or {}).get("positions", [])))
        self.k_dist.setChecked(bool(dist))
        set_combo(self.c_distax, (dist or {}).get("axis", "y"))
        self.i_bins.setValue(int((dist or {}).get("bins", 25)))
        self._loading = False

    def _roi_edited(self, *_):
        if self._loading:
            return
        i = self.l_roi.currentRow()
        if i < 0 or i >= len(self.rois):
            return
        t = self.c_rtype.currentData()
        name = self.e_rname.text().strip() or f"roi{i + 1}"
        if any(k != i and r["name"] == name for k, r in enumerate(self.rois)):
            name += "_2"
            self.e_rname.setText(name)
        r = {"name": name, "type": t}
        if t == "box":
            r.update(min=self.v_min.value(), max=self.v_max.value())
        elif t == "sphere":
            r.update(center=self.v_c.value(), radius=self.s_r.value())
        elif t == "cylinder":
            r.update(p0=self.v_p0.value(), p1=self.v_p1.value(), radius=self.s_cr.value())
        elif t == "faces":
            try:
                r["faces"] = parse_list(self.e_faces.text(), int)
            except ValueError:
                self.statusBar().showMessage("면 번호는 정수를 쉼표로 구분해 입력하세요.", 5000)
                r["faces"] = []
        if self.k_msize.isChecked():
            r["mesh_size"] = self.s_msize.value()
        if self.k_norm.isChecked():
            r["normal"] = self.v_norm.value()
            r["normal_min_dot"] = self.s_ndot.value()
        if self.k_sec.isChecked():
            try:
                pos = parse_list(self.e_secpos.text())
            except ValueError:
                pos = []
            r["_section"] = {"axis": self.c_secax.currentData(), "positions": pos}
        if self.k_dist.isChecked():
            r["_dist"] = {"axis": self.c_distax.currentData(), "bins": self.i_bins.value()}
        self.rois[i] = r
        it = self.l_roi.item(i)
        it.setText(f"{name}   [{t}]")
        if self.mesh is not None and self.c_view.currentData() == "roi":
            self._preview_timer()

    def _preview_timer(self):
        if not hasattr(self, "_tmr"):
            self._tmr = QtCore.QTimer(self)
            self._tmr.setSingleShot(True)
            self._tmr.timeout.connect(lambda: self.draw_preview())
        self._tmr.start(400)

    def roi_add(self):
        n = len(self.rois) + 1
        r = {"name": f"roi{n}", "type": "box", "min": [0, 0, 0], "max": [1, 1, 1]}
        if self.mesh is not None:
            lo, hi = self.mesh.bbox
            r.update(min=np.round(lo, 4).tolist(), max=np.round(hi, 4).tolist())
        self.rois.append(r)
        self._refresh_roi_list(len(self.rois) - 1)
        self.e_rname.setFocus()
        self.e_rname.selectAll()

    def roi_dup(self):
        i = self.l_roi.currentRow()
        if i < 0:
            return
        r = copy.deepcopy(self.rois[i])
        r["name"] += "_copy"
        self.rois.insert(i + 1, r)
        self._refresh_roi_list(i + 1)

    def roi_del(self):
        i = self.l_roi.currentRow()
        if i < 0:
            return
        del self.rois[i]
        self._refresh_roi_list(max(i - 1, 0))
        if not self.rois:
            self.l_roi.clear()
        self.draw_preview()

    def roi_fill_bbox(self):
        if self.mesh is None:
            QtWidgets.QMessageBox.information(self, "메시 필요", "먼저 [메시 미리보기] 로 형상을 읽어 주세요.")
            return
        lo, hi = self.mesh.bbox
        self.v_min.set(np.round(lo, 4))
        self.v_max.set(np.round(hi, 4))
        self._roi_edited()

    # ====================================================================== 메시 미리보기
    def _mesh_key(self, cfg):
        refine = [r for r in cfg["roi"] + (cfg["geometry"]["mesh"].get("refine") or []) if r.get("mesh_size")]
        return json.dumps([cfg["geometry"], refine], sort_keys=True, default=str)

    def _busy(self, on, msg=""):
        self.a_run.setEnabled(not on)
        self.a_mesh.setEnabled(not on)
        self.a_stop.setEnabled(on)
        if on:
            self.prog.setRange(0, 0 if "메시" in msg else 100)
            self.prog.setValue(0)
            self.statusBar().showMessage(msg)
            QtWidgets.QApplication.setOverrideCursor(Qt.CursorShape.BusyCursor)
        else:
            self.prog.setRange(0, 100)
            QtWidgets.QApplication.restoreOverrideCursor()

    def _start(self, fn, on_done, msg):
        self.worker = Worker(fn)
        self.worker.log.connect(self.log)
        self.worker.progress.connect(self._progress)
        self.worker.done.connect(on_done)
        self.worker.failed.connect(self._failed)
        self.worker.finished.connect(lambda: self._busy(False))
        self._busy(True, msg)
        self.worker.start()

    def _progress(self, frac, msg):
        self.prog.setRange(0, 100)
        self.prog.setValue(int(100 * frac))
        self.statusBar().showMessage(msg)

    def _failed(self, msg):
        if msg == "__cancelled__":
            self.log("중지됨.")
            self.statusBar().showMessage("중지됨", 5000)
            return
        self.log("오류: " + msg)
        first = msg.split("\n\n")[0]
        QtWidgets.QMessageBox.critical(self, "오류", first)
        self.statusBar().showMessage("오류: " + first, 10000)

    def stop(self):
        if self.worker is not None and self.worker.isRunning():
            self.worker.stop = True
            self.log("중지 요청… (현재 단계가 끝나면 멈춥니다)")

    def preview_mesh(self):
        try:
            cfg = self.full_cfg()
        except Exception as e:
            QtWidgets.QMessageBox.warning(self, "입력 확인", str(e))
            return
        key = self._mesh_key(cfg)
        if self.mesh is not None and key == self.mesh_key:
            self.draw_preview()
            self.tabs_out.setCurrentIndex(0)
            return
        from .geometry import load_step

        def job(w):
            w.emit_log(f"메시 생성: {cfg['geometry']['step_file']}")
            mesh = load_step(cfg["geometry"], w.emit_log, refine=cfg["roi"])
            w.emit_log("  " + mesh.summary())
            return mesh

        def done(mesh):
            self.mesh, self.mesh_key = mesh, key
            self._mesh_info()
            self.draw_preview()
            self.tabs_out.setCurrentIndex(0)
            self.statusBar().showMessage("메시 준비 완료. ROI 를 확인하고 [해석 실행] 을 누르세요.", 8000)

        self._start(job, done, "STEP 읽기·메시 생성 중…")

    def _mesh_info(self):
        m = self.mesh
        lo, hi = m.bbox
        warn = (f"<br><span style='color:#dc3c3d'>열린 모서리 {m.open_edges}개 — 닫힌 솔리드가 아니면 "
                "패널법 결과가 부정확합니다. '형상 치유'를 켜 보세요.</span>" if m.open_edges else "")
        self.l_mesh.setText(
            f"패널 <b>{m.n}</b>개 · 절점 {len(m.nodes)}개 · STEP 면 {len(np.unique(m.face))}개 · "
            f"덩어리 {m.n_components}개<br>표면적 {m.area.sum():.4g} m² · 부피 {m.volume:.4g} m³<br>"
            f"범위 x [{lo[0]:.3f}, {hi[0]:.3f}] · y [{lo[1]:.3f}, {hi[1]:.3f}] · z [{lo[2]:.3f}, {hi[2]:.3f}] m<br>"
            f"요소 크기 {m.mesh_size[0]:.4g} ~ {m.mesh_size[1]:.4g} m (배율 ×{m.mesh_scale:.2f})"
            f"<br>패널법 메모리 ≈ {16 * m.n ** 2 / 2**30:.2f} GB" + self._guess_text() + warn)
        self.l_mesh.setTextFormat(Qt.TextFormat.RichText)

    def _guess_text(self):
        try:
            from .auto import detect_body_type
            kind = detect_body_type(self.mesh, self.full_cfg())
        except Exception:
            return ""
        txt = {"aircraft": "날카로운 뒷전 있음 → 양력 해석",
               "bluff": "뭉툭한 뒷면 있음 → 후면(박리) 압력 모델",
               "streamlined": "유선형 (뒷전·뭉툭한 뒷면 없음)"}[kind]
        return (f"<br>형상 판단: <b>{txt}</b>. 지면 위 물체(자동차·건물)라면 ④ 해석 설정에서 "
                "형상 종류를 골라 주세요.")

    def _ground_widgets(self):
        on = self.k_ground.isChecked()
        self.c_gz.setEnabled(on)
        self.s_gz.setEnabled(on and self.c_gz.currentData() == "value")

    def apply_body_type(self, kind):
        """형상 종류 선택 → 해석 설정 위젯 (기본값 위에 PRESETS 적용)."""
        if getattr(self, "_loading", False):
            return
        from .config import _merge
        p = _merge({k: DEFAULTS[k] for k in ("flow", "reference", "analysis")}, PRESETS.get(kind, {}))
        a, r, f = p["analysis"], p["reference"], p["flow"]
        set_combo(self.c_method, a["method"])
        set_combo(self.c_lift, tri_key(a["lifting"]))
        self.k_ground.setChecked(bool(a["ground"]["enabled"]))
        set_combo(self.c_gz, a["ground"]["z"] if isinstance(a["ground"]["z"], str) else "value")
        self._ground_widgets()
        set_combo(self.c_base, tri_key(a["base_pressure"]["enabled"]))
        self.s_bcp.setValue(float(a["base_pressure"]["cp"]))
        self.k_turb.setChecked(float(a["transition_re"]) <= 0)
        if float(a["transition_re"]) > 0:
            self.s_tr.setValue(float(a["transition_re"]))
        self.k_ref["area"].setChecked(True)
        set_combo(self.c_area, r["area"] if r["area"] in ("planform", "frontal") else "auto")
        if "alpha_sweep" in PRESETS.get(kind, {}).get("flow", {}):
            self.s_alpha.setValue(0.0)
            self.k_sweep.setChecked(False)
        label = dict(BODY_TYPES)[kind]
        self.log(f"형상 종류 '{label}' 설정 적용: 양력 {self.c_lift.currentText()}, "
                 f"지면 {'켬 (' + self.c_gz.currentText() + ')' if self.k_ground.isChecked() else '끔'}, "
                 f"후면 압력 {self.c_base.currentText()} (Cp {self.s_bcp.value():g}), 기준 면적 {self.c_area.currentText()}")

    def fill_reference(self):
        if self.mesh is None:
            QtWidgets.QMessageBox.information(self, "메시 필요", "먼저 [메시 미리보기] 로 형상을 읽어 주세요.")
            return
        from .loads import default_reference
        kind = self.c_area.currentData()
        if kind == "auto":
            lift = self.c_lift.currentData()
            if lift == "auto":
                from .auto import detect_body_type
                lift = "on" if detect_body_type(self.mesh, self.full_cfg()) == "aircraft" else "off"
            kind = "planform" if lift == "on" else "frontal"
        ref = default_reference(self.mesh, {"area": kind, "chord": None, "span": None, "moment_center": None})
        self.s_area.setValue(ref["area"])
        self.s_chord.setValue(ref["chord"])
        self.s_span.setValue(ref["span"])
        self.v_mc.set(ref["moment_center"])
        for k in self.k_ref.values():
            k.setChecked(False)
        self.log(f"기준값 추정: S={ref['area']:.4g} m², c={ref['chord']:.4g} m, b={ref['span']:.4g} m")

    def _draw_placeholder(self):
        self.fig_pv.clear()
        ax = self.fig_pv.add_subplot(111)
        ax.axis("off")
        ax.text(0.5, 0.5, "Select a STEP file (tab 1), then press  'Mesh preview'  (F5)\n"
                "and  'Run'  (F9)", ha="center", va="center", fontsize=12, color=plots.INK2,
                transform=ax.transAxes)
        self.cv_pv.draw_idle()

    def draw_preview(self, focus_roi=False):
        if self.mesh is None:
            if focus_roi:
                QtWidgets.QMessageBox.information(self, "메시 필요", "먼저 [메시 미리보기] 로 형상을 읽어 주세요.")
            return
        if focus_roi:
            set_combo(self.c_view, "roi")
            self.tabs_out.setCurrentIndex(0)
        m = self.mesh
        mode = self.c_view.currentData()
        plots._style()
        fig = self.fig_pv
        fig.clear()
        allm = np.ones(m.n, bool)
        outline = None
        if mode == "faces":
            fid = np.unique(m.face, return_inverse=True)[1].ravel()
            cmap = matplotlib.colors.ListedColormap(plots.SERIES)
            vals = (fid % len(plots.SERIES)).astype(float)
            norm = matplotlib.colors.Normalize(-0.5, len(plots.SERIES) - 0.5)
        elif mode == "roi":
            vals = np.full(m.n, -1.0)
            sel = self.l_roi.currentRow()
            outline = []
            order = [i for i in range(len(self.rois)) if i != sel] + ([sel] if 0 <= sel < len(self.rois) else [])
            for i in order:                       # 선택한 ROI 를 마지막에 칠해 맨 위에 보이게
                try:
                    mk = roi_mod.select(m, self.rois[i])
                except Exception:
                    continue
                vals[mk if i == sel else (mk & (vals < 0))] = i % len(plots.SERIES)
                if i == sel:
                    outline.append((mk, plots.INK))
            cols = ["#dddddd"] + plots.SERIES
            cmap = matplotlib.colors.ListedColormap(cols)
            norm = matplotlib.colors.Normalize(-1.5, len(plots.SERIES) - 0.5)
        else:
            vals = np.zeros(m.n)
            cmap = matplotlib.colors.ListedColormap(["#c9d9ec"])
            norm = matplotlib.colors.Normalize(-1, 1)
        gs = fig.add_gridspec(2, 2, width_ratios=[1.25, 1], hspace=0.35, wspace=0.15,
                              top=0.88, bottom=0.14 if mode == "roi" else 0.08, left=0.03, right=0.97)
        ax = fig.add_subplot(gs[:, 0], projection="3d")
        plots._surface(ax, m, vals, allm, cmap, norm, view=(22, -128), outline=outline)
        if mode == "mesh":
            seg = m.nodes[m.edge_nodes]
            from mpl_toolkits.mplot3d.art3d import Line3DCollection
            ax.add_collection3d(Line3DCollection(seg, colors="#6b7f99", linewidths=0.2))
        ax.set_title("isometric (drag to rotate)", fontsize=9, color=plots.INK2)
        for k, (r, sg) in enumerate(((0, 1), (1, -1))):
            a2 = fig.add_subplot(gs[r, 1])
            plots._proj2d(a2, m, vals, allm, cmap, norm, 2, sg, outline=outline)
            a2.set_title(plots._view_name(2, sg), fontsize=9, color=plots.INK2)
            if mode == "faces":
                for f in np.unique(m.face):
                    s = m.face == f
                    nz = (m.area[s] * m.normal[s, 2]).sum() / m.area[s].sum()
                    if nz * sg > 0.2 or (abs(nz) <= 0.2 and sg == 1):
                        c = (m.centroid[s] * m.area[s, None]).sum(0) / m.area[s].sum()
                        a2.text(c[0], c[1], str(f), fontsize=9, fontweight="bold", ha="center", va="center",
                                bbox=dict(boxstyle="round,pad=0.2", fc="white", ec="none", alpha=0.85))
        if mode == "roi" and self.rois:
            hs = [matplotlib.lines.Line2D([], [], color=plots.SERIES[i % 8], lw=6) for i in range(len(self.rois))]
            fig.legend(hs, [r["name"] for r in self.rois], loc="lower center", ncol=min(6, len(self.rois)),
                       frameon=False)
        titles = {"roi": "Regions of interest (selected ROI outlined in black)",
                  "faces": "STEP face numbers  →  ROI type 'faces'", "mesh": f"Surface mesh — {m.n} panels"}
        fig.suptitle(titles[mode], fontsize=11, fontweight="bold")
        self.cv_pv.draw_idle()

    # ====================================================================== 해석
    def run(self):
        try:
            cfg = self.full_cfg()
        except Exception as e:
            QtWidgets.QMessageBox.warning(self, "입력 확인", str(e))
            return
        key = self._mesh_key(cfg)
        mesh = self.mesh if (self.mesh is not None and key == self.mesh_key) else None
        from .solver import run_analysis
        self.log_box.clear()

        def job(w):
            res = run_analysis(cfg, log=w.emit_log, make_plots=False, mesh=mesh,
                               progress=lambda f, m: w.progress.emit(f, m), cancel=lambda: w.stop)
            return res

        def done(res):
            self.res = res
            if mesh is None:
                self.mesh, self.mesh_key = res.mesh, key
                self._mesh_info()
            self._progress(0.95, "그림 그리는 중…")
            QtWidgets.QApplication.processEvents()
            try:
                plots.make_all(res, self.log)
            except Exception as e:
                self.log(f"그림 오류: {e}\n{traceback.format_exc()}")
            self.log(f"결과 저장 폴더: {cfg['output']['dir']}")
            self._show_results()
            self._progress(1.0, "완료")
            self.statusBar().showMessage(f"해석 완료 — 결과: {cfg['output']['dir']}", 15000)

        self._start(job, done, "해석 중…")

    def _show_results(self, keep_tab=False):
        cur = self.tabs_out.currentIndex()
        while self.tabs_out.count() > self.n_fixed_tabs:
            w = self.tabs_out.widget(self.n_fixed_tabs)
            self.tabs_out.removeTab(self.n_fixed_tabs)
            w.deleteLater()
        out = self.res.cfg["output"]
        for name, fig in self.res.figures.items():
            p = os.path.join(out["dir"], name)
            self.tabs_out.addTab(FigureTab(fig, p if os.path.exists(p) else None), self._fig_title(name))
        self.c_case.blockSignals(True)
        self.c_case.clear()
        for i, c in enumerate(self.res.cases):
            self.c_case.addItem(f"α = {c['alpha']:g}°, β = {c['beta']:g}°", i)
        self.c_case.setCurrentIndex(self.res.cases.index(self.res.primary))
        self.c_case.blockSignals(False)
        self._fill_table()
        self.tabs_out.setCurrentIndex(cur if keep_tab else self.n_fixed_tabs if self.res.figures else 1)

    @staticmethod
    def _fig_title(name):
        stem = name[:-4]
        for pre, lab in FIG_TITLES:
            if stem.startswith(pre):
                rest = stem[len(pre):]
                if pre in ("03_sections_", "05_distribution_") and rest[-2:-1] == "_":
                    rest = f"{rest[:-2]} ({rest[-1]})"          # 'right_wing_y' → 'right_wing (y)'
                return lab + rest if lab.endswith(": ") else lab
        return stem

    def _fill_table(self):
        if self.res is None or self.c_case.currentIndex() < 0:
            return
        case = self.res.cases[self.c_case.currentData()]
        cols = [("CL", "CL", 4), ("CD", "CD", 5), ("CD_p", "CD 압력", 5), ("CD_f", "CD 마찰", 5),
                ("CY", "CY", 4), ("Cl", "Cl 롤", 4), ("Cm", "Cm 피치", 4), ("Cn", "Cn 요", 4),
                ("L/D", "L/D", 2), ("L", "양력 [N]", 4), ("D", "항력 [N]", 4), ("Y", "옆힘 [N]", 4),
                ("cp_min", "Cp 최소", 3), ("cp_max", "Cp 최대", 3), ("area", "면적 [m²]", 4), ("panels", "패널", 0)]
        regs = list(case["coef"].keys())
        self.tbl.clear()
        self.tbl.setRowCount(len(regs))
        self.tbl.setColumnCount(len(cols))
        self.tbl.setHorizontalHeaderLabels([c[1] for c in cols])
        self.tbl.setVerticalHeaderLabels(["전체 (total)" if r == "total" else r for r in regs])
        for i, r in enumerate(regs):
            co = case["coef"][r]
            for j, (k, _, d) in enumerate(cols):
                v = co.get(k, float("nan"))
                txt = f"{v:.{d}f}" if d else f"{int(v)}"
                if k in ("L", "D", "Y"):
                    txt = f"{v:.4g}"
                it = QtWidgets.QTableWidgetItem(txt)
                it.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                if r == "total":
                    fnt = it.font()
                    fnt.setBold(True)
                    it.setFont(fnt)
                self.tbl.setItem(i, j, it)
        self.tbl.resizeColumnsToContents()
        t = case["coef"]["total"]
        st = self.res.state
        extra = ""
        if "CDi_trefftz" in t:
            extra = (f"<br><b>Trefftz 평면</b>: CL = {t['CL_trefftz']:.4f}, 유도항력 CDi = {t['CDi_trefftz']:.5f}, "
                     f"CDi + 마찰 = {t['CD_trefftz_total']:.5f} &nbsp;<span style='color:#666'>"
                     "(유도항력은 압력 적분보다 이 값이 더 정확)</span>")
        self.l_sum.setText(
            f"방법: <b>{'소스-더블릿 패널법' if self.res.method == 'panel' else '수정 Newton법'}</b> · "
            f"M = {st['M']:.3f}, V = {st['V']:.1f} m/s, q = {st['q']:.0f} Pa · 패널 {self.res.mesh.n}개 · "
            f"S = {self.res.ref['area']:.4g} m², c = {self.res.ref['chord']:.4g} m, b = {self.res.ref['span']:.4g} m"
            + extra)

    def copy_table(self):
        rows = ["\t" + "\t".join(self.tbl.horizontalHeaderItem(j).text() for j in range(self.tbl.columnCount()))]
        for i in range(self.tbl.rowCount()):
            rows.append(self.tbl.verticalHeaderItem(i).text() + "\t" +
                        "\t".join(self.tbl.item(i, j).text() for j in range(self.tbl.columnCount())))
        QtWidgets.QApplication.clipboard().setText("\n".join(rows))
        self.statusBar().showMessage("표를 클립보드에 복사했습니다 (엑셀에 붙여넣기 가능).", 5000)

    def replot_case(self):
        if self.res is None:
            return
        self.res.primary = self.res.cases[self.c_case.currentData()]
        save = self.res.cfg["output"].get("save_figures", True)
        self.res.cfg["output"]["save_figures"] = False          # 다른 받음각 그림은 파일로 덮어쓰지 않음
        QtWidgets.QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            plots.make_all(self.res, lambda *a: None)
        finally:
            self.res.cfg["output"]["save_figures"] = save
            QtWidgets.QApplication.restoreOverrideCursor()
        self._show_results()
        self.statusBar().showMessage(f"α = {self.res.primary['alpha']:g}° 그림으로 바꿨습니다 (파일은 저장하지 않음).", 6000)

    def closeEvent(self, ev):
        if self.worker is not None and self.worker.isRunning():
            self.worker.stop = True
            self.worker.wait(3000)
        ev.accept()


def main(argv=None):
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv if argv is None else argv)
    app.setApplicationName("STEP 공력 해석")
    app.setStyle("Fusion")
    w = MainWindow()
    args = sys.argv[1:] if argv is None else argv[1:]
    if args and os.path.exists(args[0]):
        w.load_cfg_file(os.path.abspath(args[0]))
    w.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
