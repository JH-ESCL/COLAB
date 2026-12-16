"""입력 폼, 사전 목록 표, 결과 보기 위젯."""
from __future__ import annotations

import json
import os

import yaml
from PySide6 import QtCore, QtGui, QtWidgets

from . import core
from .fields import S, STEP_FILTER

Qt = QtCore.Qt


# --------------------------------------------------------------------------- 값 ↔ 글자

def to_text(v):
    if v is None:
        return ""
    if isinstance(v, str):
        return v
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return f"{v:g}" if isinstance(v, float) else str(v)
    t = yaml.safe_dump(v, allow_unicode=True, default_flow_style=True, width=10_000, sort_keys=False).strip()
    return t[:-4].strip() if t.endswith("\n...") else t


def from_text(t, plain=False):
    t = t.strip()
    if not t:
        return None
    if plain:
        return t
    return yaml.safe_load(t)


# --------------------------------------------------------------------------- 사전 목록 표

class DictListTable(QtWidgets.QWidget):
    """[{name:.., type:.., ...}, ...] 를 표로. 지정 열 + '기타' 열(나머지 키, YAML 한 줄)."""
    changed = QtCore.Signal(object)

    def __init__(self, columns, parent=None):
        super().__init__(parent)
        self.columns = list(columns)
        self.headers = self.columns + ["기타"]
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.table = QtWidgets.QTableWidget(0, len(self.headers))
        self.table.setHorizontalHeaderLabels(self.headers)
        self.table.horizontalHeader().setSectionResizeMode(QtWidgets.QHeaderView.Interactive)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.verticalHeader().setDefaultSectionSize(24)
        self.table.setMinimumHeight(110)
        self.table.setMaximumHeight(110)
        self.table.cellChanged.connect(self._emit)
        lay.addWidget(self.table)
        row = QtWidgets.QHBoxLayout()
        for text, fn in (("+ 행 추가", self.add_row), ("− 선택 행 삭제", self.del_row)):
            b = QtWidgets.QPushButton(text)
            b.setFlat(True)
            b.clicked.connect(fn)
            row.addWidget(b)
        row.addStretch(1)
        lay.addLayout(row)
        self._loading = False

    def set_value(self, items):
        self._loading = True
        items = items if isinstance(items, list) else []
        self.table.setRowCount(len(items))
        for r, it in enumerate(items):
            it = it if isinstance(it, dict) else {"name": it}
            rest = {k: v for k, v in it.items() if k not in self.columns}
            for c, key in enumerate(self.columns):
                self.table.setItem(r, c, QtWidgets.QTableWidgetItem(to_text(it.get(key))))
            self.table.setItem(r, len(self.columns), QtWidgets.QTableWidgetItem(to_text(rest) if rest else ""))
        self.table.resizeColumnsToContents()
        for c in range(len(self.headers)):
            self.table.setColumnWidth(c, min(max(self.table.columnWidth(c), 60), 260))
        h = 32 + 24 * max(len(items) + 1, 2)
        self.table.setMinimumHeight(min(h, 260))
        self.table.setMaximumHeight(max(min(h, 260), 110))
        self._loading = False

    def value(self):
        out = []
        for r in range(self.table.rowCount()):
            d = {}
            for c, key in enumerate(self.columns):
                it = self.table.item(r, c)
                v = from_text(it.text() if it else "", plain=(key == "name"))
                if v is not None:
                    d[key] = v
            it = self.table.item(r, len(self.columns))
            rest = from_text(it.text() if it else "")
            if isinstance(rest, dict):
                d.update(rest)
            elif rest is not None:
                raise ValueError(f"{r + 1}행 '기타' 칸은 {{키: 값, ...}} 형태여야 합니다.")
            out.append(d)
        return out

    def add_row(self):
        self.table.insertRow(self.table.rowCount())
        self._emit()

    def del_row(self):
        rows = sorted({i.row() for i in self.table.selectedIndexes()}, reverse=True)
        for r in rows:
            self.table.removeRow(r)
        if rows:
            self._emit()

    def _emit(self, *a):
        if self._loading:
            return
        try:
            v = self.value()
        except Exception as e:                                         # noqa: BLE001
            self.setToolTip(f"입력 오류: {e}")
            return
        self.setToolTip("")
        self.changed.emit(v)


# --------------------------------------------------------------------------- 입력 폼

