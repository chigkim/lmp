import os
import signal
import subprocess
import sys

import pytest

from lmp import daemon


@pytest.mark.skipif(not hasattr(os, "waitid"), reason="requires Unix child process status")
def test_stopping_our_own_child_does_not_send_sigkill_after_it_exits(monkeypatch):
    signals = []
    killpg = os.killpg

    def sent(pid, sig):
        signals.append(sig)
        killpg(pid, sig)

    monkeypatch.setattr(os, "killpg", sent)
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], start_new_session=True)
    try:
        assert daemon.alive(child.pid)
        daemon.kill(child.pid)
        assert not daemon.alive(child.pid)
        assert signals == [signal.SIGTERM]
        assert child.wait(timeout=1) == -signal.SIGTERM
    finally:
        if child.poll() is None:
            child.kill()
            child.wait(timeout=1)


@pytest.mark.skipif(daemon.WINDOWS, reason="requires Unix process groups")
@pytest.mark.parametrize("alive", [False, True])
def test_a_group_signal_permission_error_is_only_ignored_if_the_process_exited(monkeypatch, alive):
    def denied(pid, sig):
        raise PermissionError

    monkeypatch.setattr(os, "killpg", denied)
    monkeypatch.setattr(daemon, "alive", lambda pid: alive)
    if alive:
        with pytest.raises(PermissionError):
            daemon.kill(7)
    else:
        daemon.kill(7)
