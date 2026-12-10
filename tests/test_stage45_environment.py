import gzip
from desktop.stage45_environment import inspect_ephemeris, ephemeris_description, normalize_scenario


def nav_header(version):
    return f"{version:9.2f}" + " " * 11 + "N: GNSS NAV DATA".ljust(40) + "RINEX VERSION / TYPE\n" + " " * 60 + "END OF HEADER\n"


def test_navigation_epochs_are_not_validity_or_loaded_state(tmp_path):
    file = tmp_path / "brdc.rnx.gz"
    with gzip.open(file, "wt", encoding="ascii") as stream:
        stream.write(nav_header(3.05))
        stream.write("G01 2026 12 07 02 00 00" + " 0.0\n")
        stream.write("R02 2026 12 07 03 00 00" + " 0.0\n")
        stream.write("G03 2026 12 07 00 00 00" + " 0.0\n")
        stream.write("    1.0 2.0 3.0\n")
    evidence = inspect_ephemeris(file)
    assert evidence["status"] == "GPS_EPOCHS_READ"
    assert evidence["epoch_start"] == "2026-12-07 00:00:00"
    assert evidence["epoch_end"] == "2026-12-07 02:00:00"
    assert evidence["gps_prns"] == 2
    assert evidence["epoch_time_system"] == "GPS"
    assert evidence["epoch_start_beijing"] == "2026-12-07 07:59:42+08:00"
    assert evidence["epoch_end_beijing"] == "2026-12-07 09:59:42+08:00"
    assert evidence["gps_utc_offset_start_s"] == 18
    assert "北京时间" in ephemeris_description(evidence)
    assert evidence["loaded"] == evidence["validity"] == "NOT_VERIFIED"
    assert "不是有效期" in ephemeris_description(evidence)


def test_navigation_v2_and_unsupported(tmp_path):
    file = tmp_path / "brdc.26n"
    file.write_text(nav_header(2.11) + " 1 26 12  7  0  0  0.0" + " 0.0\n", encoding="ascii")
    assert inspect_ephemeris(file)["epoch_start"] == "2026-12-07 00:00:00"
    file.write_text("unknown", encoding="ascii")
    assert inspect_ephemeris(file)["status"] == "NOT_PARSED"
    assert inspect_ephemeris(tmp_path / "missing")["status"] == "NOT_PARSED"
    assert normalize_scenario('  "Static GPS"  ') == "Static GPS"


def test_gps_time_historical_offset_and_day_rollover():
    from datetime import datetime
    from desktop.stage45_environment import gps_epoch_to_beijing
    date, offset, provisional = gps_epoch_to_beijing(datetime(2016, 12, 31, 23, 0))
    assert offset == 17
    assert date.isoformat() == "2017-01-01T06:59:43+08:00"
    date, offset, provisional = gps_epoch_to_beijing(datetime(2026, 12, 7, 20, 0))
    assert offset == 18 and not provisional
    assert date.isoformat() == "2026-12-08T03:59:42+08:00"


def full_nav(now_gps, count=8, unhealthy=(), major=3):
    from datetime import datetime
    elapsed = (now_gps - datetime(1980, 1, 6)).total_seconds()
    week, toe = divmod(elapsed, 604800)
    width = 4 if major == 3 else 3

    def line(*fields):
        return " " * width + "".join(f"{x:19.12E}".replace("E", "D") for x in fields) + "\n"

    out = nav_header(3.05 if major == 3 else 2.11)
    for prn in range(1, count + 1):
        header = (f"G{prn:02d} {now_gps:%Y %m %d %H %M %S}" if major == 3 else
                  f"{prn:2d} {now_gps:%y %m %d %H %M}  0.0")
        out += header + " 0.0\n"
        out += line(1, 0, 0, 0) + line(0, 0, 0, 5153)
        out += line(toe, 0, 0, 0) + line(0, 0, 0, 0)
        out += line(0, 0, week, 0) + line(0, int(prn in unhealthy), 0, 1)
        out += line(toe - 7200, 4, 0, 0)
    return out


def test_local_validity_refresh_same_path(tmp_path):
    from datetime import datetime, timezone, timedelta
    path = tmp_path / "fixed.rnx"
    epoch = datetime(2026, 12, 7, 2)
    now = datetime(2026, 12, 7, 2, tzinfo=timezone.utc)
    path.write_text(full_nav(epoch), encoding="ascii")
    data = inspect_ephemeris(path, now)
    assert data["validity"] == "COVERED"
    assert data["valid_gps_prns"] == 8
    assert data["valid_from_beijing"] == "2026-12-07 07:59:42+08:00"
    assert data["valid_until_beijing"] == "2026-12-07 11:59:42+08:00"
    assert data["remaining_s"] == 7182
    assert "覆盖期（北京时间）" in ephemeris_description(data)
    assert data["loaded"] == "NOT_VERIFIED"
    assert inspect_ephemeris(path, now + timedelta(hours=2))["validity"] == "EXPIRED"
    assert inspect_ephemeris(path, now - timedelta(hours=3))["validity"] == "NOT_YET_VALID"
    path.write_text(full_nav(epoch, unhealthy=(8,)), encoding="ascii")
    assert inspect_ephemeris(path, now)["validity"] == "INSUFFICIENT"
    path.write_text(full_nav(epoch, count=7) + full_nav(epoch, count=1).split("END OF HEADER\n")[1], encoding="ascii")
    assert inspect_ephemeris(path, now)["valid_gps_prns"] == 7
    path.write_text(full_nav(epoch + timedelta(hours=4)), encoding="ascii")
    assert inspect_ephemeris(path, now)["validity"] == "NOT_YET_VALID"
    path.write_text(full_nav(epoch), encoding="ascii")
    assert inspect_ephemeris(path, now)["validity"] == "COVERED"


def test_blank_fit_interval_uses_explicit_estimate(tmp_path):
    from datetime import datetime, timezone
    epoch = datetime(2026, 12, 7, 2)
    now = datetime(2026, 12, 7, 2, tzinfo=timezone.utc)
    lines = full_nav(epoch).splitlines()
    for i in range(9, len(lines), 8):
        # RINEX permits a blank second field in broadcast orbit 7.
        lines[i] = lines[i][:23] + " " * 19 + lines[i][42:]
    file = tmp_path / "blank_fit.rnx"
    file.write_text("\n".join(lines) + "\n", encoding="ascii")
    data = inspect_ephemeris(file, now)
    assert data["validity"] == "COVERED"
    assert data["fit_interval_assumed_records"] == 8
    assert "估算" in ephemeris_description(data)
    assert "记录时间（北京时间）" in ephemeris_description(data)


def test_check_display_identifies_each_failure_without_changing_gate():
    from desktop.stage45_environment import check_display
    result = {"ready": False, "gss_ready": False, "phone_ready": False,
              "ephemeris_ready": False, "ephemeris_readable": True}
    original = result.copy()
    details = check_display(result, {"identity": "GSS", "scenario": "", "state": 2},
                            {"ready": True, "active_attempt": None, "wifi_connected": True},
                            {"validity": "EXPIRED"})
    assert details == [("仪表", "未通过", "场景未加载"),
                       ("手机", "未通过", "蜂窝网络状态未验证、Wi-Fi 已连接"),
                       ("星历", "警告", "星历已过期")]
    assert result == original
    result["ephemeris_readable"] = False
    details = check_display(result, None, None, {"reason": "文件不存在"}, "GSS 超时", "USB 未授权")
    assert details == [("仪表", "未通过", "GSS 超时"), ("手机", "未通过", "USB 未授权"),
                       ("星历", "未通过", "文件不存在")]
