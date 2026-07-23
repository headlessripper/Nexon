# Nexon.py
import os
import sys
import subprocess
import shutil
import json
import urllib.request
from pathlib import Path

from PySide6.QtCore import (
    Qt,
    QPoint,
    QCoreApplication,
    QPropertyAnimation,
    QParallelAnimationGroup,
    QTimer,
    Signal,
    QObject,
    QEasingCurve,
    QThread,
    QUrl,
)
from PySide6.QtGui import (
    QPainter,
    QPen,
    QColor,
    QFont,
    QConicalGradient,
    QMouseEvent,
    QIcon,
    QDesktopServices,
)
from PySide6.QtWidgets import (
    QApplication,
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QTextEdit,
    QLabel,
    QPushButton,
)

from Guard.Config_Helper import load_config, save_config

# -------------------------------------------------------------------
# Base paths / config
# -------------------------------------------------------------------
FROZEN_EXE = getattr(sys, "frozen", False)
SCRIPT_PATH = Path(sys.executable) if FROZEN_EXE else Path(__file__).resolve()
LAUNCHER_DIR = SCRIPT_PATH.parent.resolve()

cfg = load_config()

APP_NAME = cfg["app_name"]["name"]
CURRENT_VERSION = cfg["version"]["app_version"]
GITHUB_RELEASES_URL = cfg["update_url"]["url"]
GITHUB_API_LATEST_RELEASE = cfg["github_api_endpoint"]["url"]

mode = cfg["guard_console_flags"]["mode"]
if mode == "new_console":
    GUARD_CONSOLE_FLAGS = subprocess.CREATE_NEW_CONSOLE
elif mode == "hidden":
    GUARD_CONSOLE_FLAGS = subprocess.CREATE_NO_WINDOW
else:
    GUARD_CONSOLE_FLAGS = 0

RETRY_ENV_FLAG = cfg["retry_flags"]["env"]

USER_PROFILE = Path(os.environ.get("USERPROFILE", str(Path.home())))
NEXON_TORRENT_DIR = USER_PROFILE / f"{APP_NAME}Torrent"

ENTRY_POINT = cfg["entry_flag"]["env"]
SYSTEM_ICO = cfg["icons"]["system_icon"]
REQUIREMENTS_FILE_NAME = cfg["require_flags"]["env"]

REQUIREMENTS_PATH = str(NEXON_TORRENT_DIR / REQUIREMENTS_FILE_NAME)
LAUNCH_SCRIPT_PATH = str(NEXON_TORRENT_DIR / ENTRY_POINT)
system_ico = str(NEXON_TORRENT_DIR / SYSTEM_ICO)


# -------------------------------------------------------------------
# Install path lock
# -------------------------------------------------------------------
def ensure_install_path_locked() -> tuple[bool, str]:
    """
    On first run: store current launcher dir in config["install_path"].
    On later runs: compare stored vs current; if mismatch, block.
    """
    cfg_local = load_config()
    stored = cfg_local.get("install_path")
    current = str(LAUNCHER_DIR)

    if not stored:
        cfg_local["install_path"] = current
        save_config(cfg_local)
        return True, ""

    if os.name == "nt":
        match = stored.lower() == current.lower()
    else:
        match = stored == current

    if not match:
        msg = (
            f"[ERROR] {APP_NAME} appears to have been moved.\n"
            f"Stored path: {stored}\n"
            f"Current path: {current}\n"
            f"Please reinstall or move the application back to its original location."
        )
        return False, msg

    return True, ""


# -------------------------------------------------------------------
# Helpers
# -------------------------------------------------------------------
def find_global_python() -> list[str]:
    import shutil as _shutil

    py_launcher = _shutil.which("py")
    if py_launcher:
        return [py_launcher, "-3"]

    python_exe = _shutil.which("python")
    if python_exe:
        return [python_exe]

    raise RuntimeError("No global Python interpreter (py or python.exe) found on PATH")


