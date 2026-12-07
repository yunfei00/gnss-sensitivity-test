import socket
from threading import Thread
import pytest
from desktop.gss_remote import exchange, render_command
from desktop.core import DeviceError


def test_tcp_probe():
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen()
        def reply():
            with server.accept()[0] as client:
                assert client.makefile("rb").readline() == b"QUERY\n"
                client.sendall(b"OK\r\n")
        worker = Thread(target=reply)
        worker.start()
        try:
            assert exchange("127.0.0.1", server.getsockname()[1], "QUERY", b"\n", b"\r\n") == "OK\r\n"
        finally:
            worker.join(4)


def test_unconfigured_and_parameterized():
    with pytest.raises(DeviceError):
        render_command("")
    assert render_command("SET {value}", -120) == "SET -120"
    with pytest.raises(DeviceError):
        render_command("SET", -120)


def test_xml_status():
    from desktop.gss_remote import describe_response
    assert "运行中" in describe_response("<msg>\n<status>5</status>\n</msg>")
    assert "仪器异常" in describe_response("<msg><status>34</status><error>bad</error></msg>")


def test_xml_fragmented():
    from desktop.gss_remote import XML_END
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen()
        def reply():
            with server.accept()[0] as client:
                client.makefile("rb").readline()
                client.sendall(b"<msg>\n<status>")
                client.sendall(b"5</status>\n</msg>")
        worker = Thread(target=reply)
        worker.start()
        try:
            assert exchange("127.0.0.1", server.getsockname()[1], "NULL", b"\n", XML_END, 3).endswith("</msg>")
        finally:
            worker.join(4)


def test_bounded_transition_accepts_ended_or_ready(monkeypatch):
    from desktop.gss_remote import run_operation
    import time
    clock = [0.0]
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(time, "sleep", lambda seconds: clock.__setitem__(0, clock[0] + seconds))
    calls = []
    states = iter([5, 5, 7])
    def exchange(*args, timeout=30):
        calls.append((args[2], timeout))
        return f"<msg><status>{next(states)}</status></msg>"
    monkeypatch.setattr("desktop.gss_remote.exchange", exchange)
    assert run_operation("fixture", 15650, b"\\n", ["-,EN,1"], (2, 7),
                         lambda *_: None, timeout=5, command_timeout=8)[0] == 7
    assert [command for command, _ in calls] == ["-,EN,1", "NULL", "NULL"]
    assert all(0 < limit <= 5 for _, limit in calls)


def test_bounded_transition_times_out_without_reissuing_control(monkeypatch):
    from desktop.gss_remote import run_operation
    import time
    clock = [0.0]
    calls = []
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(time, "sleep", lambda seconds: clock.__setitem__(0, clock[0] + seconds))
    def exchange(*args, timeout=30):
        calls.append((args[2], timeout))
        return "<msg><status>5</status></msg>"
    monkeypatch.setattr("desktop.gss_remote.exchange", exchange)
    with pytest.raises(DeviceError, match="超时"):
        run_operation("fixture", 15650, b"\\n", ["-,EN,1"], (2, 7),
                      lambda *_: None, timeout=5, command_timeout=8)
    assert clock[0] == 5
    assert calls[0][0] == "-,EN,1"
    assert all(command == "NULL" for command, _ in calls[1:])
