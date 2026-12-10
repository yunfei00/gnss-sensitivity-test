"""Read-only environment evidence; never infer instrument loading from local files."""
from datetime import datetime, timedelta, timezone
import gzip
import math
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


def _gps_window(prn, toc, lines, major):
    """Conservative healthy GPS fit window, RINEX 3.03 sections 6.11-13 and A6."""
    if len(lines) != 7:
        return None
    width = 4 if major == 3 else 3

    def field(row, column):
        raw = lines[row][width + 19 * column:width + 19 * (column + 1)]
        value = float(raw.replace("D", "E").replace("d", "e"))
        if not math.isfinite(value):
            raise ValueError("非有限导航参数")
        return value

    try:
        toe, week, health = field(2, 0), field(4, 2), field(5, 1)
        raw_fit = lines[6][width + 19:width + 38].strip()
        fit = field(6, 1) if raw_fit else 0
        assumed = fit == 0
        if not (week.is_integer() and 0 <= week <= 10000 and 0 <= toe < 604800
                and health == 0 and (fit == 0 or fit >= 4)):
            return None
        epoch = datetime(1980, 1, 6) + timedelta(weeks=int(week), seconds=toe)
        if abs((epoch - toc).total_seconds()) > 4 * 3600:
            return None
        # Conservative screening: at most four hours centered at Toe.
        half = timedelta(hours=min(fit or 4, 4) / 2)
        start, _, provisional_start = gps_epoch_to_beijing(epoch - half)
        end, _, provisional_end = gps_epoch_to_beijing(epoch + half)
        if provisional_start or provisional_end:
            return None
        return (prn, start, end, assumed)
    except (ValueError, OverflowError):
        return None


def _coverage(windows, now):
    """Intervals with at least eight distinct healthy PRNs, not scene PRNs."""
    events = {}
    for prn, start, end, _ in windows:
        events.setdefault(start, []).append((prn, 1))
        events.setdefault(end, []).append((prn, -1))
    active = {}
    periods = []
    current_count = 0
    previous = None
    for when in sorted(events):
        if previous is not None:
            if previous <= now < when:
                current_count = len(active)
            if len(active) >= 8:
                if periods and periods[-1][1] == previous:
                    periods[-1] = (periods[-1][0], when)
                else:
                    periods.append((previous, when))
        for prn, delta in events[when]:
            active[prn] = active.get(prn, 0) + delta
            if active[prn] == 0:
                del active[prn]
        previous = when
    period = next((p for p in periods if p[0] <= now < p[1]), None)
    if period is None and periods:
        period = next((p for p in periods if p[0] > now), periods[-1])
    status = ("NOT_VERIFIED" if not windows else
              "COVERED" if current_count >= 8 else
              "EXPIRED" if max(w[2] for w in windows) <= now else
              "NOT_YET_VALID" if min(w[1] for w in windows) > now else "INSUFFICIENT")
    return {"validity": status, "valid_gps_prns": current_count,
            "valid_from_beijing": period[0].isoformat(sep=" ") if period else None,
            "valid_until_beijing": period[1].isoformat(sep=" ") if period else None,
            "remaining_s": int((period[1] - now).total_seconds()) if status == "COVERED" else None,
            "coverage_basis": "LOCAL_8_DISTINCT_HEALTHY_GPS_CONSERVATIVE_FIT",
            "fit_interval_assumed_records": sum(w[3] for w in windows),
            "checked_beijing": now.isoformat(sep=" ")}