class CircularProgress(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.value = 0
        self._animation_value = 0
        self.setFixedSize(120, 120)

        self.timer = QTimer(self)
        self.timer.timeout.connect(self.update_animation)
        self.timer.start(15)

    def setValue(self, value: int):
        self.value = max(0, min(100, int(value)))

    def update_animation(self):
        if self._animation_value < self.value:
            self._animation_value += 1
            self.update()
        elif self._animation_value > self.value:
            self._animation_value -= 1
            self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        rect = self.rect().adjusted(10, 10, -10, -10)

        pen_bg = QPen(QColor(25, 25, 35), 10)
        pen_bg.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen_bg)
        painter.drawEllipse(rect)

        gradient = QConicalGradient()
        gradient.setCenter(rect.center())
        gradient.setAngle(-90)
        gradient.setColorAt(0.0, QColor(129, 161, 193))
        gradient.setColorAt(0.5, QColor(56, 189, 248))
        gradient.setColorAt(1.0, QColor(129, 161, 193))

        pen_fg = QPen()
        pen_fg.setBrush(gradient)
        pen_fg.setWidth(10)
        pen_fg.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen_fg)

        angle = int(360 * (self._animation_value / 100.0))
        painter.drawArc(rect, -90 * 16, -angle * 16)

        painter.setPen(QColor(204, 214, 224))
        painter.setFont(QFont("Segoe UI", 14, QFont.Weight.Bold))
        painter.drawText(
            self.rect(), Qt.AlignmentFlag.AlignCenter, f"{self._animation_value}%"
        )

        painter.end()


class WorkerSignals(QObject):
    log = Signal(str)
    progress = Signal(int)
    done = Signal(bool)


# -------------------------------------------------------------------
# Dependency helpers
# -------------------------------------------------------------------
def _read_requirements_file() -> list[str]:
    path = Path(REQUIREMENTS_PATH)
    if not path.exists():
        return []

    raw = path.read_bytes()
    text: str
    if raw.startswith(b"\xff\xfe") or raw.startswith(b"\xfe\xff"):
        try:
            text = raw.decode("utf-16")
        except UnicodeDecodeError:
            text = raw.decode("utf-16", errors="ignore")
    else:
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            text = raw.decode("cp1252", errors="ignore")

    lines = text.splitlines()
    reqs: list[str] = []
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#") or line.startswith(("--", "-r ")):
            continue
        reqs.append(line)
    return reqs


def get_missing_requirements_pkg_resources(venv_dir: Path) -> list[str]:
    reqs = _read_requirements_file()
    if not reqs:
        return []

    python_exe = venv_dir / "Scripts" / "python.exe"
    if not python_exe.exists():
        return reqs

    script = r"""
import sys, json
try:
    import pkg_resources
except ImportError:
    print("__NO_PKG_RESOURCES__", flush=True)
    sys.exit(0)

data = sys.stdin.read()
try:
    requested = json.loads(data)
except Exception:
    print("__BAD_JSON__", flush=True)
    sys.exit(0)

missing = []
for spec in requested:
    try:
        pkg_resources.require([spec])
    except Exception:
        missing.append(spec)

if missing:
    print("__MISSING_START__", flush=True)
    for m in missing:
        print(m, flush=True)
    print("__MISSING_END__", flush=True)
"""

    creationflags = 0
    if os.name == "nt":
        creationflags = subprocess.CREATE_NO_WINDOW

    proc = subprocess.Popen(
        [str(python_exe), "-c", script],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        creationflags=creationflags,
    )
    out, err = proc.communicate(json.dumps(reqs))
    if proc.returncode != 0:
        print("pkg_resources check failed:", err, file=sys.stderr)
        return reqs

    if "__NO_PKG_RESOURCES__" in out or "__BAD_JSON__" in out:
        return reqs

    missing: list[str] = []
    collecting = False
    for line in out.splitlines():
        line = line.strip()
        if line == "__MISSING_START__":
            collecting = True
            continue
        if line == "__MISSING_END__":
            collecting = False
            continue
        if collecting:
            missing.append(line)

    return missing


