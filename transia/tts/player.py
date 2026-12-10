"""Audio playback. The player never blocks: Qt plays the file on its own threads and reports back with signals."""
from __future__ import annotations

from PySide6.QtCore import QObject, QUrl, Signal


class QtAudioPlayer(QObject):
    """QMediaPlayer wrapper (plays WAV and MP3). Created lazily by the studio, i.e. only when sound is really needed."""
    finished = Signal()
    failed = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._gen = 0
        self._player = None
        self._out = None

    def _ensure(self) -> bool:
        if self._player is not None:
            return True
        try:
            from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
        except ImportError:
            return False
        self._out = QAudioOutput(self)
        self._player = QMediaPlayer(self)
        self._player.setAudioOutput(self._out)
        self._player.mediaStatusChanged.connect(self._status)
        self._player.errorOccurred.connect(self._error)
        return True

    def play(self, path, volume: float) -> None:
        if not self._ensure():
            self.failed.emit("QtMultimedia در این نصب PySide6 در دسترس نیست؛ پخش صدا ممکن نیست.")
            return
        self._gen += 1
        self._out.setVolume(max(0.0, min(1.0, volume)))
        self._player.setSource(QUrl.fromLocalFile(str(path)))
        self._player.play()

    def stop(self) -> None:
        self._gen += 1                                   # events of the media being stopped must not reach the studio
        if self._player is not None:
            self._player.stop()
            self._player.setSource(QUrl())               # releases the file (so a temp file can be deleted on Windows)

    def _status(self, st) -> None:
        from PySide6.QtMultimedia import QMediaPlayer
        if st == QMediaPlayer.MediaStatus.EndOfMedia:
            gen = self._gen
            self._player.setSource(QUrl())
            if gen == self._gen:
                self.finished.emit()

    def _error(self, _err, msg: str) -> None:
        self.failed.emit(msg or "پخش صدا ناموفق بود.")
