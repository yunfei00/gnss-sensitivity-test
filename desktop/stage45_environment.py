"""Read-only environment evidence; never infer instrument loading from local files."""
from datetime import datetime, timedelta, timezone
import gzip
import zlib
from pathlib import Path

MAX_NAV_BYTES = 64 * 1024 * 1024
MAX_LINE = 4096
BEIJING = timezone(timedelta(hours=8))
# UTC effective dates of positive leap seconds since the GPS epoch.
# USNO: https://maia.usno.navy.mil/products/leap-second.htm
# IERS Bulletin C 72 confirms no change at the end of December 2026.
GPS_LEAPS = tuple(datetime.fromisoformat(day) for day in (
    "1981-07-01", "1982-07-01", "1983-07-01", "1985-07-01",
    "1988-01-01", "1990-01-01", "1991-01-01", "1992-07-01",
    "1993-07-01", "1994-07-01", "1996-01-01", "1997-07-01",
    "1999-01-01", "2006-01-01", "2009-01-01", "2012-07-01",
    "2015-07-01", "2017-01-01",
))
LEAPS_CONFIRMED_UNTIL = datetime(2027, 1, 1)


def gps_epoch_to_beijing(epoch):
    """GPS calendar epoch to UTC+08:00 using the published leap-second table.

    datetime cannot represent an inserted UTC second (23:59:60); refuse
    that exceptional epoch rather than giving it an incorrect label.
    """
    if epoch < datetime(1980, 1, 6):
        raise ValueError("GPS 历元早于 GPS 时间起点")
    offset = 0
    for count, effective in enumerate(GPS_LEAPS, 1):
        boundary = effective + timedelta(seconds=count)
        if boundary - timedelta(seconds=1) <= epoch < boundary:
            raise ValueError("GPS 历元位于 UTC 闰秒，暂不支持转换")
        if epoch >= boundary:
            offset = count
        else:
            break
    utc = epoch - timedelta(seconds=offset)
    return utc.replace(tzinfo=timezone.utc).astimezone(BEIJING), offset, utc >= LEAPS_CONFIRMED_UNTIL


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
            try:
                start_bj, start_offset, start_provisional = gps_epoch_to_beijing(earliest)
                end_bj, end_offset, end_provisional = gps_epoch_to_beijing(latest)
                result.update(epoch_start_beijing=start_bj.isoformat(sep=" "),
                              epoch_end_beijing=end_bj.isoformat(sep=" "),
                              gps_utc_offset_start_s=start_offset, gps_utc_offset_end_s=end_offset,
                              beijing_time_provisional=start_provisional or end_provisional)
            except ValueError as exc:
                result["beijing_time_error"] = str(exc)
    except (OSError, ValueError, EOFError, zlib.error) as exc:
        result.update(status="NOT_PARSED", reason=str(exc))
    return result


def ephemeris_description(data):
    if not data:
        return "未选择本地文件（可选）；仪表加载及有效性由现场核对。"
    if data["status"] != "GPS_EPOCHS_READ":
        return "本地文件未解析：" + data["reason"] + "；加载及有效性待现场核对。"
    if "epoch_start_beijing" in data:
        start = datetime.fromisoformat(data["epoch_start_beijing"]).strftime("%Y-%m-%d %H:%M:%S")
        end = datetime.fromisoformat(data["epoch_end_beijing"]).strftime("%Y-%m-%d %H:%M:%S")
        time_text = f"记录时间（北京时间）：{start} 至 {end}"
        if data.get("beijing_time_provisional"):
            time_text += "（按现有闰秒表暂算，需更新核实）"
    else:
        time_text = "北京时间无法转换：" + data.get("beijing_time_error", "未知原因")
    return (f"{time_text} · 文件内 {data['gps_prns']} 个 GPS PRN；不是有效期或仪表启用卫星数。"
            " 加载及有效性待现场核对。")