def run_hidden_pip_install(python_exe: Path, args: list[str], tag: str, log_cb):
    creationflags = 0
    if os.name == "nt":
        creationflags = subprocess.CREATE_NO_WINDOW

    cmd = [str(python_exe), "-m", "pip"] + args
    log_cb(f"[CMD:{tag}] {' '.join(cmd)}")

    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        creationflags=creationflags,
    )
    for line in proc.stdout or []:
        log_cb(f"[{tag}] {line.rstrip()}")
    proc.wait()
    if proc.returncode != 0:
        log_cb(f"[ERROR:{tag}] exited with code {proc.returncode}")
        raise RuntimeError(f"{tag} failed with code {proc.returncode}")


# -------------------------------------------------------------------
# Setup worker / window
# -------------------------------------------------------------------
class SetupWorker(QObject):
    finished = Signal(bool, str)

    def __init__(self, venv_dir: Path, initial_setup: bool, missing_reqs: list[str]):
        super().__init__()
        self.venv_dir = venv_dir
        self.initial_setup = initial_setup
        self.missing_reqs = missing_reqs
        self.signals = WorkerSignals()

    def run(self):
        try:
            if self.initial_setup:
                self.signals.progress.emit(5)
                self.signals.log.emit(f"[INFO] Creating venv at {self.venv_dir}")
                base_cmd = find_global_python()
                self.run_subprocess(base_cmd + ["-m", "venv", str(self.venv_dir)], "venv")
                self.signals.progress.emit(20)

            python_exe = self.venv_dir / "Scripts" / "python.exe"
            if not python_exe.exists():
                msg = "[ERROR] venv python.exe not found."
                self.signals.log.emit(msg)
                self.signals.done.emit(False)
                self.finished.emit(False, msg)
                return

            if self.initial_setup:
                self.signals.log.emit(
                    f"[INFO] Installing requirements from {REQUIREMENTS_PATH}"
                )
                self.signals.progress.emit(30)
                run_hidden_pip_install(
                    python_exe,
                    ["install", "--upgrade", "pip"],
                    "pip-upgrade",
                    self.signals.log.emit,
                )
                self.signals.progress.emit(40)
                run_hidden_pip_install(
                    python_exe,
                    ["install", "-r", REQUIREMENTS_PATH],
                    "pip-install",
                    self.signals.log.emit,
                )
                self.signals.progress.emit(65)
                self.signals.log.emit(
                    "[INFO] Installing CUDA torch stack (cu121 extra index)."
                )
                run_hidden_pip_install(
                    python_exe,
                    [
                        "install",
                        "torch",
                        "torchvision",
                        "torchaudio",
                        "--index-url",
                        "https://download.pytorch.org/whl/cu121",
                    ],
                    "pip-torch-cuda",
                    self.signals.log.emit,
                )
                self.signals.progress.emit(80)
                self.signals.log.emit(
                    "[INFO] Installing llama-cpp-python 0.3.4 with CUDA (cu121)."
                )
                run_hidden_pip_install(
                    python_exe,
                    [
                        "install",
                        "llama-cpp-python==0.3.4",
                        "--extra-index-url",
                        "https://abetlen.github.io/llama-cpp-python/whl/cu121",
                    ],
                    "pip-llama-cuda",
                    self.signals.log.emit,
                )
                self.signals.progress.emit(90)
            else:
                if self.missing_reqs:
                    self.signals.log.emit(
                        f"[INFO] Installing missing requirements: {self.missing_reqs}"
                    )
                    self.signals.progress.emit(30)
                    run_hidden_pip_install(
                        python_exe,
                        ["install"] + self.missing_reqs,
                        "pip-incremental",
                        self.signals.log.emit,
                    )
                    self.signals.progress.emit(90)
                else:
                    self.signals.log.emit(
                        f"[INFO] Existing .{APP_NAME} venv; all requirements satisfied."
                    )
                    self.signals.progress.emit(60)

            self.signals.log.emit(
                f"[INFO] Launching guard: {LAUNCH_SCRIPT_PATH} in console"
            )
            self.signals.progress.emit(95)
            ok, msg = launch_guard_in_console(self.venv_dir)
            self.signals.log.emit(msg)
            if not ok:
                self.signals.done.emit(False)
                self.finished.emit(False, msg)
                return

            self.signals.progress.emit(100)
            self.signals.done.emit(True)
            self.finished.emit(True, "Environment ready; guard launched.")
        except Exception as e:
            msg = f"[FATAL] {e}"
            self.signals.log.emit(msg)
            self.signals.done.emit(False)
            self.finished.emit(False, msg)

    def run_subprocess(self, cmd, tag: str, forward_stdout: bool = True):
        self.signals.log.emit(f"[CMD:{tag}] {' '.join(cmd)}")
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        for line in proc.stdout or []:
            if forward_stdout:
                self.signals.log.emit(f"[{tag}] {line.rstrip()}")
        proc.wait()
        if proc.returncode != 0:
            self.signals.log.emit(
                f"[ERROR:{tag}] exited with code {proc.returncode}"
            )
            raise RuntimeError(f"{tag} failed with code {proc.returncode}")


