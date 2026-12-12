"""Live X7 radar viewer + guided fall-dataset recorder (PySide6 + pyqtgraph).

  python x7_gui.py

The radar runs in a child process and streams continuously; recording a clip just slices the live stream.
Clips use the same .npz + dataset/manifest.csv format as record_dataset.py, so `x7_probe.py analyze` works on them.
"""
import json
import multiprocessing as mp
import queue
import re
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

import numpy as np
import pyqtgraph as pg
from PySide6 import QtCore, QtGui, QtWidgets

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import record_dataset as rd  # noqa: E402
import x7_probe as xp  # noqa: E402

sys.path.insert(0, str(xp.NODES))
import RangeDopplerPlotter.surface_plot_widget as spw  # noqa: E402
from RangeDopplerPlotter.surface_plot_widget import AxisConfig, Matrix3DPlot  # noqa: E402  Novelda's 3D surface view

_gl_text_del = spw.GLTextImage.__del__


def _quiet_gl_text_del(self):
    if sys.is_finalizing():  # OpenGL can no longer be called while Python shuts down; the driver frees it anyway
        return
    try:
        _gl_text_del(self)
    except Exception:  # label texture freed after its GL context is gone (harmless, happens at exit)
        pass


spw.GLTextImage.__del__ = _quiet_gl_text_del

MODES = {"1tx500": (500, xp.SINGLE_TX), "2tx250": (250, {})}
TICK_MS = 50
HIST_S = 10.0
NCOLS = int(HIST_S * 1000 / TICK_MS)
ASSUMED_FC = 7.3e9  # unverified, only used for the m/s hint in titles
PHASE_COLORS = {"idle": "#444", "prep": "#b8860b", "lead": "#1f6feb", "act": "#d1242f", "saved": "#1a7f37", "warn": "#9a6700"}


def grid_rows(gl, rows):
    """Fill a QGridLayout from rows of (widget or label text, column span) cells, 4 columns wide."""
    for row, cells in enumerate(rows):
        col = 0
        for w, span in cells:
            gl.addWidget(QtWidgets.QLabel(w) if isinstance(w, str) else w, row, col, 1, span)
            col += span


def collapsible(title, rows):
    """A header button that shows/hides a small grid of controls (starts collapsed)."""
    box = QtWidgets.QWidget()
    v = QtWidgets.QVBoxLayout(box)
    v.setContentsMargins(0, 0, 0, 0)
    bt = QtWidgets.QToolButton(text=title, checkable=True)
    bt.setToolButtonStyle(QtCore.Qt.ToolButtonTextBesideIcon)
    bt.setArrowType(QtCore.Qt.RightArrow)
    body = QtWidgets.QWidget()
    grid_rows(QtWidgets.QGridLayout(body), rows)
    body.setVisible(False)
    bt.toggled.connect(lambda on: (body.setVisible(on), bt.setArrowType(QtCore.Qt.DownArrow if on else QtCore.Qt.RightArrow)))
    v.addWidget(bt)
    v.addWidget(body)
    return box


def scrollable(widget):
    """Wrap a control column so it scrolls vertically instead of forcing a tall window."""
    sa = QtWidgets.QScrollArea()
    sa.setWidget(widget)
    sa.setWidgetResizable(True)
    sa.setFrameShape(QtWidgets.QFrame.NoFrame)
    sa.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
    sa.setMinimumWidth(widget.minimumSizeHint().width() + sa.verticalScrollBar().sizeHint().width())
    return sa


