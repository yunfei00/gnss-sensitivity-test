"""Per-attempt C/N0 evidence: one GNSS status frame, strongest signal per satellite."""
import math

CONSTELLATIONS = {1: "G", 2: "S", 3: "R", 4: "J", 5: "C", 6: "E", 7: "I"}


def ranked_satellites(entries):
    """Keep positive finite measurements, ordered by C/N0 then constellation/SVID."""
    satellites = {}
    for entry in entries if isinstance(entries, list) else []:
        if not isinstance(entry, dict):
            continue
        constellation, svid, cn0 = (entry.get(k) for k in ("constellation", "svid", "cn0_db_hz"))
        if (type(constellation) is not int or type(svid) is not int or svid <= 0
                or type(cn0) not in (int, float) or not math.isfinite(cn0) or cn0 <= 0):
            continue
        key = (constellation, svid)
        prior = satellites.get(key)
        used = entry.get("used_in_fix") is True or bool(prior and prior["used_in_fix"])
        satellites[key] = {"constellation": constellation, "svid": svid,
                           "cn0_db_hz": max(float(cn0), prior["cn0_db_hz"] if prior else 0),
                           "used_in_fix": used}
        for flag in ("has_ephemeris", "has_almanac"):
            values = [value for value in (entry.get(flag), (prior or {}).get(flag)) if type(value) is bool]
            if values:
                satellites[key][flag] = any(values)
    return sorted(satellites.values(), key=lambda s: (-s["cn0_db_hz"], s["constellation"], s["svid"]))


def average_cn0(entries):
    values = [satellite["cn0_db_hz"] for satellite in ranked_satellites(entries)]
    return math.fsum(values) / len(values) if values else None


def attach_satellite_frame(payload, frames):
    if not frames:
        return payload
    associated = payload.get("satellite_elapsed_ns")
    matching = next((frame for frame in reversed(frames)
                     if associated is not None and frame[0] == associated), None)
    timestamp, satellites = matching if matching is not None else frames[-1]
    basis = "ASSOCIATED_FRAME" if matching is not None else "LAST_STATUS_FRAME"
    payload.update(visible_satellites=len(satellites), visible_satellites_basis=basis,
                   cn0_satellites=satellites, cn0_frame_elapsed_ns=timestamp, cn0_basis=basis)
    return payload


def cn0_display(raw, *, detailed=False):
    if not isinstance(raw, dict) or "cn0_satellites" not in raw:
        return "—"
    satellites = ranked_satellites(raw["cn0_satellites"])
    if not satellites:
        return "无信号"
    if not detailed:
        return " / ".join(f"{s['cn0_db_hz']:.1f}" for s in satellites)
    basis = {"ASSOCIATED_FRAME": "首次定位关联帧", "LAST_STATUS_FRAME": "最后卫星状态帧"}.get(raw.get("cn0_basis"), "卫星状态帧")
    lines = [basis + (" · MOCK 合成数据" if raw.get("synthetic") else "")]
    for s in satellites:
        prefix = CONSTELLATIONS.get(s["constellation"], f"U{s['constellation']}-")
        lines.append(f"{prefix}{s['svid']:02d}  {s['cn0_db_hz']:.1f} dB-Hz"
                     + (" · 参与定位" if s["used_in_fix"] else ""))
    return "\n".join(lines)