class NexonSetupWindow(QWidget):
    def __init__(self, venv_dir: Path, initial_setup: bool, missing_reqs: list[str]):
        super().__init__()
        self.venv_dir = venv_dir
        self.initial_setup = initial_setup
        self.missing_reqs = missing_reqs

        self.setWindowFlags(Qt.FramelessWindowHint | Qt.Window)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setFixedSize(540, 360)

        self._dragging = False
        self._drag_offset = QPoint()
        self._appear_anim_group: QParallelAnimationGroup | None = None

        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(6, 6, 6, 6)
        root_layout.setSpacing(0)

        container = QWidget(self)
        container.setObjectName("container")
        container_layout = QVBoxLayout(container)
        container_layout.setContentsMargins(0, 0, 0, 0)
        container_layout.setSpacing(0)

        self.setStyleSheet(
            """
            QWidget#container {
                background-color: #000000;
                border-radius: 14px;
            }
            QLabel, QTextEdit {
                color: #D8DEE9;
                font-family: "Segoe UI", sans-serif;
            }
            QTextEdit {
                border: none;
                background-color: #000000;
            }
            QPushButton#closeButton {
                border: none;
                background: transparent.
            }
            QPushButton#closeButton:hover {
                background-color: #1E1E1E;
                border-radius: 14px;
            }
            """
        )

        title_bar = QWidget()
        title_bar.setFixedHeight(44)
        title_layout = QHBoxLayout(title_bar)
        title_layout.setContentsMargins(12, 0, 12, 0)
        title_layout.setSpacing(8)

        self.icon_label = QLabel()
        self.icon_label.setFixedSize(26, 26)
        self.icon_label.setAlignment(Qt.AlignCenter)
        if system_ico:
            icon = QIcon(system_ico)
            self.icon_label.setPixmap(icon.pixmap(26, 26))
        else:
            self.icon_label.setText("⚙")

        if initial_setup:
            title_text = f"Setting up {APP_NAME} environment..."
            hint_text = "First run – installing dependencies"
        else:
            title_text = f"Updating {APP_NAME} environment..."
            hint_text = "Installing new dependencies"

        self.title_label = QLabel(title_text)
        self.title_label.setFont(QFont("Segoe UI", 11))
        title_layout.addWidget(self.icon_label)
        title_layout.addSpacing(4)
        title_layout.addWidget(self.title_label)
        title_layout.addStretch()

        self.hint_label = QLabel(hint_text)
        self.hint_label.setStyleSheet("color: #616E88; font-size: 10px;")
        title_layout.addWidget(self.hint_label)

        close_btn = QPushButton("✕")
        close_btn.setObjectName("closeButton")
        close_btn.setFixedSize(26, 26)
        close_btn.setCursor(Qt.PointingHandCursor)
        close_btn.clicked.connect(self.close)
        title_layout.addSpacing(6)
        title_layout.addWidget(close_btn)

        content = QWidget()
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(16, 8, 16, 12)
        content_layout.setSpacing(8)

        mid_layout = QHBoxLayout()
        mid_layout.setSpacing(16)

        self.progress = CircularProgress()
        mid_layout.addWidget(self.progress)

        right_layout = QVBoxLayout()
        self.status_label = QLabel("Initializing...")
        self.status_label.setStyleSheet("font-size: 13px;")
        right_layout.addWidget(self.status_label)

        self.sub_label = QLabel("")
        self.sub_label.setStyleSheet("color: #616E88; font-size: 11px;")
        right_layout.addWidget(self.sub_label)
        right_layout.addStretch()
        mid_layout.addLayout(right_layout)

        content_layout.addLayout(mid_layout)

        self.log_view = QTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setStyleSheet(
            """
            QTextEdit {
                background-color: #000000;
                border-radius: 10px;
                padding: 8px;
                font-family: Consolas, monospace;
                font-size: 11px;
            }
            """
        )
        content_layout.addWidget(self.log_view, stretch=1)

        container_layout.addWidget(title_bar)
        container_layout.addWidget(content)
        root_layout.addWidget(container)

        self._title_bar = title_bar

        self.setWindowOpacity(0.0)
        self._start_appear_anim()

        self.thread = QThread(self)
        self.worker = SetupWorker(self.venv_dir, self.initial_setup, self.missing_reqs)
        self.worker.moveToThread(self.thread)
        self.worker.signals.log.connect(self.append_log)
        self.worker.signals.progress.connect(self.progress.setValue)
        self.worker.signals.done.connect(self.on_done)
        self.worker.finished.connect(self.on_worker_finished)

        self.thread.started.connect(self.worker.run)
        self.thread.start()

    def _start_appear_anim(self):
        geom = self.geometry()
        start_pos = geom.topLeft() + QPoint(0, 40)
        end_pos = geom.topLeft()
        pos_anim = QPropertyAnimation(self, b"pos")
        pos_anim.setDuration(420)
        pos_anim.setStartValue(start_pos)
        pos_anim.setEndValue(end_pos)
        pos_anim.setEasingCurve(QEasingCurve.OutBack)

        opacity_anim = QPropertyAnimation(self, b"windowOpacity")
        opacity_anim.setDuration(380)
        opacity_anim.setStartValue(0.0)
        opacity_anim.setEndValue(1.0)
        opacity_anim.setEasingCurve(QEasingCurve.OutCubic)

        group = QParallelAnimationGroup(self)
        group.addAnimation(pos_anim)
        group.addAnimation(opacity_anim)
        self._appear_anim_group = group
        group.start()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), Qt.GlobalColor.transparent)
        painter.end()

    def mousePressEvent(self, event: QMouseEvent):
        if event.button() == Qt.LeftButton:
            if self._title_bar.geometry().contains(event.position().toPoint()):
                self._dragging = True
                self._drag_offset = (
                    event.globalPosition().toPoint()
                    - self.frameGeometry().topLeft()
                )
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent):
        if self._dragging and (event.buttons() & Qt.LeftButton):
            new_pos = event.globalPosition().toPoint() - self._drag_offset
            self.move(new_pos)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent):
        if event.button() == Qt.LeftButton:
            self._dragging = False
        super().mouseReleaseEvent(event)

    def append_log(self, text: str):
        self.log_view.append(text)

    def set_status(self, main: str, sub: str = ""):
        self.status_label.setText(main)
        self.sub_label.setText(sub)

    def on_done(self, ok: bool):
        if ok:
            self.set_status("Done", "Environment ready. Guard is running.")
            self.progress.setValue(100)
        else:
            self.set_status("Error", "Check the logs above for details.")

    def on_worker_finished(self, ok: bool, msg: str):
        self.thread.quit()
        self.thread.wait()
        if ok:
            QCoreApplication.quit()