class FieldEditor(QtWidgets.QWidget):
    """F 하나를 편집. changed(path, value) — value None 이면 키 삭제."""
    changed = QtCore.Signal(tuple, object)

    def __init__(self, spec, parent=None):
        super().__init__(parent)
        self.spec = spec
        lay = QtWidgets.QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        k = spec.kind
        self._loading = False
        if k == "bool":
            self.w = QtWidgets.QCheckBox()
            self.w.toggled.connect(lambda v: self._send(bool(v)))
        elif k == "choice":
            self.w = QtWidgets.QComboBox()
            self.w.addItem("(지정 안 함)", None)
            for c in spec.choices:
                self.w.addItem(str(c), c)
            self.w.currentIndexChanged.connect(lambda i: self._send(self.w.itemData(i)))
        elif k == "table":
            self.w = DictListTable(spec.columns)
            self.w.changed.connect(lambda v: self._send(v))
        else:
            self.w = QtWidgets.QLineEdit()
            self.w.editingFinished.connect(self._from_line)
            if spec.help:
                self.w.setPlaceholderText(spec.help)
        lay.addWidget(self.w, 1)
        if k == "file":
            b = QtWidgets.QToolButton()
            b.setText("…")
            b.setToolTip("파일 찾기")
            b.clicked.connect(self._browse)
            lay.addWidget(b)
        if spec.help and k not in ("float", "int", "str", "value", "file", "table"):
            self.setToolTip(spec.help)

    def set_value(self, v):
        self._loading = True
        k = self.spec.kind
        if k == "bool":
            self.w.setChecked(bool(v))
        elif k == "choice":
            i = self.w.findData(v)
            if i < 0 and v is not None:
                self.w.addItem(str(v), v)
                i = self.w.count() - 1
            self.w.setCurrentIndex(max(i, 0))
        elif k == "table":
            self.w.set_value(v)
        else:
            self.w.setText(to_text(v))
            self.w.setStyleSheet("")
        self._loading = False

    def _from_line(self):
        t = self.w.text().strip()
        try:
            if not t:
                v = None
            elif self.spec.kind == "float":
                v = float(t)
            elif self.spec.kind == "int":
                v = int(float(t))
            elif self.spec.kind in ("str", "file"):
                v = t
            else:
                v = yaml.safe_load(t)
        except (ValueError, yaml.YAMLError):
            self.w.setStyleSheet("background:#ffe3e0")
            self.w.setToolTip(f"'{t}' 은(는) 올바른 {self.spec.kind} 값이 아닙니다.")
            return
        self.w.setStyleSheet("")
        self._send(v)

    def _browse(self):
        start = self.w.text() or core.REPO
        p, _ = QtWidgets.QFileDialog.getOpenFileName(self, "형상 파일", os.path.dirname(start), STEP_FILTER)
        if p:
            self.w.setText(p)
            self._send(p)

    def _send(self, v):
        if not self._loading:
            self.changed.emit(self.spec.path, v)


class FormPanel(QtWidgets.QScrollArea):
    """FORMS 정의로 만든 '주요 입력' 폼. 입력 dict 를 직접 고치고 edited 신호를 냅니다."""
    edited = QtCore.Signal()

    def __init__(self, specs, parent=None):
        super().__init__(parent)
        self.setWidgetResizable(True)
        self.data = {}
        inner = QtWidgets.QWidget()
        v = QtWidgets.QVBoxLayout(inner)
        self.editors = []
        form = None
        for sp in specs:
            if isinstance(sp, tuple) and sp[0] == S:
                box = QtWidgets.QGroupBox(sp[1])
                form = QtWidgets.QFormLayout(box)
                form.setFieldGrowthPolicy(QtWidgets.QFormLayout.AllNonFixedFieldsGrow)
                form.setRowWrapPolicy(QtWidgets.QFormLayout.DontWrapRows)
                v.addWidget(box)
                continue
            ed = FieldEditor(sp)
            ed.changed.connect(self._on_change)
            self.editors.append(ed)
            if sp.kind == "table":
                lab = QtWidgets.QLabel(f"<b>{sp.label}</b>" + (f"<br><span style='color:#667'>{sp.help}</span>"
                                                                 if sp.help else ""))
                lab.setWordWrap(True)
                form.addRow(lab)
                form.addRow(ed)
            else:
                form.addRow(sp.label, ed)
        v.addStretch(1)
        self.setWidget(inner)

    def load(self, data):
        self.data = data
        for ed in self.editors:
            ed.set_value(core.get_path(data, ed.spec.path))

    def _on_change(self, path, value):
        core.set_path(self.data, path, value)
        self.edited.emit()


# --------------------------------------------------------------------------- 결과 보기

