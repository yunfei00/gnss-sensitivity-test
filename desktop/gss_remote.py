"""Configurable TCP command probe. No assumed SimREPLAYplus command dialect."""
import socket
import xml.etree.ElementTree as ET

XML_END = b'</msg>'
STATES = {0: '未加载', 1: '加载中', 2: '就绪', 3: '准备中', 4: '已准备', 5: '运行中', 7: '已结束'}


def describe_response(raw):
    root = ET.fromstring(raw)
    if root.tag != 'msg' or root.find('status') is None:
        raise DeviceError('无效仪器 XML 响应')
    status = int(root.findtext('status'))
    if not 0 <= status <= 255:
        raise DeviceError('无效状态码')
    error = root.findtext('error') or root.findtext('fatal') or ''
    flags = status & 48
    state = STATES.get(status & 15, '未知状态')
    return f'{state} (status={status})' + (f'；仪器异常: {error or flags}' if error or flags else '；已收到响应，仍需验证执行结果')

from .core import DeviceError


def exchange(host, port, command, tx_end, rx_end, timeout=30):
    if not command.strip() or "\r" in command or "\n" in command:
        raise DeviceError("请输入单条仪器指令")
    if not 1 <= port <= 65535 or not host.strip():
        raise DeviceError("请输入有效地址和端口")
    if tx_end not in (b"", b"\n", b"\r", b"\r\n") or rx_end not in (b"", b"\n", b"\r", b"\r\n", XML_END):
        raise DeviceError("无效结束符")
    from time import monotonic
    deadline = monotonic() + timeout
    with socket.create_connection((host, port), timeout=timeout) as sock:
        remaining = deadline - monotonic()
        if remaining <= 0:
            raise DeviceError("连接超时；未发送控制命令")
        sock.settimeout(remaining)
        sock.sendall(command.encode("ascii") + tx_end)
        if not rx_end:
            return "已发送；未请求响应，不代表执行成功"
        data = bytearray()
        while len(data) < 65536:
            remaining = deadline - monotonic()
            if remaining <= 0:
                raise DeviceError("响应超时；执行状态未知，不自动重试")
            sock.settimeout(remaining)
            chunk = sock.recv(min(4096, 65536 - len(data)))
            if not chunk:
                raise DeviceError("连接关闭，未收到完整响应")
            data.extend(chunk)
            if rx_end in data:
                return bytes(data[:data.index(rx_end)+len(rx_end)]).decode("utf-8", errors="replace")
        raise DeviceError("响应超过 64 KiB")


def render_command(template, value=None):
    if not template.strip():
        raise DeviceError("尚未配置并核对该指令")
    if value is None:
        if "{" in template or "}" in template:
            raise DeviceError("查询指令不允许参数占位符")
        return template
    if template.count("{value}") != 1:
        raise DeviceError("设置指令须包含一个 {value}")
    return template.replace("{value}", str(value))


def checked_response(raw):
    description = describe_response(raw)
    root = ET.fromstring(raw)
    status = int(root.findtext("status"))
    if status & 48 or any((root.findtext(k) or "").strip() for k in ("error", "fatal")):
        raise DeviceError(description)
    return status & 15, (root.findtext("data") or "").strip()


def run_operation(host, port, tx_end, commands, expected, emit, timeout=120, *, check=None, command_timeout=30):
    from time import monotonic, sleep
    # A tuple of acceptable states requests a bounded transition, including
    # the initial control response and all NULL polls.
    bounded = isinstance(expected, (tuple, list, set, frozenset))
    deadline = monotonic() + timeout if bounded else None
    accepted = tuple(expected) if bounded else (expected,)
    def send(command):
        if check is not None:
            check()
        limit = command_timeout
        if deadline is not None:
            limit = min(limit, deadline - monotonic())
            if limit <= 0:
                raise DeviceError(f"等待状态 {accepted} 超时（{timeout:g} 秒），不自动重发控制命令")
        emit("发送: " + command)
        if limit == 30:
            raw = exchange(host, port, command, tx_end, XML_END)
        else:
            raw = exchange(host, port, command, tx_end, XML_END, timeout=limit)
        emit("响应: " + raw)
        emit(describe_response(raw))
        return checked_response(raw)
    for command in commands:
        state, data = send(command)
    if expected is not None:
        if deadline is None:
            deadline = monotonic() + timeout
        while state not in accepted:
            remaining = deadline - monotonic()
            if remaining <= 0:
                raise DeviceError(f"等待状态 {accepted} 超时（{timeout:g} 秒），不自动重发控制命令")
            sleep(min(0.25 if bounded else 1, remaining))
            state, data = send("NULL")
    return state, data