# -------------------------------------------------------------------
# Retry / error / update UI
# -------------------------------------------------------------------
class RetryWorker(QObject):
    finished = Signal()

    def run(self):
        user_profile = Path(os.environ.get("USERPROFILE", str(Path.home())))
        venv_dir = user_profile / f".{APP_NAME}"
        try:
            if venv_dir.exists():
                shutil.rmtree(venv_dir)
        except Exception:
            pass

        env = os.environ.copy()
        env[RETRY_ENV_FLAG] = "1"

        exe = sys.executable
        script = os.path.abspath(sys.argv[0])
        try:
            subprocess.Popen([exe, script], env=env)
        finally:
            self.finished.emit()


class ErrorConsoleWindow(QWidget):
    def __init__(self, logs: str):
        super().__init__()
        self.logs = logs

        self.setWindowFlags(Qt.FramelessWindowHint | Qt.Window)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setFixedSize(520, 360)

        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(6, 6, 6, 6)
        root_layout.setSpacing(0)

        container = QWidget(self)
        container.setObjectName("container")
        container_layout = QVBoxLayout(container)
        container_layout.setContentsMargins(0, 0, 0, 0)
        container_layout.setSpacing(0)

        self.setStyleSheet(
            """
            QWidget#container {
                background-color: #000000;
                border-radius: 14px;
            }
            QLabel, QTextEdit {
                color: #D8DEE9;
                font-family: "Segoe UI", sans-serif;
            }
            QTextEdit {
                border: none;
                background-color: #000000;
            }
            QPushButton#closeButton {
                border: none;
                background: transparent;
            }
            QPushButton#closeButton:hover {
                background-color: #1E1E1E;
                border-radius: 14px;
            }
            QPushButton#actionButton {
                border-radius: 10px;
                padding: 6px 10px;
                background-color: #1E1E1E;
                color: #D8DEE9;
            }
            QPushButton#actionButton:hover {
                background-color: #2E2E2E;
            }
            """
        )

        title_bar = QWidget()
        title_bar.setFixedHeight(40)
        title_layout = QHBoxLayout(title_bar)
        title_layout.setContentsMargins(12, 0, 12, 0)
        title_layout.setSpacing(8)

        icon_label = QLabel()
        icon_label.setFixedSize(26, 26)
        icon_label.setAlignment(Qt.AlignCenter)
        if system_ico:
            icon = QIcon(system_ico)
            icon_label.setPixmap(icon.pixmap(26, 26))
        else:
            icon_label.setText("⚠")

        title_label = QLabel(f"{APP_NAME} Launcher Error")
        title_label.setFont(QFont("Segoe UI", 11, QFont.Weight.Bold))

        title_layout.addWidget(icon_label)
        title_layout.addSpacing(4)
        title_layout.addWidget(title_label)
        title_layout.addStretch()

        edit_btn = QPushButton("Edit requirements")
        edit_btn.setObjectName("actionButton")
        edit_btn.setCursor(Qt.PointingHandCursor)
        edit_btn.clicked.connect(self.open_requirements)
        title_layout.addWidget(edit_btn)

        retry_btn = QPushButton("Retry setup")
        retry_btn.setObjectName("actionButton")
        retry_btn.setCursor(Qt.PointingHandCursor)
        retry_btn.clicked.connect(self.retry_setup)
        title_layout.addWidget(retry_btn)

        close_btn = QPushButton("✕")
        close_btn.setObjectName("closeButton")
        close_btn.setFixedSize(24, 24)
        close_btn.setCursor(Qt.PointingHandCursor)
        close_btn.clicked.connect(self.close)
        title_layout.addWidget(close_btn)

        console = QTextEdit()
        console.setReadOnly(True)
        console.setPlainText(logs)
        console.setStyleSheet(
            """
            QTextEdit {
                background-color: #000000;
                border-radius: 10px;
                padding: 8px;
                font-family: Consolas, monospace;
                font-size: 11px;
            }
            """
        )

        container_layout.addWidget(title_bar)
        container_layout.addWidget(console)
        root_layout.addWidget(container)

        self.retry_thread: QThread | None = None
        self.retry_worker: RetryWorker | None = None

    def open_requirements(self):
        if os.path.exists(REQUIREMENTS_PATH):
            try:
                subprocess.Popen(["notepad.exe", REQUIREMENTS_PATH])
            except Exception:
                pass

    def retry_setup(self):
        if self.retry_thread is not None:
            return
        self.retry_thread = QThread(self)
        self.retry_worker = RetryWorker()
        self.retry_worker.moveToThread(self.retry_thread)
        self.retry_thread.started.connect(self.retry_worker.run)
        self.retry_worker.finished.connect(self.on_retry_finished)
        self.retry_thread.start()

    def on_retry_finished(self):
        if self.retry_thread:
            self.retry_thread.quit()
            self.retry_thread.wait()
        QCoreApplication.quit()


