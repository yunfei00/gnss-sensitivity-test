"""Read-only environment evidence; never infer instrument loading from local files."""
from datetime import datetime
import gzip
import zlib
from pathlib import Path

MAX_NAV_BYTES = 64 * 1024 * 1024
MAX_LINE = 4096


def normalize_scenario(value):
    return str(value or "").strip().strip('"').strip()


def inspect_ephemeris(path):
    """Extract GPS broadcast clock epochs, not validity or instrument load state.

    RINEX 2 GPS NAV and RINEX 3 mixed/GPS NAV are supported. The record
    epochs use GPS time, not UTC. Validity needs satellite-specific Toe,
    fit interval, health and the actual simulated time; do not guess it.
    """
    p = Path(path)
    result = {"file": p.name, "source": "LOCAL_FILE", "loaded": "NOT_VERIFIED",
              "validity": "NOT_VERIFIED"}
    try:
        if not p.is_file():
            raise OSError("文件不存在")
        result["size_bytes"] = p.stat().st_size
        opener = gzip.open if p.suffix.lower() == ".gz" else open
        with opener(p, "rb") as stream:
            read = 0

            def line():
                nonlocal read
                raw = stream.readline(MAX_LINE + 1)
                read += len(raw)
                if len(raw) > MAX_LINE or read > MAX_NAV_BYTES:
                    raise ValueError("超过导航文件解析安全边界")
                return raw.decode("ascii")

            first = line()
            if first[60:].strip() != "RINEX VERSION / TYPE" or first[20:21] != "N":
                raise ValueError("不是受支持的 RINEX 导航文件")
            version = float(first[:9])
            major = int(version)
            if major not in (2, 3):
                raise ValueError("仅支持 RINEX 2 GPS / RINEX 3 导航文件")
            result["rinex_version"] = version
            while True:
                raw = line()
                if not raw:
                    raise ValueError("RINEX 文件头不完整")
                if raw[60:].strip() == "END OF HEADER":
                    break
            earliest = latest = None
            satellites = set()
            while True:
                raw = line()
                if not raw:
                    break
                if major == 3 and not raw.startswith("G"):
                    continue
                if major == 2 and not raw[:2].strip().isdigit():
                    continue
                parts = raw[:23 if major == 3 else 22].split()
                if len(parts) != 7:
                    continue
                prn, year, month, day, hour, minute, seconds = parts
                try:
                    year = int(year)
                    if major == 2:
                        year += 1900 if year >= 80 else 2000
                    epoch = datetime(year, int(month), int(day), int(hour), int(minute), int(float(seconds)))
                except ValueError:
                    continue
                earliest = epoch if earliest is None else min(earliest, epoch)
                latest = epoch if latest is None else max(latest, epoch)
                satellites.add(prn)
            if earliest is None:
                raise ValueError("未找到可解析的 GPS 导航记录")
            result.update(status="GPS_EPOCHS_READ", epoch_start=earliest.isoformat(sep=" "),
                          epoch_end=latest.isoformat(sep=" "), epoch_time_system="GPS",
                          gps_prns=len(satellites))
    except (OSError, ValueError, EOFError, zlib.error) as exc:
        result.update(status="NOT_PARSED", reason=str(exc))
    return result


def ephemeris_description(data):
    if not data:
        return "未选择本地文件（可选）；仪表加载及有效性由现场核对。"
    if data["status"] != "GPS_EPOCHS_READ":
        return "本地文件未解析：" + data["reason"] + "；加载及有效性待现场核对。"
    return (f"RINEX {data['rinex_version']:g} · GPS 记录历元 {data['epoch_start']} 至 {data['epoch_end']} "
            f"(GPS 时间) · 文件内 {data['gps_prns']} 个 GPS PRN；不是有效期或仪表启用卫星数。"
            " 加载及有效性待现场核对。")