class ImageView(QtWidgets.QScrollArea):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAlignment(Qt.AlignCenter)
        self.label = QtWidgets.QLabel()
        self.label.setAlignment(Qt.AlignCenter)
        self.setWidget(self.label)
        self.setWidgetResizable(True)
        self.pix = None

    def show_file(self, path):
        self.pix = QtGui.QPixmap(path)
        self._fit()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._fit()

    def _fit(self):
        if self.pix is None or self.pix.isNull():
            self.label.setText("그림을 읽을 수 없습니다")
            return
        s = self.viewport().size() - QtCore.QSize(8, 8)
        p = self.pix
        if p.width() > s.width() or p.height() > s.height():
            p = p.scaled(s, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        self.label.setPixmap(p)


class ResultViewer(QtWidgets.QWidget):
    """결과 폴더 하나: 핵심 값 표 + 파일 목록 + 미리보기 (그림 / report.md / JSON / 표·글)."""

    def __init__(self, solver_key, parent=None):
        super().__init__(parent)
        self.solver_key = solver_key
        self.dir = None
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)

        self.key_table = QtWidgets.QTableWidget(0, 2)
        self.key_table.setHorizontalHeaderLabels(["항목", "값"])
        self.key_table.horizontalHeader().setStretchLastSection(True)
        self.key_table.verticalHeader().setVisible(False)
        self.key_table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.key_table.verticalHeader().setDefaultSectionSize(22)

        split = QtWidgets.QSplitter(Qt.Horizontal)
        self.tree = QtWidgets.QTreeWidget()
        self.tree.setHeaderLabels(["결과 파일"])
        self.tree.currentItemChanged.connect(self._select)
        self.tree.itemDoubleClicked.connect(self._open_external)
        self.stack = QtWidgets.QStackedWidget()
        self.empty = QtWidgets.QLabel("해석을 실행하거나 이전 결과를 고르면 여기에 결과가 나옵니다.")
        self.empty.setAlignment(Qt.AlignCenter)
        self.empty.setStyleSheet("color:#778")
        self.image = ImageView()
        self.md = QtWidgets.QTextBrowser()
        self.md.setOpenExternalLinks(True)
        self.json = QtWidgets.QTreeWidget()
        self.json.setHeaderLabels(["키", "값"])
        self.json.setColumnWidth(0, 260)
        self.text = QtWidgets.QPlainTextEdit()
        self.text.setReadOnly(True)
        self.text.setFont(QtGui.QFontDatabase.systemFont(QtGui.QFontDatabase.FixedFont))
        for w in (self.empty, self.image, self.md, self.json, self.text):
            self.stack.addWidget(w)
        split.addWidget(self.tree)
        split.addWidget(self.stack)
        split.setStretchFactor(1, 1)
        split.setSizes([230, 700])

        vs = QtWidgets.QSplitter(Qt.Vertical)
        vs.addWidget(self.key_table)
        vs.addWidget(split)
        vs.setSizes([170, 600])
        lay.addWidget(vs)

    # ---- 폴더
    def load_dir(self, d, select=None):
        self.dir = d
        self.tree.clear()
        self._fill_key_table(d)
        files = core.list_result_files(d)
        nodes = {}
        first = None
        preferred = None
        for rel in files:
            parts = rel.split(os.sep)
            parent = self.tree.invisibleRootItem()
            for i, p in enumerate(parts[:-1]):
                key = os.sep.join(parts[:i + 1])
                if key not in nodes:
                    it = QtWidgets.QTreeWidgetItem([p])
                    it.setIcon(0, self.style().standardIcon(QtWidgets.QStyle.SP_DirIcon))
                    parent.addChild(it)
                    nodes[key] = it
                parent = nodes[key]
            it = QtWidgets.QTreeWidgetItem([parts[-1]])
            it.setData(0, Qt.UserRole, os.path.join(d, rel))
            parent.addChild(it)
            first = first or it
            if select and rel == select:
                preferred = it
            elif preferred is None and rel in ("comparison.md", "report.md"):
                preferred = it
        self.tree.expandToDepth(0)
        target = preferred or first
        if target:
            self.tree.setCurrentItem(target)
        else:
            self.stack.setCurrentWidget(self.empty)

    def _fill_key_table(self, d):
        rows = []
        if d and os.path.isdir(d):
            S = core.find_summary(d)
            if self.solver_key == "coupled":
                one, two = (core.load_coupled_summary(os.path.join(d, m)) for m in ("one_way", "two_way"))
                if one and two:
                    cmp_rows, _ = core.compare_coupled(one, two)
                    self.key_table.setColumnCount(4)
                    self.key_table.setHorizontalHeaderLabels(["항목", "단방향", "양방향", "비 (양/단)"])
                    self.key_table.setRowCount(len(cmp_rows))
                    for r, (n, a, b, q) in enumerate(cmp_rows):
                        for c, v in enumerate((n, core._fmt(a) if a is not None else "-",
                                               core._fmt(b) if b is not None else "-",
                                               f"{q:.3g}" if q is not None else "-")):
                            self.key_table.setItem(r, c, QtWidgets.QTableWidgetItem(v))
                    self.key_table.resizeColumnToContents(0)
                    return
                S = core.load_coupled_summary(d)
                if S:
                    rows = core.coupled_metrics(S)
            elif S:
                rows = core.key_rows(self.solver_key, S)
        self.key_table.setColumnCount(2)
        self.key_table.setHorizontalHeaderLabels(["항목", "값"])
        self.key_table.setRowCount(len(rows))
        for r, (k, v) in enumerate(rows):
            self.key_table.setItem(r, 0, QtWidgets.QTableWidgetItem(k))
            self.key_table.setItem(r, 1, QtWidgets.QTableWidgetItem(v))
        self.key_table.resizeColumnToContents(0)

    # ---- 미리보기
    def _select(self, it, _prev=None):
        path = it.data(0, Qt.UserRole) if it else None
        if not path:
            return
        ext = os.path.splitext(path)[1].lower()
        try:
            if ext in (".png", ".jpg", ".jpeg", ".gif"):
                self.image.show_file(path)
                self.stack.setCurrentWidget(self.image)
            elif ext == ".md":
                with open(path, encoding="utf-8") as f:
                    txt = f.read()
                self.md.setSearchPaths([os.path.dirname(path)])
                doc = self.md.document()
                doc.setBaseUrl(QtCore.QUrl.fromLocalFile(os.path.dirname(path) + os.sep))
                doc.setMarkdown(txt)
                _limit_images(doc, os.path.dirname(path), max(self.md.viewport().width() - 40, 400))
                self.stack.setCurrentWidget(self.md)
            elif ext == ".json":
                with open(path, encoding="utf-8") as f:
                    data = json.load(f)
                self.json.clear()
                _json_tree(self.json.invisibleRootItem(), data)
                self.json.expandToDepth(0)
                self.stack.setCurrentWidget(self.json)
            else:
                with open(path, encoding="utf-8", errors="replace") as f:
                    self.text.setPlainText(f.read(300_000))
                self.stack.setCurrentWidget(self.text)
        except Exception as e:                                         # noqa: BLE001
            self.text.setPlainText(f"읽기 실패: {path}\n{e}")
            self.stack.setCurrentWidget(self.text)

    def _open_external(self, it, _col):
        path = it.data(0, Qt.UserRole)
        if path:
            QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(path))