class UpdateWindow(QWidget):
    def __init__(self, latest_version: str, latest_tag: str, release_url: str):
        super().__init__()
        self.latest_version = latest_version
        self.latest_tag = latest_tag
        self.release_url = release_url or GITHUB_RELEASES_URL

        self.setWindowFlags(Qt.FramelessWindowHint | Qt.Window)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setFixedSize(520, 260)

        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(6, 6, 6, 6)
        root_layout.setSpacing(0)

        container = QWidget(self)
        container.setObjectName("container")
        container_layout = QVBoxLayout(container)
        container_layout.setContentsMargins(0, 0, 0, 0)
        container_layout.setSpacing(0)

        self.setStyleSheet(
            """
            QWidget#container {
                background-color: #000000;
                border-radius: 14px;
            }
            QLabel, QTextEdit {
                color: #D8DEE9;
                font-family: "Segoe UI", sans-serif;
            }
            QPushButton#closeButton {
                border: none;
                background: transparent;
            }
            QPushButton#closeButton:hover {
                background-color: #1E1E1E;
                border-radius: 14px;
            }
            QPushButton#actionButton {
                border-radius: 10px;
                padding: 6px 10px;
                background-color: #1E1E1E;
                color: #D8DEE9;
            }
            QPushButton#actionButton:hover {
                background-color: #2E2E2E;
            }
            """
        )

        title_bar = QWidget()
        title_bar.setFixedHeight(40)
        title_layout = QHBoxLayout(title_bar)
        title_layout.setContentsMargins(12, 0, 12, 0)
        title_layout.setSpacing(8)

        icon_label = QLabel()
        icon_label.setFixedSize(26, 26)
        icon_label.setAlignment(Qt.AlignCenter)
        if system_ico:
            icon = QIcon(system_ico)
            icon_label.setPixmap(icon.pixmap(26, 26))
        else:
            icon_label.setText("⬆")

        title_label = QLabel(f"New {APP_NAME} version available")
        title_label.setFont(QFont("Segoe UI", 11, QFont.Weight.Bold))

        title_layout.addWidget(icon_label)
        title_layout.addSpacing(4)
        title_layout.addWidget(title_label)
        title_layout.addStretch()

        close_btn = QPushButton("✕")
        close_btn.setObjectName("closeButton")
        close_btn.setFixedSize(24, 24)
        close_btn.setCursor(Qt.PointingHandCursor)
        close_btn.clicked.connect(self.close)
        title_layout.addWidget(close_btn)

        body = QWidget()
        body_layout = QVBoxLayout(body)
        body_layout.setContentsMargins(16, 8, 16, 12)
        body_layout.setSpacing(8)

        info_label = QLabel(
            f"Local version: {CURRENT_VERSION}\n"
            f"Latest version: {latest_version or latest_tag}"
        )
        info_label.setStyleSheet("font-size: 12px;")
        body_layout.addWidget(info_label)

        link_label = QLabel(
            f"Release page: <a href='{self.release_url}'>{self.release_url}</a>"
        )
        link_label.setOpenExternalLinks(True)
        link_label.setStyleSheet("color: #60A5FA; font-size: 11px;")
        body_layout.addWidget(link_label)

        hint = QLabel(
            f"A newer version of {APP_NAME} is available.\n"
            "Please download/update before launching the Guard."
        )
        hint.setStyleSheet("color: #9CA3AF; font-size: 11px;")
        hint.setWordWrap(True)
        body_layout.addWidget(hint)

        body_layout.addStretch()

        button_row = QHBoxLayout()
        button_row.addStretch()

        open_btn = QPushButton("Open releases page")
        open_btn.setObjectName("actionButton")
        open_btn.setCursor(Qt.PointingHandCursor)
        open_btn.clicked.connect(self._open_releases)
        button_row.addWidget(open_btn)

        close_btn2 = QPushButton("Close")
        close_btn2.setObjectName("actionButton")
        close_btn2.setCursor(Qt.PointingHandCursor)
        close_btn2.clicked.connect(self.close)
        button_row.addWidget(close_btn2)

        body_layout.addLayout(button_row)

        container_layout.addWidget(title_bar)
        container_layout.addWidget(body)
        root_layout.addWidget(container)

    def _open_releases(self):
        QDesktopServices.openUrl(QUrl(self.release_url))


