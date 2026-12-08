from desktop.satellite_cn0 import ranked_satellites, attach_satellite_frame, cn0_display


def entry(svid, cn0, constellation=1, used=False):
    return {"constellation": constellation, "svid": svid, "cn0_db_hz": cn0, "used_in_fix": used}


def test_ranked_frame_and_constellation_identity():
    satellites = ranked_satellites([entry(2, 19), entry(1, 22), entry(1, 23, used=True),
                                   entry(1, 20, 4), entry(3, 0), entry(4, float("nan")),
                                   entry(5, None), None])
    assert [(s["constellation"], s["svid"], s["cn0_db_hz"]) for s in satellites] == [
        (1, 1, 23), (4, 1, 20), (1, 2, 19)]
    raw = attach_satellite_frame({"satellite_elapsed_ns": 1}, [(1, satellites), (2, [])])
    assert raw["visible_satellites"] == 3 and raw["cn0_basis"] == "ASSOCIATED_FRAME"
    assert cn0_display(raw) == "23.0 / 20.0 / 19.0"
    assert "G01  23.0 dB-Hz · 参与定位" in cn0_display(raw, detailed=True)
    assert "J01" in cn0_display(raw, detailed=True)


def test_timeout_and_missing_are_distinct():
    frames = [(1, ranked_satellites([entry(2, 19)])), (2, ranked_satellites([entry(3, 18)]))]
    raw = attach_satellite_frame({"status": "FAIL"}, frames)
    assert raw["cn0_basis"] == "LAST_STATUS_FRAME" and cn0_display(raw) == "18.0"
    assert cn0_display(attach_satellite_frame({}, [(1, [])])) == "无信号"
    assert cn0_display(attach_satellite_frame({}, [])) == "—"
