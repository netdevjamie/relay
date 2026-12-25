"""What Relay does when it is told to stop (SIGHUP, SIGTERM) while something
it started is running: a role, or the project's own tests.

What Relay starts is in a session of its own and does not get the signal, so
Relay has to end it first. Inside raised(), the signal arrives as a
RelayStopped exception that the code waiting on the child can act on.
"""

import signal
import threading
from contextlib import contextmanager

RELAY_STOP_SIGNALS = (signal.SIGHUP, signal.SIGTERM)
STOP_IGNORES_SIGNALS = (*RELAY_STOP_SIGNALS, signal.SIGINT)


class RelayStopped(BaseException):
    """Relay got one of RELAY_STOP_SIGNALS while something it started ran."""

    def __init__(self, signal_number: int):
        super().__init__(signal_number)
        self.signal_number = signal_number


def _raise_relay_stopped(signal_number, frame):
    raise RelayStopped(signal_number)


def _on_main_thread() -> bool:
    return threading.current_thread() is threading.main_thread()


@contextmanager
def raised():
    """While the block runs, each of RELAY_STOP_SIGNALS raises RelayStopped,
    and on leaving it the handlers Relay had for STOP_IGNORES_SIGNALS are
    put back. A signal Relay was told to ignore (as under `nohup`) stays
    ignored, as it is for the child. Only the main thread can set a handler;
    elsewhere nothing changes."""
    if not _on_main_thread():
        yield
        return
    previous = {number: signal.getsignal(number) for number in STOP_IGNORES_SIGNALS}
    for number in RELAY_STOP_SIGNALS:
        if previous[number] != signal.SIG_IGN:
            signal.signal(number, _raise_relay_stopped)
    try:
        yield
    finally:
        for number, handler in previous.items():
            signal.signal(number, handler)


def ignore_from_here() -> None:
    """Inside raised(): a signal while the child is being ended cannot leave
    it running. Leaving raised() puts the handlers back."""
    if _on_main_thread():
        for number in STOP_IGNORES_SIGNALS:
            signal.signal(number, signal.SIG_IGN)