def inspect_ephemeris(path, now=None):
    """Inspect local RINEX GPS coverage at PC wall clock time, not instrument load state."""
    now = (now or datetime.now(timezone.utc)).astimezone(BEIJING)
    p = Path(path)
    result = {"file": p.name, "source": "LOCAL_FILE", "loaded": "NOT_VERIFIED",
              "validity": "NOT_VERIFIED"}
    try:
        if not p.is_file():
            raise OSError("文件不存在")
        stat = p.stat()
        result.update(size_bytes=stat.st_size, mtime_ns=stat.st_mtime_ns)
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
            windows = []
            pending = None

            def finish():
                if pending:
                    window = _gps_window(*pending, major)
                    if window:
                        windows.append(window)

            while True:
                raw = line()
                if not raw:
                    finish()
                    break
                if pending and raw.startswith(" " * (4 if major == 3 else 3)):
                    pending[2].append(raw)
                    if len(pending[2]) == 7:
                        finish()
                        pending = None
                    continue
                finish()
                pending = None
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
                try:
                    prn = f"G{int(prn.lstrip('G')):02d}"
                except ValueError:
                    continue
                satellites.add(prn)
                pending = (prn, epoch, [])
            if earliest is None:
                raise ValueError("未找到可解析的 GPS 导航记录")
            result.update(status="GPS_EPOCHS_READ", epoch_start=earliest.isoformat(sep=" "),
                          epoch_end=latest.isoformat(sep=" "), epoch_time_system="GPS",
                          gps_prns=len(satellites))
            after = p.stat()
            if (stat.st_size, stat.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
                raise ValueError("星历正在更新，请刷新重试")
            result.update(_coverage(windows, now))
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
        result.update(status="NOT_PARSED", validity="NOT_VERIFIED", reason=str(exc))
    return result


def ephemeris_description(data):
    if not data:
        return "未选择星历文件，请首次选择固定路径。"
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
    validity = data.get("validity")
    if validity == "NOT_VERIFIED":
        return (f"{time_text} · 文件内 {data['gps_prns']} 个 GPS PRN；记录时间不是有效期，"
                "缺少可核验的健康星历拟合区间。")
    states = {"COVERED": "有效（本地覆盖）", "EXPIRED": "已过期",
              "NOT_YET_VALID": "尚未生效", "INSUFFICIENT": "有效卫星不足 8 颗"}
    text = f"{time_text}\n{states.get(validity, '未验证')} · 当前覆盖 GPS {data['valid_gps_prns']}/{data['gps_prns']} 颗"
    if data.get("fit_interval_assumed_records"):
        text += " · 部分拟合时长未知，按常见 4 小时估算"
    if data.get("valid_from_beijing"):
        start = datetime.fromisoformat(data["valid_from_beijing"]).strftime("%Y-%m-%d %H:%M:%S")
        end = datetime.fromisoformat(data["valid_until_beijing"]).strftime("%Y-%m-%d %H:%M:%S")
        text += f"\n至少 8 星覆盖期（北京时间）：{start} 至 {end}"
    if data.get("remaining_s") is not None:
        minutes = data["remaining_s"] // 60
        text += f" · 剩余 {minutes // 60} 小时 {minutes % 60} 分钟"
    return text + "\n按电脑当前时间筛查；不代表仪表已加载或场景 8 星均有效。"


def check_display(result, gss, phone, ephemeris, gss_message="", phone_message=""):
    """Presentation only: never changes ready/established or the start gate."""
    gss, phone, ephemeris = gss or {}, phone or {}, ephemeris or {}
    if result.get("gss_ready"):
        gss_detail = "连接正常，场景已加载"
    elif gss:
        problems = []
        if not gss.get("identity"):
            problems.append("身份读取失败")
        if not gss.get("scenario"):
            problems.append("场景未加载")
        if not problems:
            problems.append("场景状态未就绪（状态 " + str(gss.get("state", "未知")) + "）")
        gss_detail = "、".join(problems)
    else:
        gss_detail = gss_message or "连接检查失败"
    if result.get("phone_ready"):
        phone_detail = "USB、采集服务及蜂窝网络正常"
    elif phone:
        problems = []
        if phone.get("ready") is not True:
            problems.append("采集服务未就绪")
        if phone.get("active_attempt") is not None:
            problems.append("已有活动试验")
        cellular = phone.get("cellular_default_network")
        if cellular is not True:
            problems.append("蜂窝网络不是默认网络" if cellular is False else "蜂窝网络状态未验证")
        wifi = phone.get("wifi_connected")
        if wifi is not False:
            problems.append("Wi-Fi 已连接" if wifi is True else "Wi-Fi 状态未验证")
        phone_detail = "、".join(problems) or phone_message or "手机条件未通过"
    else:
        phone_detail = phone_message or "USB 或采集服务检查失败"
    if result.get("ephemeris_ready"):
        star_state, star_detail = "通过", "本地星历覆盖有效"
    elif result.get("ephemeris_readable"):
        star_state = "警告"
        star_detail = {"EXPIRED": "星历已过期", "NOT_YET_VALID": "星历尚未生效",
                       "INSUFFICIENT": "有效 GPS 卫星不足8颗",
                       "NOT_VERIFIED": "星历有效期未验证"}.get(ephemeris.get("validity"), "本地星历覆盖待核对")
    else:
        star_state = "未通过"
        star_detail = ephemeris.get("reason") or "星历未选择或不可读"
    return [("仪表", "通过" if result.get("gss_ready") else "未通过", gss_detail),
            ("手机", "通过" if result.get("phone_ready") else "未通过", phone_detail),
            ("星历", star_state, star_detail)]
