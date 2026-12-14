"""Fixed mode durations and the predeclared extended calibration decision."""
import base64
import http.client
import ipaddress
import math
import re
from statistics import mean, median

from media import channels, require

EXTENDED = "calibrate-extended"
DURATIONS = {"calibrate": 30, EXTENDED: 600, "soak": 3600}
MIB = 1 << 20
CEILING = 1.8 * (1 << 30)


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
    """Use complete nominal 5 s slots, counting backwards from the last one."""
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