# -------------------------------------------------------------------
# Launch / update logic
# -------------------------------------------------------------------
def launch_guard_in_console(venv_dir: Path) -> tuple[bool, str]:
    python_exe = venv_dir / "Scripts" / "python.exe"
    if not python_exe.exists():
        return False, f"[ERROR] venv python.exe not found at {python_exe}"

    cmd = [str(python_exe), LAUNCH_SCRIPT_PATH]

    try:
        if os.name == "nt":
            subprocess.Popen(cmd, creationflags=GUARD_CONSOLE_FLAGS)
        else:
            subprocess.Popen(cmd)
        return True, "[INFO] Guard launched in separate console."
    except Exception as e:
        return False, f"[EXCEPTION] {e}"


def parse_version(v: str) -> tuple:
    v = v.strip()
    if v.startswith("v"):
        v = v[1:]
    parts = []
    for p in v.split("."):
        try:
            parts.append(int(p))
        except ValueError:
            parts.append(0)
    return tuple(parts)


def check_for_update() -> tuple[bool, str, str, str]:
    try:
        req = urllib.request.Request(
            GITHUB_API_LATEST_RELEASE,
            headers={"User-Agent": f"{APP_NAME}Launcher"},
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            data = json.loads(resp.read().decode("utf-8"))

        tag_name = data.get("tag_name") or ""
        name = data.get("name") or tag_name
        html_url = data.get("html_url") or GITHUB_RELEASES_URL

        latest = tag_name or name
        if not latest:
            return False, "", "", ""

        if parse_version(latest) > parse_version(CURRENT_VERSION):
            return True, name, tag_name, html_url
        return False, name, tag_name, html_url
    except Exception as e:
        print("Update check failed:", e, file=sys.stderr)
        return False, "", "", ""


# -------------------------------------------------------------------
# Main
# -------------------------------------------------------------------
def main():
    if os.environ.get(RETRY_ENV_FLAG) == "1":
        os.environ.pop(RETRY_ENV_FLAG, None)

    QCoreApplication.setApplicationName(f"{APP_NAME}")
    app = QApplication(sys.argv)

    # Path lock check at very start
    ok_path, msg = ensure_install_path_locked()
    if not ok_path:
        err_win = ErrorConsoleWindow(msg)
        err_win.show()
        sys.exit(app.exec())

    user_profile = Path(os.environ.get("USERPROFILE", str(Path.home())))
    venv_dir = user_profile / f".{APP_NAME}"
    venv_exists = venv_dir.exists()

    update_available, latest_name, latest_tag, release_url = check_for_update()
    if update_available:
        win = UpdateWindow(latest_name, latest_tag, release_url)
        win.show()
        sys.exit(app.exec())

    if not venv_exists:
        win = NexonSetupWindow(venv_dir, initial_setup=True, missing_reqs=[])
        win.show()
        sys.exit(app.exec())
    else:
        missing = get_missing_requirements_pkg_resources(venv_dir)
        if missing:
            win = NexonSetupWindow(venv_dir, initial_setup=False, missing_reqs=missing)
            win.show()
            sys.exit(app.exec())
        else:
            ok, msg = launch_guard_in_console(venv_dir)
            if not ok:
                err_win = ErrorConsoleWindow(msg)
                err_win.show()
                sys.exit(app.exec())
            return


if __name__ == "__main__":
    main()
