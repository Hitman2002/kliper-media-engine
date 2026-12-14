"""Memory and HLS checks for isolated calibration and soak runs."""
import base64
import http.client
import ipaddress
import math
import re
from statistics import mean, median

from media import channels, require
from resources import LIMITS

EXTENDED = "calibrate-extended"
DURATIONS = {"calibrate": 30, EXTENDED: 600, "soak": 3600}
MIB = 1 << 20
CEILING = 1.8 * (1 << 30)
CURRENT_GROWTH = math.floor((LIMITS["media"] - CEILING / MIB) / 60 * 10) / 10
LIVE_GROWTH = CURRENT_GROWTH / 2
LIVE_STEP = 65


def slope(values):
    """Median of pairwise slopes on equally spaced minute medians (MiB/min)."""
    return median((v-u)/(j-i) for i, u in enumerate(values)
                  for j, v in enumerate(values) if j > i)


def stable(blocks):
    return (len(blocks) >= 5 and abs(slope(blocks)) <= 12
            and abs(blocks[-1]-blocks[0]) <= 64
            and max(blocks)-min(blocks) <= 128
            and not all(b > a for a, b in zip(blocks, blocks[1:])))


def analyze(series):
    """Reproduce the historical Phase 1A.3.2 decision from saved evidence."""
    require(len(series) >= 121, "requires 121 or more observations")
    times = [p["s"] for p in series]
    require(all(0 <= t-5*i < 1 for i, t in enumerate(times)) and
            times[-1]-times[0] >= 600, "short or missing observation interval")
    values = [p["bytes"]/MIB for p in series]
    require(all(math.isfinite(v) and 0 < v <= p["peak"]/MIB and
                0 < p["anon"] and 0 <= p["file"] and p["cpu_us"] >= 0
                for p, v in zip(series, values)), "invalid cgroup sample")
    require(all(b["peak"] >= a["peak"] and b["cpu_us"] >= a["cpu_us"]
                for a,b in zip(series,series[1:])), "counter reset")
    peak = max(p["peak"] for p in series)
    blocks = [median(values[i-12:i]) for i in range(len(values), 11, -12)][::-1]
    tail = blocks[-5:]
    rising = all(b >= a for a, b in zip(values[-60:], values[-59:])) and values[-1] > values[-60]
    settled = next((times[max(0,len(values)-12*(len(blocks)-i)-1)]
                    for i in range(len(blocks)-4)
                    if stable(blocks[i:]) and stable(tail) and not rising), None)
    fill = next((t for t, v in zip(times, values) if v >= .9*median(tail)), None)
    return dict(stable=settled is not None and peak < CEILING,
                mean_mib=mean(values), max_sample_mib=max(values), peak_mib=peak/MIB,
                minute_medians_mib=blocks, trend_mib_min=slope(tail),
                fill90_s=fill, settled_s=settled, continuous_growth=rising,
                mean_cpu=(series[-1]["cpu_us"]-series[0]["cpu_us"])/1e6/(times[-1]-times[0]))


def check_peak(current, peak):
    require(0 < current <= peak, "invalid MediaMTX cgroup counters")
    require(peak < CEILING,
            f"MediaMTX preventive threshold reached: kernel peak {peak/MIB:.2f} MiB "
            f"(current {current/MIB:.2f} MiB, threshold {CEILING/MIB:.1f} MiB)")


def check_diagnostics(point):
    """Reject confirmed topology loss. Return false for missing telemetry."""
    expected = sorted(channels())
    if "9998_error" not in point:
        for field in ("hls_sessions", "hls_muxers"):
            require(point.get(field) == len(expected) and point.get(field+"_paths") == expected,
                    f"{field}: expected one reader/muxer per channel, "
                    f"got {point.get(field)} on {point.get(field+'_paths')}")
    return ("9998_error" not in point and "9999_error" not in point
            and point.get("NextGC", 0) > 0 and point.get("NumGC", -1) >= 0
            and point.get("NumForcedGC") == 0)