def fit_to_screen(win, w, h):
    """Open at w x h, but never larger than the available screen (small laptops, 125-150% display scaling)."""
    avail = QtGui.QGuiApplication.primaryScreen().availableGeometry()
    win.resize(min(w, int(avail.width() * 0.95)), min(h, int(avail.height() * 0.9)))
    win.move(avail.x() + (avail.width() - win.width()) // 2, avail.y() + (avail.height() - win.height()) // 4)


class Main(QtWidgets.QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("X7 fall-detection recorder")
        self.proc = self.q = self.stop_ev = None
        self.info = None
        self.rec = None
        self.last_file = None
        self.rows = rd.read_manifest()
        self._build_ui()
        self.on_session_changed()
        self.refresh_activities()
        self.timer = QtCore.QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(TICK_MS)

    # ------------------------------------------------------------------ UI

    def _build_ui(self):
        pg.setConfigOptions(imageAxisOrder="row-major", antialias=False)
        left = QtWidgets.QWidget()
        lv = QtWidgets.QVBoxLayout(left)
        lv.setContentsMargins(6, 6, 6, 6)
        lv.setSpacing(6)

        g = QtWidgets.QGroupBox("Radar")
        gl = QtWidgets.QGridLayout(g)
        self.cb_mode = QtWidgets.QComboBox()
        self.cb_mode.addItems(list(MODES))
        self.bt_radar = QtWidgets.QPushButton("Start radar")
        self.bt_radar.clicked.connect(self.toggle_radar)
        self.lb_status = QtWidgets.QLabel("stopped")
        self.lb_status.setWordWrap(True)
        gl.addWidget(self.cb_mode, 0, 0)
        gl.addWidget(self.bt_radar, 0, 1)
        gl.addWidget(self.lb_status, 1, 0, 1, 2)
        lv.addWidget(g)

        g = QtWidgets.QGroupBox("Session")
        gl = QtWidgets.QGridLayout(g)
        self.ed_session = QtWidgets.QLineEdit("GD3")
        self.ed_subject = QtWidgets.QLineEdit("s01")
        for w in (self.ed_session, self.ed_subject):
            w.editingFinished.connect(self.on_session_changed)
        self.cb_mount = QtWidgets.QComboBox()
        self.cb_mount.addItems(["wall", "ceiling"])
        self.sp_height = QtWidgets.QDoubleSpinBox(decimals=2, minimum=0.3, maximum=5.0, value=2.1, singleStep=0.05, suffix=" m")
        self.sp_tilt = QtWidgets.QDoubleSpinBox(decimals=0, minimum=0, maximum=90, value=0, suffix="° tilt")
        self.ed_room = QtWidgets.QLineEdit()
        self.ed_room.setPlaceholderText("room")
        self.mount_box = QtWidgets.QWidget()  # only shown for a new session; mounting is locked afterwards
        mh = QtWidgets.QHBoxLayout(self.mount_box)
        mh.setContentsMargins(0, 0, 0, 0)
        for w in (self.cb_mount, self.sp_height, self.sp_tilt, self.ed_room):
            mh.addWidget(w)
        self.lb_sess = QtWidgets.QLabel()
        self.lb_sess.setWordWrap(True)
        gl.addWidget(QtWidgets.QLabel("Session"), 0, 0)
        gl.addWidget(self.ed_session, 0, 1, 1, 3)
        gl.addWidget(self.mount_box, 1, 0, 1, 4)
        gl.addWidget(self.lb_sess, 2, 0, 1, 4)
        gl.addWidget(QtWidgets.QLabel("Subject"), 3, 0)
        gl.addWidget(self.ed_subject, 3, 1, 1, 3)
        lv.addWidget(g)

        g = QtWidgets.QGroupBox("Recording (type your own labels)")
        gl = QtWidgets.QGridLayout(g)
        self.ed_activity = QtWidgets.QLineEdit("fall_forward")
        self.ed_activity.setPlaceholderText("e.g. fall_forward, sit_floor, walk")
        self.ed_label = QtWidgets.QLineEdit("fall")
        self.ed_label.setPlaceholderText("class, e.g. fall / nonfall")
        self.sp_seconds = QtWidgets.QDoubleSpinBox(decimals=1, minimum=2, maximum=600, value=12, suffix=" s")
        self.sp_seconds.setToolTip("clip length")
        self.sp_lead = QtWidgets.QDoubleSpinBox(decimals=1, minimum=0, maximum=60, value=3, suffix=" s")
        self.sp_lead.setToolTip("seconds to stay still before the HIGH beep")
        self.ed_note = QtWidgets.QLineEdit()
        self.ed_note.setPlaceholderText("optional note / instruction")
        for w in (self.ed_activity, self.ed_label):
            w.textChanged.connect(self.refresh_activities)
        self.lb_count = QtWidgets.QLabel()
        self.lb_count.setWordWrap(True)
        self.sp_prep = QtWidgets.QSpinBox(minimum=0, maximum=30, value=5, suffix=" s prep")
        self.bt_rec = QtWidgets.QPushButton("Record clip")
        self.bt_rec.setMinimumHeight(32)
        self.bt_rec.clicked.connect(self.start_recording)
        self.bt_bad = QtWidgets.QPushButton("Mark last clip bad")
        self.bt_bad.clicked.connect(self.mark_last_bad)
        self.lb_phase = QtWidgets.QLabel("IDLE")
        self.lb_phase.setAlignment(QtCore.Qt.AlignCenter)
        fnt = self.lb_phase.font()
        fnt.setPointSize(16)
        fnt.setBold(True)
        self.lb_phase.setFont(fnt)
        self.lb_phase.setWordWrap(True)
        self.lb_phase.setMinimumHeight(48)
        self.set_phase("IDLE", "idle")
        self.pb = QtWidgets.QProgressBar()
        self.pb.setTextVisible(False)
        self.pb.setMaximumHeight(8)
        grid_rows(gl, (
            (("Activity", 1), (self.ed_activity, 3)),
            (("Label", 1), (self.ed_label, 3)),
            (("Clip", 1), (self.sp_seconds, 1), ("Still", 1), (self.sp_lead, 1)),
            (("Note", 1), (self.ed_note, 3)),
            ((self.lb_count, 4),),
            ((self.sp_prep, 2), (self.bt_rec, 2)),
            ((self.lb_phase, 4),),
            ((self.pb, 4),),
            ((self.bt_bad, 4),)))
        lv.addWidget(g)

        self.sp_rmin = QtWidgets.QDoubleSpinBox(decimals=2, minimum=0.0, maximum=10, value=0.8, singleStep=0.1, suffix=" m")
        self.sp_rmax = QtWidgets.QDoubleSpinBox(decimals=2, minimum=0.5, maximum=15, value=4.0, singleStep=0.1, suffix=" m")
        self.sp_dyn = QtWidgets.QSpinBox(minimum=10, maximum=90, value=45, suffix=" dB")
        self.sp_rmin.valueChanged.connect(self.update_crop)
        self.sp_rmax.valueChanged.connect(self.update_crop)
        self.sp_dyn.valueChanged.connect(self.update_zlims)
        self.ck_3d = QtWidgets.QCheckBox("3D view")
        self.ck_3d.setChecked(True)
        self.ck_3d.toggled.connect(lambda on: self.rd_stack.setCurrentIndex(0 if on else 1))
        hint = QtWidgets.QLabel("3D: drag rotate · scroll zoom · R reset · X/Y/Z flat views")
        hint.setStyleSheet("color:gray")
        hint.setWordWrap(True)
        lv.addWidget(collapsible("Display settings", (
            (("Range", 1), (self.sp_rmin, 1), ("to", 1), (self.sp_rmax, 1)),
            (("Contrast", 1), (self.sp_dyn, 1), (self.ck_3d, 2)),
            ((hint, 4),))))

        self.log = QtWidgets.QPlainTextEdit(readOnly=True)
        self.log.setMaximumBlockCount(500)
        self.log.setMinimumHeight(60)
        lv.addWidget(self.log, 1)

        plots = QtWidgets.QWidget()
        grid = QtWidgets.QGridLayout(plots)
        grid.setContentsMargins(0, 0, 0, 0)
        cmap = pg.colormap.get("turbo") if "turbo" in pg.colormap.listMaps() else pg.colormap.get("viridis")
        pws = {k: pg.PlotWidget(title=t) for k, t in (("rd", "Range-Doppler (live)"), ("spec", "Doppler-time"),
                                                    ("rt", "Range-time (static removed)"), ("en", "Motion energy (dB)"))}
        self.p_rd, self.p_spec, self.p_rt, self.p_en = (pws[k].getPlotItem() for k in ("rd", "spec", "rt", "en"))
        self.rd_3d_holder = QtWidgets.QWidget()
        QtWidgets.QVBoxLayout(self.rd_3d_holder).setContentsMargins(0, 0, 0, 0)
        self.rd_stack = QtWidgets.QStackedWidget()
        self.rd_stack.addWidget(self.rd_3d_holder)  # 0: Novelda 3D surface
        self.rd_stack.addWidget(pws["rd"])          # 1: flat heatmap
        for w, r, c in ((self.rd_stack, 0, 0), (pws["spec"], 0, 1), (pws["rt"], 1, 0), (pws["en"], 1, 1)):
            grid.addWidget(w, r, c)
        self.plot3d = None
        # add and remove a dummy plot to initialise the OpenGL context, same as Novelda's plotters do
        dummy = Matrix3DPlot(AxisConfig("Range", "m", 0, 1, 2), AxisConfig("Doppler", "Hz", -1, 1, 2), AxisConfig("Power", "dB", -1, 0, 2))
        self.rd_3d_holder.layout().addWidget(dummy.local_view)
        self.rd_3d_holder.layout().removeWidget(dummy.local_view)
        dummy.local_view.deleteLater()
        self.im_rd, self.im_spec, self.im_rt = pg.ImageItem(), pg.ImageItem(), pg.ImageItem()
        for p, im in ((self.p_rd, self.im_rd), (self.p_spec, self.im_spec), (self.p_rt, self.im_rt)):
            im.setColorMap(cmap)
            p.addItem(im)
        self.p_rd.setLabels(left="Doppler (Hz)", bottom="range (m)")
        self.p_spec.setLabels(left="Doppler (Hz)", bottom="time (s)")
        self.p_rt.setLabels(left="range (m)", bottom="time (s)")
        self.p_en.setLabels(left="dB", bottom="time (s)")
        self.cv_en = self.p_en.plot(pen=pg.mkPen("c", width=2))
        self.cv_rec = self.p_en.plot(pen=None, fillLevel=0, brush=(255, 80, 80, 60), stepMode="center")
        self.p_en.setXRange(-HIST_S, 0)

        split = QtWidgets.QSplitter()
        split.addWidget(scrollable(left))
        split.addWidget(plots)
        split.setStretchFactor(1, 1)
        split.setCollapsible(0, False)
        self.setCentralWidget(split)
        fit_to_screen(self, 1500, 900)

    def say(self, msg):
        self.log.appendPlainText(f"{datetime.now():%H:%M:%S}  {msg}")

    def set_phase(self, text, kind):
        self.lb_phase.setText(text)
        self.lb_phase.setStyleSheet(f"background:{PHASE_COLORS[kind]}; color:white; border-radius:6px;")

    # ------------------------------------------------------------------ session / manifest

    def ids(self):
        return self.ed_session.text().strip(), self.ed_subject.text().strip()

    def on_session_changed(self):
        name = self.ed_session.text().strip()
        fn = rd.DATASET / name / "session.json"
        exists = fn.exists()
        self.mount_box.setVisible(not exists)
        if exists:
            s = json.loads(fn.read_text())
            self.cb_mount.setCurrentText(s.get("mount", "wall"))
            self.sp_height.setValue(float(s.get("sensor_height_m", 2.1)))
            self.sp_tilt.setValue(float(s.get("tilt_deg", 0) or 0))
            self.ed_room.setText(s.get("room", ""))
            self.lb_sess.setText(f"<span style='color:gray'>locked: {self.cb_mount.currentText()} · "
                                 f"{self.sp_height.value():.2f} m · tilt {self.sp_tilt.value():.0f}°</span>")
        else:
            self.lb_sess.setText("new session: set mount · height · tilt · room above")
        self.refresh_activities()

    def ensure_session(self):
        name = self.ed_session.text().strip()
        fn = rd.DATASET / name / "session.json"
        if fn.exists():
            return json.loads(fn.read_text())
        sess = {"session": name, "mount": self.cb_mount.currentText(), "sensor_height_m": self.sp_height.value(),
                "tilt_deg": self.sp_tilt.value(), "room": self.ed_room.text(), "notes": "",
                "created": datetime.now().isoformat(timespec="seconds")}
        fn.parent.mkdir(parents=True, exist_ok=True)
        fn.write_text(json.dumps(sess, indent=2))
        self.say(f"created session {fn}")
        self.on_session_changed()
        return sess

    def done(self, activity):
        session, subject = self.ids()
        mode = self.cb_mode.currentText()
        return sum(1 for r in self.rows if r["ok"] == "1" and r["session"] == session and r["subject"] == subject
                   and r["mode"] == mode and r["activity"] == activity)

    def refresh_activities(self):
        """Show how many good clips this subject already has, for the typed activity and overall."""
        if not hasattr(self, "lb_count"):
            return
        session, subject = self.ids()
        mine = [r for r in self.rows if r["ok"] == "1" and r["session"] == session and r["subject"] == subject]
        per = {}
        for r in mine:
            per[(r["activity"], r["label"])] = per.get((r["activity"], r["label"]), 0) + 1
        act = self.ed_activity.text().strip()
        lines = [f"<b>{self.done(act)}</b> good clip(s) of '{act}' for {subject} / {self.cb_mode.currentText()}"]
        if per:
            lines.append("so far: " + ", ".join(f"{a} [{lab}] ×{n}" for (a, lab), n in sorted(per.items())))
        self.lb_count.setText("<br>".join(lines))

    def mark_last_bad(self):
        if not self.last_file:
            return
        for r in self.rows:
            if r["file"] == self.last_file:
                r["ok"], r["note"] = "0", "marked bad by operator"
        rd.write_manifest(self.rows)
        self.say(f"marked bad: {self.last_file}")
        self.last_file = None
        self.refresh_activities()

    # ------------------------------------------------------------------ radar process

    def toggle_radar(self):
        if self.proc is None:
            self.start_radar()
        else:
            self.stop_radar()

    def start_radar(self):
        mode = self.cb_mode.currentText()
        fps, ov = MODES[mode]
        ctx = mp.get_context("spawn")
        self.q, self.stop_ev = ctx.Queue(), ctx.Event()
        self.proc = ctx.Process(target=xp.stream_worker, args=(fps, ov, self.q, self.stop_ev), daemon=True)
        self.proc.start()
        # Windows mp pipes block the sender until each message is read, so drain them continuously in a thread
        self.inbox, self.reader_stop = queue.Queue(), threading.Event()
        self.reader = threading.Thread(target=self._reader, args=(self.q, self.inbox, self.reader_stop), daemon=True)
        self.reader.start()
        self.mode, self.fs = mode, float(fps)
        self.info = None
        self.cb_mode.setEnabled(False)
        self.bt_radar.setText("Stop radar")
        self.lb_status.setText("starting: uploading firmware...")
        self.say(f"radar starting in {mode}")

    @staticmethod
    def _reader(q, inbox, stop):
        while not stop.is_set():
            try:
                m = q.get(timeout=0.2)
            except queue.Empty:
                continue
            except (EOFError, OSError):
                break
            inbox.put(m)
            if m[0] in ("error", "stopped"):
                break

    def stop_radar(self, reason=None):
        if self.rec:
            self.abort_recording("radar stopped")
        if self.proc is not None:
            self.stop_ev.set()
            self.proc.join(3)
            if self.proc.is_alive():
                self.proc.terminate()
                self.proc.join(2)
            self.reader_stop.set()
            self.reader.join(1)
        self.proc = self.q = self.stop_ev = None
        self.info = None
        self.cb_mode.setEnabled(True)
        self.bt_radar.setText("Start radar")
        self.lb_status.setText(reason or "stopped")
        self.say(reason or "radar stopped")

    def on_info(self, info):
        self.info = info
        B = info["shape"][-1]
        self.r = info["range_offset"] + np.arange(B) * info["bin_length"]
        self.W = int(2 ** np.ceil(np.log2(max(16, self.fs * 0.25))))
        self.fd = np.fft.fftshift(np.fft.fftfreq(self.W, 1 / self.fs))
        self.dc = np.abs(self.fd) < 1.5 * self.fs / self.W
        self.hann = np.hanning(self.W).astype(np.float32)[:, None, None]
        self.tail, self.bg = {}, {}
        self.rt_acc, self.rt_n = np.zeros(B), 0
        self.spec_hist = np.full((self.W, NCOLS), np.nan)
        self.rt_hist = np.full((B, NCOLS), np.nan)
        self.en_hist = np.full(NCOLS, np.nan)
        self.rec_hist = np.zeros(NCOLS)
        self.rd_hi = None
        self.hop = self.fs * TICK_MS / 1000      # frames per Tx per history column, so the time axis follows the data
        self.pending = 0
        self.last_seq, self.gaps, self.n_frames, self.rate_t0, self.rate_n = None, 0, 0, time.time(), 0
        self.update_crop()
        vmax = self.fs / 2 * (3e8 / ASSUMED_FC) / 2
        self.p_spec.setTitle(f"Doppler-time (±{self.fs / 2:.0f} Hz ≈ ±{vmax:.1f} m/s @ 7.3 GHz, assumed)")
        self.say(f"streaming: {B} range bins, {info['bin_length'] * 100:.2f} cm/bin, window {self.W} frames ({self.W / self.fs:.2f} s)")

    def update_crop(self):
        if not self.info:
            return
        self.crop = (self.r >= self.sp_rmin.value()) & (self.r <= self.sp_rmax.value())
        if self.crop.sum() < 2:
            self.crop[:] = True
        rc = self.r[self.crop]
        span = max(rc[-1] - rc[0], self.info["bin_length"])
        self.rects = {  # applied after each setImage: ImageItem.setRect needs an image first
            self.im_rd: QtCore.QRectF(rc[0], -self.fs / 2, span, self.fs),
            self.im_spec: QtCore.QRectF(-HIST_S, -self.fs / 2, HIST_S, self.fs),
            self.im_rt: QtCore.QRectF(-HIST_S, rc[0], HIST_S, span),
        }
        self.build_3d()

    def build_3d(self):
        """(Re)create Novelda's 3D surface for the current range crop and Doppler window."""
        lay = self.rd_3d_holder.layout()
        if self.plot3d is not None:
            lay.removeWidget(self.plot3d.local_view)
            self.plot3d.local_view.deleteLater()
        rc = self.r[self.crop]
        dyn = self.sp_dyn.value()
        self.plot3d = Matrix3DPlot(AxisConfig("Range", "m", rc[0], rc[-1], len(rc)),
                                   AxisConfig("Doppler", "Hz", self.fd[0], self.fd[-1], self.W),
                                   AxisConfig("Power", "dB", -dyn, 0, 10),
                                   plot_label="all channels, dB rel. to peak")
        lay.addWidget(self.plot3d.local_view)
        self.plot3d.initialize_plot()

    def update_zlims(self):
        if self.plot3d is not None:
            dyn = self.sp_dyn.value()
            self.plot3d.change_zlims(-dyn, 0)

    def on_frames(self, d, tx, seq, ts):
        if self.last_seq is not None and seq[0] != self.last_seq + 1:
            self.gaps += 1
        self.gaps += int(np.sum(np.diff(seq) != 1))
        self.last_seq = int(seq[-1])
        self.n_frames += len(seq)
        self.rate_n += len(seq)
        self.pending += int(np.sum(tx == tx.min()))
        if self.rec and self.rec["phase"] in ("lead", "act"):
            for k, v in (("data", d), ("tx", tx), ("seq", seq), ("ts", ts)):
                self.rec[k].append(v)
        iq = (d[:, :, 0, :] + 1j * d[:, :, 1, :]).astype(np.complex64)  # (n, rx, bins)
        a = 1 - np.exp(-len(seq) / len(np.unique(tx)) / self.fs / 2.0)   # ~2 s background time constant
        for t in np.unique(tx):
            x = iq[tx == t]
            self.tail[t] = np.concatenate([self.tail.get(t, x[:0]), x])[-self.W:]
            m = x.mean(axis=0)
            self.bg[t] = m if t not in self.bg else (1 - a) * self.bg[t] + a * m
            self.rt_acc += (np.abs(x - self.bg[t]) ** 2).sum(axis=1).mean(axis=0)
        self.rt_n += 1

    # ------------------------------------------------------------------ main loop

    def tick(self):
        if self.q is not None:
            got = False
            while True:
                try:
                    msg = self.inbox.get_nowait()
                except queue.Empty:
                    break
                if msg[0] == "info":
                    self.on_info(msg[1])
                elif msg[0] == "frames" and self.info:
                    self.on_frames(*msg[1:])
                    got = True
                elif msg[0] == "error":
                    self.stop_radar(f"radar error: {msg[1]}")
                    return
                elif msg[0] == "stopped":
                    self.stop_radar("radar stream ended")
                    return
            if got:
                self.update_plots()
            elif self.proc is not None and not self.proc.is_alive():
                self.stop_radar("radar process exited")
            now = time.time()
            if self.info and now - self.rate_t0 >= 1.0:
                ntx = max(1, len(self.tail))
                self.lb_status.setText(f"{self.mode}: {self.rate_n / (now - self.rate_t0) / ntx:.0f} frames/s per Tx, "
                                       f"{2 * ntx} channels, gaps {self.gaps}")
                self.rate_t0, self.rate_n = now, 0
        self.update_recording()

    def update_plots(self):
        tails = [self.tail[t] for t in sorted(self.tail)]
        k = int(self.pending // self.hop)
        if not tails or any(len(t) < self.W for t in tails) or k == 0:
            return
        self.pending -= k * self.hop
        k = min(k, NCOLS)
        X = np.stack(tails)[:, :, :, self.crop]                       # (tx, W, rx, bins)
        X = X - X.mean(axis=1, keepdims=True)
        F = np.fft.fftshift(np.fft.fft(X * self.hann, axis=1), axes=1)
        P = (np.abs(F) ** 2).sum(axis=(0, 2))                          # (W, bins)
        rd_db = 10 * np.log10(P + 1e-9)
        col = 10 * np.log10(P.sum(axis=1) + 1e-9)
        en = 10 * np.log10(P[~self.dc].sum() + 1e-9)
        rt = 10 * np.log10(self.rt_acc / max(1, self.rt_n) + 1e-9)
        self.rt_acc[:], self.rt_n = 0, 0

        for arr, val in ((self.spec_hist, col), (self.rt_hist, rt)):
            arr[:, :-k] = arr[:, k:]
            arr[:, -k:] = val[:, None]
        recv = {"lead": 1, "act": 2}.get(self.rec["phase"], 0) if self.rec else 0
        for arr, val in ((self.en_hist, en), (self.rec_hist, recv)):
            arr[:-k] = arr[k:]
            arr[-k:] = val

        dyn = self.sp_dyn.value()
        hi = rd_db.max()
        self.rd_hi = hi if self.rd_hi is None else max(hi, 0.95 * self.rd_hi + 0.05 * hi)
        self.im_rd.setImage(rd_db, autoLevels=False, levels=(self.rd_hi - dyn, self.rd_hi))
        if self.plot3d is not None and self.ck_3d.isChecked():
            self.plot3d.update_data((rd_db - self.rd_hi).T.astype(np.float64))  # (range, Doppler) like Novelda
        sh = np.nanpercentile(self.spec_hist, 99.5)
        self.im_spec.setImage(np.nan_to_num(self.spec_hist, nan=sh - dyn), autoLevels=False, levels=(sh - dyn, sh + 3))
        rtc = self.rt_hist[self.crop]
        rh = np.nanpercentile(rtc, 99.5)
        self.im_rt.setImage(np.nan_to_num(rtc, nan=rh - dyn), autoLevels=False, levels=(rh - dyn, rh + 3))
        for im, rect in self.rects.items():
            im.setRect(rect)
        t = np.linspace(-HIST_S, 0, NCOLS)
        self.cv_en.setData(t, self.en_hist)
        lo = np.nanmin(self.en_hist) if np.isfinite(self.en_hist).any() else 0
        hi_e = np.nanmax(self.en_hist) if np.isfinite(self.en_hist).any() else 1
        edges = np.linspace(-HIST_S, 0, NCOLS + 1)
        self.cv_rec.setData(edges, np.where(self.rec_hist > 0, hi_e, lo))
        self.cv_rec.setFillLevel(lo)

    # ------------------------------------------------------------------ recording

    def start_recording(self):
        if self.rec:
            return
        if not self.info:
            QtWidgets.QMessageBox.warning(self, "Radar", "Start the radar first and wait until data is streaming.")
            return
        session, subject = self.ids()
        for name, v in (("session", session), ("subject", subject)):
            if not re.fullmatch(r"[A-Za-z0-9_\-]+", v):
                QtWidgets.QMessageBox.warning(self, "Session", f"{name} must be letters, digits, _ or - only.")
                return
        activity, label = self.ed_activity.text().strip(), self.ed_label.text().strip()
        for name, v in (("activity", activity), ("label", label)):
            if not re.fullmatch(r"[A-Za-z0-9_\-]+", v):
                QtWidgets.QMessageBox.warning(self, "Labels", f"{name} must be letters, digits, _ or - only (no spaces).")
                return
        if self.sp_lead.value() >= self.sp_seconds.value():
            QtWidgets.QMessageBox.warning(self, "Timing", "'Still before cue' must be shorter than the clip length.")
            return
        sess = self.ensure_session()
        act = rd.Act(activity, label, self.sp_seconds.value(), self.sp_lead.value(), 0, self.ed_note.text().strip())
        now = time.time()
        self.rec = {"act": act, "sess": sess, "phase": "prep", "t_prep_end": now + self.sp_prep.value(),
                    "last_beep": None, "data": [], "tx": [], "seq": [], "ts": []}
        for w in self.lockable():
            w.setEnabled(False)

    def lockable(self):
        return (self.bt_rec, self.ed_activity, self.ed_label, self.sp_seconds, self.sp_lead, self.ed_note,
                self.ed_session, self.ed_subject, self.bt_radar)

    def update_recording(self):
        r = self.rec
        if not r:
            return
        now, act = time.time(), r["act"]
        if r["phase"] == "prep":
            left = r["t_prep_end"] - now
            if left > 0:
                n = int(np.ceil(left))
                if r["last_beep"] != n:
                    r["last_beep"] = n
                    xp.beep(800, 80)
                self.set_phase(f"GET READY  {n}", "prep")
                self.pb.setValue(0)
                return
            r.update(phase="lead" if act.lead else "act", t0=now, t_cue=now + act.lead, t_end=now + act.seconds)
            xp.beep(440, 150)
            if not act.lead:
                xp.beep(1200, 400)
        if r["phase"] == "lead" and now >= r["t_cue"]:
            r["phase"] = "act"
            xp.beep(1200, 400)
        self.pb.setValue(int(100 * min(1, (now - r["t0"]) / act.seconds)))
        if r["phase"] == "lead":
            self.set_phase(f"STAY STILL  {r['t_cue'] - now:.1f}", "lead")
        elif now < r["t_end"]:
            self.set_phase("ACT NOW" if act.lead else "RECORDING", "act")
        else:
            self.finish_recording()

    def abort_recording(self, why):
        self.say(f"recording aborted: {why}")
        self.rec = None
        self.set_phase("ABORTED", "warn")
        self.unlock()

    def unlock(self):
        for w in self.lockable():
            w.setEnabled(True)

    def finish_recording(self):
        r, act = self.rec, self.rec["act"]
        self.rec = None
        xp.beep(440, 600)
        self.unlock()
        if not r["data"]:
            self.set_phase("NO DATA", "warn")
            self.say("recording got no frames")
            return
        session, subject = self.ids()
        data, tx = np.concatenate(r["data"]), np.concatenate(r["tx"])
        seq, ts = np.concatenate(r["seq"]), np.concatenate(r["ts"])
        out = rd.DATASET / session / subject / act.name / f"{datetime.now():%Y%m%d_%H%M%S}_{self.mode}.npz"
        out.parent.mkdir(parents=True, exist_ok=True)
        n = self.done(act.name) + 1
        meta = {**r["sess"], "subject": subject, "activity": act.name, "label": act.label,
                "rep": n, "mode": self.mode, "instruction": act.instruction, "recorder": "x7_gui"}
        np.savez(out, data=data, tx=tx, seq=seq, ts=ts, host=ts / 1000.0, fps_cfg=int(self.fs), lead=float(act.lead),
                 label=act.name, overrides=json.dumps(MODES[self.mode][1]), meta=json.dumps(meta),
                 range_offset=self.info["range_offset"], bin_length=self.info["bin_length"])
        gaps = int(np.sum(np.diff(seq) != 1))
        per_tx = [(np.sum(tx == t) - 1) / max(1e-3, (ts[tx == t][-1] - ts[tx == t][0]) / 1000) for t in np.unique(tx)]
        mdb = rd.motion_db(out, act.lead)
        if "empty" in act.name.lower():
            warn = "motion in an 'empty' room" if mdb > 6 else ""
        else:
            warn = "little motion after the cue (outside the beam?)" if act.lead and mdb < 6 else ""
        ok = gaps == 0
        rel = out.relative_to(rd.DATASET).as_posix()
        self.rows.append({
            "file": rel, "session": session, "subject": subject, "position": "", "activity": act.name,  # column kept for older rows
            "label": act.label, "rep": n, "mode": self.mode, "fps_per_channel": f"{min(per_tx):.1f}",
            "channels": 2 * len(per_tx), "seconds": act.seconds, "lead_s": act.lead, "frames": len(seq),
            "seq_gaps": gaps, "motion_db": f"{mdb:.1f}", "ok": "1" if ok else "0",
            "note": "; ".join(x for x in (act.instruction, warn, "" if ok else "frame gaps") if x),
            "recorded_at": datetime.now().isoformat(timespec="seconds"),
        })
        rd.write_manifest(self.rows)
        self.last_file = rel
        self.say(f"saved {rel}  frames={len(seq)} gaps={gaps} motion={mdb:+.1f} dB{'  WARNING: ' + warn if warn else ''}")
        self.set_phase(f"SAVED  {mdb:+.1f} dB" + ("\ncheck the log" if warn or not ok else ""), "warn" if warn or not ok else "saved")
        self.pb.setValue(100)
        self.refresh_activities()

    def closeEvent(self, e):
        self.stop_radar()
        e.accept()


def main():
    app = QtWidgets.QApplication(sys.argv)
    w = Main()
    w.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