def _limit_images(doc, base, max_w):
    """report.md 의 그림을 창 폭에 맞게 줄임 (Qt 마크다운은 그림 크기 지정이 없음)."""
    cur = QtGui.QTextCursor(doc)
    block = doc.begin()
    while block.isValid():
        it = block.begin()
        while not it.atEnd():
            frag = it.fragment()
            fmt = frag.charFormat()
            if frag.isValid() and fmt.isImageFormat():
                im = fmt.toImageFormat()
                src = im.name()
                p = src if os.path.isabs(src) else os.path.join(base, src)
                size = QtGui.QImageReader(p).size()
                if size.isValid() and size.width() > max_w:
                    im.setWidth(max_w)
                    im.setHeight(size.height() * max_w / size.width())
                    cur.setPosition(frag.position())
                    cur.setPosition(frag.position() + frag.length(), QtGui.QTextCursor.KeepAnchor)
                    cur.setCharFormat(im)
            it += 1
        block = block.next()


def _json_tree(parent, data, limit=400):
    if isinstance(data, dict):
        items = list(data.items())
    elif isinstance(data, list):
        if len(data) > 12 and all(isinstance(x, (int, float)) for x in data):
            parent.addChild(QtWidgets.QTreeWidgetItem(["(숫자 목록)", f"{len(data)}개: {to_text(data[:6])[:-1]}, …]"]))
            return
        items = [(f"[{i}]", v) for i, v in enumerate(data)]
    else:
        return
    for k, v in items[:limit]:
        if isinstance(v, (dict, list)) and not (isinstance(v, list) and len(v) <= 4
                                                 and all(isinstance(x, (int, float, str)) for x in v)):
            it = QtWidgets.QTreeWidgetItem([str(k), ""])
            parent.addChild(it)
            _json_tree(it, v)
        else:
            parent.addChild(QtWidgets.QTreeWidgetItem([str(k), core._fmt(v)]))
