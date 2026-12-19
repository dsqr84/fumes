"""The "Check for updates" window: check, offer, download, hand over to the new copy (update.py)."""

import sys
import threading

from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtWidgets import QDialog, QHBoxLayout, QLabel, QProgressBar, QPushButton, QVBoxLayout

from . import __version__, fonts, update
from .settings import DARK, LIGHT, Worker, button_css

HANDOVER_MS = 90_000      # still running this long after the new copy started: it failed


class UpdateWindow(QDialog):
    progress = pyqtSignal(int)

    def __init__(self, theme="dark", opener=None, http=None, target=None, checker=None, preparer=None, starter=None):
        super().__init__()
        self._open, self._http = opener, http
        self.target = target if target is not None else update.install_dir()
        self._check, self._prepare = checker or update.check, preparer or update.prepare
        self._start = starter or update.launch
        self.release, self.state = None, ""
        self._cancel = threading.Event()
        c = DARK if theme == "dark" else LIGHT
        self.setWindowTitle("Fumes update")
        self.setMinimumWidth(420)
        fonts.apply(self)
        self.setStyleSheet(f"""
        QDialog, QLabel {{ background: {c['bg']}; color: {c['ink']}; font-size: 13px; }}
        QLabel#title {{ font-size: 16px; font-weight: 600; }}
        {button_css(c)}
        QProgressBar {{ background: {c['panel']}; border: 1px solid {c['line']}; border-radius: 4px;
                       max-height: 8px; }}
        QProgressBar::chunk {{ background: {c['accent']}; border-radius: 3px; }}
        """)
        self.title, self.text = QLabel(objectName="title"), QLabel()
        for label in (self.title, self.text):
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setWordWrap(True)
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.progress.connect(self.bar.setValue)
        self.notes, self.go, self.dismiss = QPushButton("See the release"), QPushButton(), QPushButton("Close")
        self.notes.clicked.connect(self._see_release)
        self.go.clicked.connect(self._go)
        self.dismiss.clicked.connect(self.reject)
        row = QHBoxLayout()
        row.addWidget(self.notes)
        row.addStretch(1)
        row.addWidget(self.dismiss)
        row.addWidget(self.go)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 20, 22, 18)
        lay.setSpacing(12)
        for w in (self.title, self.text, self.bar):
            lay.addWidget(w)
        lay.addLayout(row)

    def _show(self, state, title, text="", go="", notes=False, dismiss="Close"):
        self.state = state
        self.title.setText(title)
        self.text.setText(text)
        self.text.setVisible(bool(text))
        self.bar.setVisible(state in ("checking", "downloading", "restarting"))
        self.bar.setRange(0, 100 if state == "downloading" else 0)      # 0, 0: busy
        self.go.setText(go)
        self.go.setVisible(bool(go))
        self.go.setDefault(bool(go))
        self.notes.setVisible(notes)
        self.dismiss.setText(dismiss)
        self.dismiss.setVisible(state != "restarting")

    def _failed(self, text):
        self._show("failed", "The update did not work", f"{text}\n\nYou still have version {__version__}.",
                   go="Try again", notes=True)

    def _see_release(self):
        if self._open:
            self._open(self.release.page if self.release else update.RELEASES)

    def install_failed(self):
        """Shown by the old copy, started again because the new one could not be put in place."""
        self._failed("The new version could not be put in place. Another program may be using the Fumes folder: "
                     "close any fumes-cli windows first.")

    # ---- check ------------------------------------------------------------
    def check(self):
        if self.state in ("checking", "downloading", "restarting"):
            return
        self.release = None
        self._show("checking", "Checking for updates...")
        self._run(lambda: self._check(self._http), self._checked)

    def _checked(self, result):
        kind, value = result
        if kind == "err":
            return self._failed(self._reason(value))
        if value is None:
            return self._show("current", "Fumes is up to date", f"You have version {__version__}.")
        self.release = value
        can = self.target is not None
        text = f"You have version {__version__}. The download is {value.size / 1e6:.0f} MB."
        then = ("Fumes will restart. Your keys, balances and settings stay as they are." if can else
                "This copy cannot replace itself. If it runs from source, use git pull.")
        self._show("available", f"Version {value.version} is available", f"{text}\n\n{then}",
                   go="Install and restart" if can else "", notes=True, dismiss="Not now" if can else "Close")
        return None

    # ---- install ----------------------------------------------------------
    def _go(self):
        if self.state == "failed":
            self.check()
        elif self.state == "available":      # the button shows only with a release and a target
            self._cancel = cancel = threading.Event()
            release, target = self.release, self.target
            self._show("downloading", f"Downloading version {release.version}...", dismiss="Cancel")
            self._run(lambda: self._prepare(release, target, self.progress.emit, cancel.is_set),
                      lambda result: None if cancel.is_set() else self._prepared(result))

    def _prepared(self, result):
        kind, value = result
        if kind == "err":
            return self._failed(self._reason(value))
        self._show("restarting", "Installing and restarting...")
        if not self._start(value, update.FINISH, sys.argv[1:]):
            return self._failed("The new version could not be started.")
        QTimer.singleShot(HANDOVER_MS, self._still_here)  # the new copy asks this one to quit
        return None

    def _still_here(self):
        if self.state == "restarting":
            self.install_failed()

    # ---- plumbing ---------------------------------------------------------
    def _run(self, fn, done):
        self.worker = Worker(fn)
        self.worker.finished_with.connect(done)
        self.worker.start()

    @staticmethod
    def _reason(e):
        return str(e) if isinstance(e, update.UpdateError) else f"Something went wrong ({type(e).__name__})."

    def reject(self):
        """Every way out ends here: the button, Esc, and the X (QDialog.closeEvent calls it). Never call close()
        from it: Qt would take the window as refusing to close."""
        if self.state == "restarting":
            return
        if self.state == "downloading":
            self._cancel.set()
            self.state = "cancelled"
        super().reject()
