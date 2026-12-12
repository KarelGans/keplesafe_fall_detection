"""Browse and replay recorded X7 clips (dataset/ and the probe's data/ folder).

  python x7_viewer.py

Left: file browser (session / subject / activity / clip) built from dataset/manifest.csv plus whatever is on disk.
Centre: Novelda-style 3D range-Doppler at the cursor + Doppler-time, range-time and motion energy for the whole clip.
Right: clip details; activity / label / note / ok can be edited and saved back to the manifest.
No radar needed.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pyqtgraph as pg
from PySide6 import QtCore, QtGui, QtWidgets

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import record_dataset as rd  # noqa: E402
import x7_probe as xp  # noqa: E402
from x7_gui import AxisConfig, Matrix3DPlot, fit_to_screen, scrollable  # noqa: E402  (also silences Novelda's GL cleanup warning)

PROBE_DIR = HERE / "data"
ROLE = QtCore.Qt.UserRole
SPEEDS = {"0.25×": 0.25, "0.5×": 0.5, "1×": 1.0, "2×": 2.0}
PLAY_MS = 40


def wrappable(path):
    """Let long paths/file names line-break after separators so they don't force a wide panel."""
    return str(path).replace("\\", "\\​").replace("/", "/​").replace("_", "_​")


class Clip:
    """One recording, processed into maps for display."""

    def __init__(self, path, rmin, rmax, win_s):
        X, fs, r, z = xp.load(path)
        self.path, self.fs, self.lead = Path(path), fs, float(z["lead"])
        self.meta = json.loads(str(z["meta"])) if "meta" in z.files else {}
        self.mode = self.meta.get("mode") or f"{int(z['fps_cfg'])}fps"
        self.channels, self.frames = X.shape[0], X.shape[1]
        self.seq_gaps = int(np.sum(np.diff(z["seq"]) != 1))
        self.dur = self.frames / fs
        m = (r >= rmin) & (r <= rmax)
        if m.sum() < 2:
            m[:] = True
        X, self.r = X[:, :, m], r[m]
        X = X - X.mean(axis=1, keepdims=True)
        B = X.shape[2]

        self.W = int(2 ** np.ceil(np.log2(max(16, fs * win_s))))
        hop = max(1, self.W // 8)
        starts = np.arange(0, max(1, self.frames - self.W + 1), hop)
        win = np.hanning(self.W).astype(np.float32)[None, :, None]
        self.cube = np.empty((len(starts), self.W, B), np.float32)       # power per (window, Doppler, range)
        for i, s0 in enumerate(starts):
            F = np.fft.fftshift(np.fft.fft(X[:, s0:s0 + self.W, :] * win, axis=1), axes=1)
            self.cube[i] = (np.abs(F) ** 2).sum(axis=0)
        self.t = (starts + self.W / 2) / fs
        self.fd = np.fft.fftshift(np.fft.fftfreq(self.W, 1 / fs))
        self.dc = np.abs(self.fd) < 1.5 * fs / self.W
        self.spec_db = 10 * np.log10(self.cube.sum(axis=2) + 1e-9)          # (n, W)
        self.energy_db = 10 * np.log10(self.cube[:, ~self.dc, :].sum(axis=(1, 2)) + 1e-9)
        self.rd_ref = 10 * np.log10(self.cube.max() + 1e-9)                  # heights relative to clip peak

        k = max(1, int(round(fs / 50)))
        P = (np.abs(X) ** 2).sum(axis=0)[: self.frames // k * k].reshape(-1, k, B).mean(axis=1)
        self.rt_db = 10 * np.log10(P + 1e-9)                                 # (blocks, range)

        noise = np.median(self.spec_db[:, ~self.dc])
        ext = [np.abs(self.fd[(row > noise + 10) & ~self.dc]).max() if np.any((row > noise + 10) & ~self.dc) else 0.0
               for row in self.spec_db]
        self.doppler_extent = float(max(ext)) if ext else 0.0
        self.peak_t = float(self.t[int(np.argmax(self.energy_db))])

    def rd_db(self, i):
        return 10 * np.log10(self.cube[i] + 1e-9) - self.rd_ref              # (W, range)


class Viewer(QtWidgets.QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("X7 recording viewer")
        pg.setConfigOptions(imageAxisOrder="row-major", antialias=False)
        self.clip = None
        self.plot3d = None
        self.idx = 0
        self.rows = []
        self.cur_item = None
        self._build_ui()
        self.play_timer = QtCore.QTimer(self)
        self.play_timer.timeout.connect(self.play_step)
        self.refresh_tree()

    # ------------------------------------------------------------------ UI

    def _build_ui(self):
        # left: file browser
        left = QtWidgets.QWidget()
        lv = QtWidgets.QVBoxLayout(left)
        self.ed_filter = QtWidgets.QLineEdit()
        self.ed_filter.setPlaceholderText("filter: subject, activity, label, note...")
        self.ed_filter.textChanged.connect(self.apply_filter)
        self.tree = QtWidgets.QTreeWidget()
        self.tree.setHeaderLabels(["Clip", "Label", "OK", "Motion dB", "Length"])
        self.tree.setColumnWidth(0, 170)
        self.tree.itemSelectionChanged.connect(self.on_select)
        h = QtWidgets.QHBoxLayout()
        for text, fn in (("Refresh", self.refresh_tree), ("Open .npz...", self.open_file), ("Show in Explorer", self.show_in_explorer)):
            b = QtWidgets.QPushButton(text)
            b.clicked.connect(fn)
            h.addWidget(b)
        self.lb_summary = QtWidgets.QLabel()
        self.lb_summary.setWordWrap(True)
        lv.addWidget(self.ed_filter)
        lv.addWidget(self.tree, 1)
        lv.addLayout(h)
        lv.addWidget(self.lb_summary)

        # centre: plots + transport
        centre = QtWidgets.QWidget()
        cv = QtWidgets.QVBoxLayout(centre)
        cv.setContentsMargins(0, 0, 0, 0)
        grid = QtWidgets.QGridLayout()
        cmap = pg.colormap.get("turbo") if "turbo" in pg.colormap.listMaps() else pg.colormap.get("viridis")
        pws = {k: pg.PlotWidget(title=t) for k, t in (("rd", "Range-Doppler at cursor"), ("spec", "Doppler-time"),
                                                    ("rt", "Range-time (static removed)"), ("en", "Motion energy (dB)"))}
        self.p_rd, self.p_spec, self.p_rt, self.p_en = (pws[k].getPlotItem() for k in ("rd", "spec", "rt", "en"))
        self.im_rd, self.im_spec, self.im_rt = pg.ImageItem(), pg.ImageItem(), pg.ImageItem()
        for p, im in ((self.p_rd, self.im_rd), (self.p_spec, self.im_spec), (self.p_rt, self.im_rt)):
            im.setColorMap(cmap)
            p.addItem(im)
        self.p_rd.setLabels(left="Doppler (Hz)", bottom="range (m)")
        self.p_spec.setLabels(left="Doppler (Hz)", bottom="time (s)")
        self.p_rt.setLabels(left="range (m)", bottom="time (s)")
        self.p_en.setLabels(left="dB", bottom="time (s)")
        self.cv_en = self.p_en.plot(pen=pg.mkPen("c", width=2))
        self.cursors, self.cues = [], []
        for p in (self.p_spec, self.p_rt, self.p_en):
            c = pg.InfiniteLine(angle=90, movable=True, pen=pg.mkPen("w", width=2))
            c.sigDragged.connect(lambda line: self.seek_time(line.value()))
            cue = pg.InfiniteLine(angle=90, movable=False, pen=pg.mkPen("r", width=1, style=QtCore.Qt.DashLine))
            p.addItem(c)
            p.addItem(cue)
            self.cursors.append(c)
            self.cues.append(cue)
            p.scene().sigMouseClicked.connect(lambda ev, p=p: self.on_plot_click(ev, p))

        self.rd_3d_holder = QtWidgets.QWidget()
        QtWidgets.QVBoxLayout(self.rd_3d_holder).setContentsMargins(0, 0, 0, 0)
        self.rd_stack = QtWidgets.QStackedWidget()
        self.rd_stack.addWidget(self.rd_3d_holder)
        self.rd_stack.addWidget(pws["rd"])
        for w, r, c in ((self.rd_stack, 0, 0), (pws["spec"], 0, 1), (pws["rt"], 1, 0), (pws["en"], 1, 1)):
            grid.addWidget(w, r, c)
        dummy = Matrix3DPlot(AxisConfig("Range", "m", 0, 1, 2), AxisConfig("Doppler", "Hz", -1, 1, 2), AxisConfig("Power", "dB", -1, 0, 2))
        self.rd_3d_holder.layout().addWidget(dummy.local_view)
        self.rd_3d_holder.layout().removeWidget(dummy.local_view)
        dummy.local_view.deleteLater()

        tb = QtWidgets.QHBoxLayout()
        self.bt_play = QtWidgets.QPushButton("▶ Play")
        self.bt_play.clicked.connect(self.toggle_play)
        bprev, bnext = QtWidgets.QPushButton("◀"), QtWidgets.QPushButton("▶|")
        bprev.clicked.connect(lambda: self.set_index(self.idx - 1))
        bnext.clicked.connect(lambda: self.set_index(self.idx + 1))
        self.slider = QtWidgets.QSlider(QtCore.Qt.Horizontal)
        self.slider.valueChanged.connect(self.set_index)
        self.cb_speed = QtWidgets.QComboBox()
        self.cb_speed.addItems(list(SPEEDS))
        self.cb_speed.setCurrentText("1×")
        self.lb_time = QtWidgets.QLabel("—")
        self.lb_time.setMinimumWidth(100)
        self.slider.setMinimumWidth(120)
        self.bt_play.setMaximumWidth(80)   # keep the transport buttons compact so the slider gets the width
        bprev.setMaximumWidth(36)
        bnext.setMaximumWidth(36)
        self.cb_speed.setMaximumWidth(64)
        tb.setSpacing(4)
        for w in (self.bt_play, bprev, bnext):
            tb.addWidget(w)
        tb.addWidget(self.slider, 1)
        tb.addWidget(self.cb_speed)
        tb.addWidget(self.lb_time)
        cv.addLayout(grid, 1)
        cv.addLayout(tb)

        # right: details + display settings
        right = QtWidgets.QWidget()
        rv = QtWidgets.QVBoxLayout(right)
        g = QtWidgets.QGroupBox("Clip")
        f = QtWidgets.QFormLayout(g)
        self.lb_file = QtWidgets.QLabel("—")
        self.lb_file.setWordWrap(True)
        self.lb_file.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        self.lb_info = QtWidgets.QLabel()
        self.lb_info.setWordWrap(True)
        f.addRow(self.lb_file)
        f.addRow(self.lb_info)
        rv.addWidget(g)

        g = QtWidgets.QGroupBox("Labels (saved to manifest.csv)")
        f = QtWidgets.QFormLayout(g)
        self.ed_activity, self.ed_label, self.ed_note = QtWidgets.QLineEdit(), QtWidgets.QLineEdit(), QtWidgets.QLineEdit()
        self.ck_ok = QtWidgets.QCheckBox("good clip (ok)")
        self.bt_save = QtWidgets.QPushButton("Save labels")
        self.bt_save.clicked.connect(self.save_labels)
        self.lb_edit = QtWidgets.QLabel()
        self.lb_edit.setStyleSheet("color:gray")
        self.lb_edit.setWordWrap(True)
        f.addRow("Activity", self.ed_activity)
        f.addRow("Label", self.ed_label)
        f.addRow("Note", self.ed_note)
        f.addRow(self.ck_ok)
        f.addRow(self.bt_save)
        f.addRow(self.lb_edit)
        rv.addWidget(g)

        g = QtWidgets.QGroupBox("Display")
        f = QtWidgets.QFormLayout(g)
        self.sp_rmin = QtWidgets.QDoubleSpinBox(decimals=2, minimum=0.0, maximum=10, value=0.8, singleStep=0.1, suffix=" m")
        self.sp_rmax = QtWidgets.QDoubleSpinBox(decimals=2, minimum=0.5, maximum=15, value=4.0, singleStep=0.1, suffix=" m")
        self.sp_win = QtWidgets.QDoubleSpinBox(decimals=2, minimum=0.05, maximum=2.0, value=0.25, singleStep=0.05, suffix=" s")
        self.sp_dyn = QtWidgets.QSpinBox(minimum=10, maximum=90, value=45, suffix=" dB")
        bt_apply = QtWidgets.QPushButton("Apply (reprocess clip)")
        bt_apply.clicked.connect(self.reload_clip)
        self.sp_dyn.valueChanged.connect(self.redraw)
        self.ck_3d = QtWidgets.QCheckBox("3D range-Doppler (Novelda view)")
        self.ck_3d.setChecked(True)
        self.ck_3d.toggled.connect(lambda on: (self.rd_stack.setCurrentIndex(0 if on else 1), self.draw_rd()))
        hint = QtWidgets.QLabel("Click or drag in the time plots to seek.\n3D: drag = rotate, scroll = zoom, R = reset,\nX/Y/Z = flat views. Space = play/pause.")
        hint.setStyleSheet("color:gray")
        f.addRow("Range min", self.sp_rmin)
        f.addRow("Range max", self.sp_rmax)
        f.addRow("Doppler window", self.sp_win)
        f.addRow(bt_apply)
        f.addRow("Dynamic range", self.sp_dyn)
        f.addRow(self.ck_3d)
        f.addRow(hint)
        rv.addWidget(g)
        rv.addStretch(1)

        split = QtWidgets.QSplitter()
        left.setMinimumWidth(240)
        split.addWidget(left)
        split.addWidget(centre)
        split.addWidget(scrollable(right))
        split.setStretchFactor(1, 1)
        self.setCentralWidget(split)
        fit_to_screen(self, 1750, 950)
        side = max(240, min(330, self.width() // 5))   # side panels shrink on small screens, plots get the rest
        split.setSizes([side, self.width() - 2 * side, side])
        QtGui.QShortcut(QtGui.QKeySequence("Space"), self, self.toggle_play)

    # ------------------------------------------------------------------ file browser

    def refresh_tree(self):
        sel = self.cur_item.data(0, ROLE)["path"] if self.cur_item else None
        self.cur_item = None   # its tree item is about to be deleted
        self.rows = rd.read_manifest()
        self.tree.clear()
        on_disk = {p.resolve() for p in rd.DATASET.rglob("*.npz")} if rd.DATASET.exists() else set()
        groups = {}

        def node(*keys):
            parent = None
            for i in range(1, len(keys) + 1):
                k = keys[:i]
                if k not in groups:
                    it = QtWidgets.QTreeWidgetItem([keys[i - 1]])
                    (parent.addChild(it) if parent else self.tree.addTopLevelItem(it))
                    groups[k] = it
                parent = groups[k]
            return parent

        listed = set()
        n_ok = n_bad = n_fall = 0
        for r in self.rows:
            p = (rd.DATASET / r["file"]).resolve()
            listed.add(p)
            it = QtWidgets.QTreeWidgetItem([Path(r["file"]).stem, r["label"], "✓" if r["ok"] == "1" else "✗",
                                            r["motion_db"], f"{float(r['seconds']):.0f}s"])
            it.setData(0, ROLE, {"path": p, "row": r})
            it.setToolTip(0, r["file"] + (f"\n{r['note']}" if r["note"] else ""))
            if not p.exists():
                it.setText(2, "missing")
                it.setForeground(0, QtGui.QBrush(QtGui.QColor("red")))
            elif r["ok"] != "1":
                for c in range(5):
                    it.setForeground(c, QtGui.QBrush(QtGui.QColor("#b00")))
            node(r["session"], r["subject"], r["activity"]).addChild(it)
            n_ok += r["ok"] == "1"
            n_bad += r["ok"] != "1"
            n_fall += r["ok"] == "1" and r["label"] == "fall"
        for p in sorted(on_disk - listed):
            it = QtWidgets.QTreeWidgetItem([p.stem, "", "?", "", ""])
            it.setData(0, ROLE, {"path": p, "row": None})
            it.setToolTip(0, str(p))
            node("(on disk, not in manifest)").addChild(it)
        if PROBE_DIR.exists():
            for p in sorted(PROBE_DIR.glob("*.npz")):
                if p.name.endswith("_maps.npz"):
                    continue
                it = QtWidgets.QTreeWidgetItem([p.stem, "", "", "", ""])
                it.setData(0, ROLE, {"path": p.resolve(), "row": None})
                it.setToolTip(0, str(p))
                node("probe recordings (data/)").addChild(it)
        self.tree.expandAll()
        self.lb_summary.setText(f"manifest: {n_ok} good ({n_fall} labelled 'fall'), {n_bad} marked bad<br>"
                                f"<span style='color:gray'>{wrappable(rd.MANIFEST)}</span>")
        self.apply_filter()
        if sel:
            for it in self.iter_clips():
                if it.data(0, ROLE)["path"] == sel:
                    self.tree.setCurrentItem(it)

    def iter_clips(self):
        it = QtWidgets.QTreeWidgetItemIterator(self.tree)
        while it.value():
            if it.value().data(0, ROLE):
                yield it.value()
            it += 1

    def apply_filter(self):
        q = self.ed_filter.text().strip().lower()

        def visit(item):
            d = item.data(0, ROLE)
            if d:
                text = " ".join([item.text(c) for c in range(5)] + [str(v) for v in (d["row"] or {}).values()]).lower()
                show = not q or all(w in text for w in q.split())
            else:
                show = any([visit(item.child(i)) for i in range(item.childCount())])
            item.setHidden(not show)
            return show

        for i in range(self.tree.topLevelItemCount()):
            visit(self.tree.topLevelItem(i))

    def open_file(self):
        fn, _ = QtWidgets.QFileDialog.getOpenFileName(self, "Open recording", str(HERE), "Radar clips (*.npz)")
        if fn:
            self.cur_item = None
            self.load(Path(fn), None)

    def show_in_explorer(self):
        if self.clip:
            subprocess.Popen(["explorer", "/select,", str(self.clip.path)])
        elif rd.DATASET.exists():
            os.startfile(rd.DATASET)

    def on_select(self):
        items = self.tree.selectedItems()
        if not items or not items[0].data(0, ROLE):
            return
        self.cur_item = items[0]
        d = items[0].data(0, ROLE)
        if not d["path"].exists():
            self.lb_file.setText(f"<b>file missing:</b> {wrappable(d['path'])}")
            return
        self.load(d["path"], d["row"])

    # ------------------------------------------------------------------ clip loading

    def load(self, path, row):
        self.stop_play()
        QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.WaitCursor)
        try:
            self.clip = Clip(path, self.sp_rmin.value(), self.sp_rmax.value(), self.sp_win.value())
        except Exception as e:
            QtWidgets.QApplication.restoreOverrideCursor()
            QtWidgets.QMessageBox.warning(self, "Load failed", f"{path}\n\n{type(e).__name__}: {e}")
            return
        QtWidgets.QApplication.restoreOverrideCursor()
        self.row = row
        c = self.clip
        self.lb_file.setText(f"<b>{wrappable(path.name)}</b><br><span style='color:gray'>{wrappable(path.parent)}</span>")
        nyq = c.fs / 2
        m = c.meta
        self.lb_info.setText(
            f"subject <b>{m.get('subject', '?')}</b>, "
            f"{m.get('mount', '?')} @ {m.get('sensor_height_m', '?')} m<br>"
            f"mode {c.mode}: {c.fs:.0f} fr/s per channel, {c.channels} channels<br>"
            f"{c.dur:.1f} s, {c.frames} frames/channel, seq gaps {c.seq_gaps}<br>"
            f"still before cue: {c.lead:.1f} s<br>"
            f"peak motion at {c.peak_t:.2f} s<br>"
            f"max Doppler extent {c.doppler_extent:.0f} Hz = {c.doppler_extent / nyq:.0%} of ±{nyq:.0f} Hz"
            + ("  <b style='color:#b00'>(near limit!)</b>" if c.doppler_extent > 0.9 * nyq else ""))
        editable = row is not None
        for w in (self.ed_activity, self.ed_label, self.ed_note, self.ck_ok, self.bt_save):
            w.setEnabled(editable)
        if editable:
            self.ed_activity.setText(row["activity"])
            self.ed_label.setText(row["label"])
            self.ed_note.setText(row["note"])
            self.ck_ok.setChecked(row["ok"] == "1")
            self.lb_edit.setText(f"rep {row['rep']}, recorded {row['recorded_at']}, motion check {row['motion_db']} dB")
        else:
            self.ed_activity.setText(str(m.get("activity", "")))
            self.ed_label.setText(str(m.get("label", "")))
            self.ed_note.setText(str(m.get("instruction", "")))
            self.ck_ok.setChecked(False)
            self.lb_edit.setText("not in the manifest: view only")

        rc = c.r
        span = max(rc[-1] - rc[0], 1e-3)
        self.im_spec.setImage(c.spec_db.T, autoLevels=False)
        self.im_spec.setRect(QtCore.QRectF(0, c.fd[0], c.dur, c.fs))
        self.im_rt.setImage(c.rt_db.T, autoLevels=False)
        self.im_rt.setRect(QtCore.QRectF(0, rc[0], c.dur, span))
        self.cv_en.setData(c.t, c.energy_db)
        for p in (self.p_spec, self.p_rt, self.p_en):
            p.setXRange(0, c.dur, padding=0.01)
        for cue in self.cues:
            cue.setValue(c.lead)
            cue.setVisible(c.lead > 0)
        self.p_spec.setTitle(f"Doppler-time (±{nyq:.0f} Hz)")

        lay = self.rd_3d_holder.layout()
        if self.plot3d is not None:
            lay.removeWidget(self.plot3d.local_view)
            self.plot3d.local_view.deleteLater()
        dyn = self.sp_dyn.value()
        self.plot3d = Matrix3DPlot(AxisConfig("Range", "m", rc[0], rc[-1], len(rc)),
                                   AxisConfig("Doppler", "Hz", c.fd[0], c.fd[-1], c.W),
                                   AxisConfig("Power", "dB", -dyn, 0, 10), plot_label="dB rel. to clip peak")
        lay.addWidget(self.plot3d.local_view)
        self.plot3d.initialize_plot()
        self.im_rd.setImage(c.rd_db(0), autoLevels=False)
        self.im_rd.setRect(QtCore.QRectF(rc[0], c.fd[0], span, c.fs))

        self.slider.blockSignals(True)
        self.slider.setRange(0, len(c.t) - 1)
        self.slider.blockSignals(False)
        self.redraw()
        self.set_index(int(np.argmax(c.energy_db)))   # open at the moment of strongest motion

    def reload_clip(self):
        if self.clip:
            self.load(self.clip.path, self.row)

    # ------------------------------------------------------------------ drawing / transport

    def redraw(self):
        c = self.clip
        if not c:
            return
        dyn = self.sp_dyn.value()
        hi = np.percentile(c.spec_db, 99.7)
        self.im_spec.setLevels((hi - dyn, hi + 2))
        hi = np.percentile(c.rt_db, 99.7)
        self.im_rt.setLevels((hi - dyn, hi + 2))
        if self.plot3d is not None:
            self.plot3d.change_zlims(-dyn, 0, instant_update=self.plot3d.initialized)
        self.draw_rd()

    def draw_rd(self):
        c = self.clip
        if not c:
            return
        z = c.rd_db(self.idx)
        dyn = self.sp_dyn.value()
        if self.ck_3d.isChecked() and self.plot3d is not None:
            self.plot3d.update_data(z.T.astype(np.float64))
        else:
            self.im_rd.setImage(z, autoLevels=False, levels=(-dyn, 0))

    def set_index(self, i):
        c = self.clip
        if not c:
            return
        i = int(np.clip(i, 0, len(c.t) - 1))
        self.idx = i
        self.slider.blockSignals(True)
        self.slider.setValue(i)
        self.slider.blockSignals(False)
        for cur in self.cursors:
            cur.setValue(c.t[i])
        phase = "" if c.lead <= 0 else ("  (before cue)" if c.t[i] < c.lead else "  (after cue)")
        self.lb_time.setText(f"{c.t[i]:5.2f} / {c.dur:.1f} s{phase}")
        self.draw_rd()

    def seek_time(self, t):
        if self.clip:
            self.set_index(int(np.searchsorted(self.clip.t, t)))

    def on_plot_click(self, ev, plot):
        if self.clip and plot.sceneBoundingRect().contains(ev.scenePos()) and ev.button() == QtCore.Qt.LeftButton:
            self.seek_time(plot.vb.mapSceneToView(ev.scenePos()).x())

    def toggle_play(self):
        if self.play_timer.isActive():
            self.stop_play()
        elif self.clip:
            if self.idx >= len(self.clip.t) - 1:
                self.set_index(0)
            self.play_timer.start(PLAY_MS)
            self.bt_play.setText("⏸ Pause")

    def stop_play(self):
        self.play_timer.stop()
        self.bt_play.setText("▶ Play")

    def play_step(self):
        c = self.clip
        t = c.t[self.idx] + PLAY_MS / 1000 * SPEEDS[self.cb_speed.currentText()]
        if t > c.t[-1]:
            self.stop_play()
            return
        self.set_index(int(np.searchsorted(c.t, t)))

    # ------------------------------------------------------------------ labels

    def save_labels(self):
        if not self.row:
            return
        import re
        a, lab = self.ed_activity.text().strip(), self.ed_label.text().strip()
        if not (re.fullmatch(r"[A-Za-z0-9_\-]+", a) and re.fullmatch(r"[A-Za-z0-9_\-]+", lab)):
            QtWidgets.QMessageBox.warning(self, "Labels", "Activity and label must be letters, digits, _ or - only.")
            return
        rows = rd.read_manifest()   # re-read so edits made elsewhere (e.g. the recorder) are not lost
        for r in rows:
            if r["file"] == self.row["file"]:
                r["activity"], r["label"], r["note"] = a, lab, self.ed_note.text().strip()
                r["ok"] = "1" if self.ck_ok.isChecked() else "0"
                self.row = r
        rd.write_manifest(rows)
        self.lb_edit.setText("saved to manifest.csv (the .npz file itself is not moved or changed)")
        self.refresh_tree()


def main():
    app = QtWidgets.QApplication(sys.argv)
    w = Viewer()
    w.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
