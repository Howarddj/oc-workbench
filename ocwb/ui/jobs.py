"""Run slow work on a thread and get the answer back on the window's thread."""
import threading

from PySide6.QtCore import QObject, QTimer


class Job(QObject):
    def __init__(self, parent, work, done, failed, tick=None):
        """work(report) runs on a thread; report(value) reaches tick() on the window's thread."""
        super().__init__(parent)
        self._done, self._failed, self._tick = done, failed, tick
        self._result, self._error, self._reports = None, None, []

        def run():
            try:
                self._result = work(self._reports.append)
            except Exception as error:
                self._error = error

        self._thread = threading.Thread(target=run, daemon=True)
        self._timer = QTimer(self)
        self._timer.setInterval(80)
        self._timer.timeout.connect(self._poll)
        self._thread.start()
        self._timer.start()

    def _poll(self):
        alive = self._thread.is_alive()
        reports, self._reports[:] = list(self._reports), []
        if self._tick:
            for value in reports:
                self._tick(value)
        if alive:
            return
        self._timer.stop()
        if self._error:
            self._failed(self._error)
        else:
            self._done(self._result)
        self.deleteLater()
