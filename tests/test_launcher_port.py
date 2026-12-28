"""E2E D-11: starting QC right after stopping it must not be refused as "Something is already using port …".

When the server stops, the connections it closes stay in TIME_WAIT on its port for about a minute. uvicorn binds its
own listening socket with SO_REUSEADDR (POSIX), so it could start, but the launcher's port check bound without it
and refused the start for that minute. A port someone is really listening on must still be refused. Real sockets."""
import socket
import sys

import pytest

from qc6 import launcher

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="TIME_WAIT doesn't block a plain bind on Windows")


def _leave_time_wait() -> int:
    """A port whose server closed a connection first (as uvicorn does on shutdown) and then stopped listening. The
    listener is made the way uvicorn makes it (SO_REUSEADDR), which is what lets a later SO_REUSEADDR bind through."""
    ls = socket.socket()
    ls.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    ls.bind(("127.0.0.1", 0))
    ls.listen(1)
    port = ls.getsockname()[1]
    c = socket.create_connection(("127.0.0.1", port))
    conn, _ = ls.accept()
    conn.close()                      # the server side closes first: its end of the connection goes to TIME_WAIT
    c.recv(1)
    c.close()
    ls.close()
    return port


def test_a_port_left_in_time_wait_counts_as_free():
    port = _leave_time_wait()
    with socket.socket() as probe:    # the state the launcher meets: a plain bind is refused
        with pytest.raises(OSError):
            probe.bind(("127.0.0.1", port))
    assert launcher.port_free(port), "the stopped server's closed connections were taken for another program"


def test_a_port_someone_listens_on_is_still_in_use():
    ls = socket.socket()
    ls.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    ls.bind(("127.0.0.1", 0))
    ls.listen(1)
    try:
        assert not launcher.port_free(ls.getsockname()[1])
    finally:
        ls.close()
