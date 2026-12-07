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