def growth_rate(times, values):
    return median((values[j]-values[i])*60/(times[j]-times[i])
                  for j in range(len(times)) for i in range(j))


def verify_evidence(series, target):
    """Require complete post-warm-up evidence, then apply the one-sided growth tests."""
    require(len(series) >= target//5+1, "inconsistent memory evidence: missing samples")
    times = [point["s"] for point in series]
    require(all(0 <= t-5*i < 1 for i, t in enumerate(times)) and times[-1]-times[0] >= target,
            "short or missing observation interval")
    for index, point in enumerate(series):
        check_peak(point["bytes"], point["peak"])
        require(check_diagnostics(point), "HLS / heap diagnostics NOT VERIFIED")
        require(point["anon"] > 0 and point["file"] >= 0 and point["cpu_us"] >= 0,
                "invalid MediaMTX cgroup sample")
        if index:
            previous = series[index-1]
            require(all(point[k] >= previous[k] for k in ("peak", "cpu_us", "NumGC")),
                    "MediaMTX counter reset")
    result = dict(peak_mib=max(point["peak"] for point in series)/MIB)
    if target == DURATIONS["calibrate"]:
        return result  # Short run proves functionality and the peak guard.
    tail = [point for point in series if point["s"] >= 60]
    live = [point["NextGC"]/(2*MIB) for point in tail]
    split = len(live)//2
    times = [point["s"] for point in tail]
    current = growth_rate(times, [point["bytes"]/MIB for point in tail])
    heap = growth_rate(times, live)
    step = median(live[split:])-median(live[:split])
    return dict(result, current_mib_min=current, live_mib_min=heap, live_step_mib=step,
                stable=current <= CURRENT_GROWTH and heap <= LIVE_GROWTH and step <= LIVE_STEP)


def parse_metrics(text):
    """Discard session IDs, addresses and secrets. Keep counts and verified paths."""
    counts = {}
    for field, label in (("hls_sessions", "path"), ("hls_muxers", "name")):
        names = re.findall(r'^'+field+r'\{[^}]*?\b'+label+r'="([^"]+)"[^}]*\}\s+1(?:\.0+)?$', text, re.M)
        counts[field] = len(names)
        counts[field+"_paths"] = sorted(set(names) & set(channels()))
    return counts


def diagnostics(ip, key):
    """HTTP only to the inspected internal bridge IP. No redirects or forced GC."""
    host = ipaddress.IPv4Address(ip)
    require(host.is_private and not host.is_loopback and not host.is_link_local
            and not host.is_unspecified, "unexpected diagnostics target")
    auth = base64.b64encode(("observer:"+key).encode()).decode()
    out = {}
    for port, path in [(9998, "/metrics"), (9999, "/debug/pprof/heap?debug=1")]:
        conn = http.client.HTTPConnection(ip, port, timeout=.45)
        try:
            conn.request("GET", path, headers={"Authorization": "Basic "+auth})
            response = conn.getresponse()
            if response.status != 200:
                out[str(port)+"_error"] = response.status
                continue
            data = response.read(4*MIB).decode("utf-8", errors="replace")
            if port == 9998:
                out.update(parse_metrics(data))
            else:
                out.update({k: int(v) for k, v in re.findall(
                    r"^# (HeapAlloc|HeapInuse|NextGC|NumGC|NumForcedGC|LastGC) = (\d+)$",
                    data, re.M)})
        except (OSError, http.client.HTTPException) as exc:
            out[str(port)+"_error"] = type(exc).__name__
        finally:
            conn.close()
    return out


def observation(row, previous):
    m = row["resources"]["media"]
    point = dict(s=row["seconds"], bytes=m["ram"], peak=m["peak"], anon=m["anon"],
                 file=m["file"], cpu_us=m["cpu_us"], **row["diagnostics"])
    if previous:
        point["cores"] = (m["cpu_us"]-previous["resources"]["media"]["cpu_us"])/1e6/(
            row["seconds"]-previous["seconds"])
    point["segments"] = sum(v["count"] for v in row["hls"].values())
    return point
