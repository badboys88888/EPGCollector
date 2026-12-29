#!/usr/bin/env python3
"""SMT EPG refresh.

Two modes:
  --epg-only   GitHub Actions mode: build smt-epg.xml.gz from mapping.json
               alone. No SMT list, no TID, no stream URLs involved.
  (default)    Local mode: fetch a local SMT list (--list-url), rewrite its
               tvg-id values via mapping.json, and write smt-epg.m3u +
               smt-epg.xml.gz next to mapping.json (--base).

mapping.json only maps SMT stream ids / channel names to standard tvg-id
values. It contains no TID/account credentials; never add any.
"""
import argparse, gzip, io, json, os, re, sys, time, urllib.request, urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from xml.sax.saxutils import escape

UA = "APTV/1.0"
# (url, wall_tz_hours) -- wall_tz is set only for sources that write local
# wall-clock times but label them +0000 (epg.pw country files, verified
# 2026-12-29 against frames: TW +8, ID +7, IN +5.5). All other sources
# label their offsets correctly (panel/Chinese/epgshare) or write true
# UTC labelled +0000 (iptv-epg.org country files, verified against
# Buletin Utama / AWANI 7:45 / six-thirty news wall times).
SOURCES = [
    ("https://panel.embyonline.dpdns.org/epg.xml.gz", None),
    ("https://panel.embyonline.dpdns.org/movies/epg.xml.gz", None),
    ("https://raw.githubusercontent.com/kuke31/xmlgz/main/e.xml.gz", None),
    ("http://epg.51zmt.top:8000/e1.xml.gz", None),
    ("https://epg.zsdc.eu.org/t.xml.gz", None),
    ("https://raw.githubusercontent.com/plsy1/epg/main/e/seven-days.xml.gz", None),
    ("https://epg.112114.xyz/pp.xml.gz", None),
    ("https://iptv-epg.org/files/epg-my.xml.gz", None),
    ("https://iptv-epg.org/files/epg-tw.xml.gz", None),
    ("https://iptv-epg.org/files/epg-hk.xml.gz", None),
    ("https://iptv-epg.org/files/epg-sg.xml.gz", None),
    ("https://iptv-epg.org/files/epg-id.xml.gz", None),
    ("https://iptv-epg.org/files/epg-in.xml.gz", None),
    ("https://iptv-epg.org/files/epg-kr.xml.gz", None),
    ("https://iptv-epg.org/files/epg-th.xml.gz", None),
    ("https://iptv-epg.org/files/epg-vn.xml.gz", None),
    ("https://epgshare01.online/epgshare01/epg_ripper_TH1.xml.gz", None),
    ("https://epgshare01.online/epgshare01/epg_ripper_KR1.xml.gz", None),
    ("https://epgshare01.online/epgshare01/epg_ripper_IN1.xml.gz", None),
    ("https://epgshare01.online/epgshare01/epg_ripper_MY1.xml.gz", None),
    ("https://epgshare01.online/epgshare01/epg_ripper_SG1.xml.gz", None),
    ("https://epgshare01.online/epgshare01/epg_ripper_HK1.xml.gz", None),
    ("https://epgshare01.online/epgshare01/epg_ripper_ID1.xml.gz", None),
    ("https://epgshare01.online/epgshare01/epg_ripper_JP1.xml.gz", None),
    ("https://epgshare01.online/epgshare01/epg_ripper_VN1.xml.gz", None),
    ("https://epg.pw/xmltv/epg_TW.xml.gz", 8),
    ("https://epg.pw/xmltv/epg_ID.xml.gz", 7),
    ("https://epg.pw/xmltv/epg_IN.xml.gz", 5.5),
    ("https://epg.pw/xmltv/epg_HK.xml.gz", 8),
    ("https://epg.pw/xmltv/epg_VN.xml.gz", 7),
    ("https://epg.pw/xmltv/epg_JP.xml.gz", 9),
    ("https://epg.pw/xmltv/epg_MY.xml.gz", 8),
    ("https://epg.pw/xmltv/epg_SG.xml.gz", 8),
]
CST = timezone(timedelta(hours=8))
CJK = re.compile(r"[\u4e00-\u9fff]")

def fetch(url, host=None, timeout=90):
    import subprocess
    cmd = ["curl", "-sL", "--retry", "3", "--retry-delay", "5", "-m", str(timeout), "-A", UA]
    if host:
        cmd += ["-H", f"Host: {host}"]
    cmd.append(url)
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=timeout + 30)
        if r.returncode == 0 and r.stdout:
            return r.stdout
    except Exception:
        pass
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    if host:
        req.add_header("Host", host)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()

def parse_time(s, wall_tz=None):
    # 20261229080000 +0800. For wall_tz sources the digits are local wall
    # time mislabelled +0000; reinterpret them in that zone.
    try:
        wall = datetime.strptime(s.strip()[:14], "%Y%m%d%H%M%S")
    except Exception:
        return None
    if wall_tz is not None:
        return wall.replace(tzinfo=timezone(timedelta(hours=wall_tz)))
    try:
        return datetime.strptime(s.strip(), "%Y%m%d%H%M%S %z")
    except Exception:
        return wall.replace(tzinfo=timezone.utc)

def fmt_time(dt):
    return dt.astimezone(CST).strftime("%Y%m%d%H%M%S +0800")

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default=os.path.dirname(os.path.abspath(__file__)))
    ap.add_argument("--list-url", default=None)
    ap.add_argument("--host", default=None)
    ap.add_argument("--epg-url", default=None)
    ap.add_argument("--epg-only", action="store_true",
                    help="only build smt-epg.xml.gz from mapping.json (for CI)")
    ap.add_argument("--skip-translate", action="store_true")
    ap.add_argument("--rewrite-from", default=None)
    ap.add_argument("--rewrite-to", default=None)
    a = ap.parse_args()
    os.makedirs(a.base, exist_ok=True)
    mapping = json.load(open(os.path.join(a.base, "mapping.json"), encoding="utf-8"))
    by_stream, by_name, display = mapping["by_stream"], mapping["by_name"], mapping.get("display", {})
    rename = mapping.get("rename", {})

    if a.epg_only:
        bound = dict(display)
        out = []
        print(f"epg-only, bound ids {len(bound)}", flush=True)
        return build_epg(a, bound, out)
    if not a.list_url or not a.epg_url:
        ap.error("--list-url and --epg-url are required unless --epg-only")
    raw = fetch(a.list_url, host=a.host, timeout=30).decode("utf-8", "replace")
    lines = [l.rstrip("\r") for l in raw.splitlines() if l.strip()]
    out = [f'#EXTM3U x-tvg-url="{a.epg_url}"']
    bound = {}  # tvg_id -> display name
    total = 0
    for i, l in enumerate(lines):
        if l.startswith("#EXTM3U"):
            continue
        if l.startswith("#EXTINF"):
            total += 1
            url = lines[i + 1] if i + 1 < len(lines) else ""
            sid = re.search(r"/smt/(\d+)", url)
            name_m = re.search(r'tvg-name="([^"]*)"', l)
            name = name_m.group(1).strip() if name_m else ""
            tid = None
            if sid and sid.group(1) in by_stream:
                tid = by_stream[sid.group(1)]
            elif name in by_name:
                tid = by_name[name]
            elif re.sub(r"\s*\(.*\)\s*$", "", name) in by_name:
                tid = by_name[re.sub(r"\s*\(.*\)\s*$", "", name)]
            if sid and sid.group(1) in rename:
                # Stream identity differs from the SMT table name (frame
                # verified); show the real channel name.
                new_name = rename[sid.group(1)]
                l = re.sub(r'tvg-name="[^"]*"', f'tvg-name="{new_name}"', l, count=1)
                l = re.sub(r",[^,]*$", f",{new_name}", l, count=1)
                name = new_name
            if tid:
                l = re.sub(r'tvg-id="[^"]*"', f'tvg-id="{tid}"', l, count=1)
                bound.setdefault(tid, display.get(tid, name))
        if a.rewrite_from and l.startswith(a.rewrite_from):
            l = a.rewrite_to + l[len(a.rewrite_from):]
        out.append(l)
    print(f"list {total} entries, bound ids {len(bound)}", flush=True)
    return build_epg(a, bound, out)

def build_epg(a, bound, out):
    now = datetime.now(timezone.utc)
    lo, hi = now - timedelta(hours=12), now + timedelta(days=5)
    progs = {}  # tid -> list of (start, stop, title, desc)
    bound_lower = {t.lower(): t for t in bound}
    for url, wall_tz in SOURCES:
        remaining = [t for t in bound if t not in progs]
        if not remaining:
            break
        try:
            data = fetch(url)
        except Exception as e:
            print("source fail", url, e, flush=True); continue
        if data[:2] == b"\x1f\x8b":
            data = gzip.decompress(data)
        got = {}
        try:
            for ev, el in ET.iterparse(io.BytesIO(data), events=("end",)):
                if el.tag == "programme":
                    # Channel ids are matched case-insensitively: sources
                    # changed id casing (astropremierleague.my ->
                    # AstroPremierLeague.my) and exact matching silently
                    # dropped whole countries.
                    ch = bound_lower.get((el.get("channel") or "").lower())
                    if ch and ch not in progs:
                        st = parse_time(el.get("start", ""), wall_tz)
                        sp = parse_time(el.get("stop", ""), wall_tz)
                        if st and sp and lo <= st <= hi:
                            t = el.findtext("title") or ""
                            d = el.findtext("desc") or ""
                            if t.strip():
                                got.setdefault(ch, []).append((fmt_time(st), fmt_time(sp), t.strip(), d.strip()))
                    el.clear()
                elif el.tag == "channel":
                    el.clear()
        except Exception as e:
            print("parse fail", url, e, flush=True)
        for ch, lst in got.items():
            if lst:
                progs[ch] = lst
        print(url.rsplit("/", 1)[-1], "covered now", len(progs), "/", len(bound), flush=True)

    # translate titles without CJK
    cache_path = os.path.join(a.base, "translate_cache.json")
    cache = {}
    # Seed from the sports pipeline cache when run inside EPGCollector, so CI
    # does not re-translate titles that are already translated there.
    for seed in (os.path.join(a.base, "..", "sports", "translate_cache.json"), cache_path):
        if os.path.exists(seed):
            try: cache.update(json.load(open(seed, encoding="utf-8")))
            except Exception: pass
    titles = sorted({p[2] for lst in progs.values() for p in lst})
    todo = [t for t in titles if t not in cache and not CJK.search(t)]
    print("titles", len(titles), "todo", len(todo), flush=True)
    if todo and not a.skip_translate:
        SEP = "\n@@@\n"; i = 0; done = 0; rate_limited = False
        while i < len(todo) and not rate_limited:
            chunk = []; size = 0
            while i < len(todo) and size + len(todo[i]) < 12000 and len(chunk) < 60:
                chunk.append(todo[i].replace("\n", " ")[:1500]); size += len(chunk[-1]) + 5; i += 1
            data = urllib.parse.urlencode({"q": SEP.join(chunk)}).encode()
            u = "https://translate.googleapis.com/translate_a/single?client=gtx&sl=auto&tl=zh-CN&dt=t"
            for att in range(3):
                try:
                    resp = json.loads(urllib.request.urlopen(
                        urllib.request.Request(u, data=data, headers={"User-Agent": UA}), timeout=30).read().decode())
                    zh = "".join(x[0] for x in resp[0] if x and x[0])
                    parts = [p.strip() for p in zh.split("@@@")]
                    if len(parts) == len(chunk):
                        for s_, d in zip(chunk, parts): cache[s_] = d
                    break
                except Exception as e:
                    print("translate retry", e, flush=True)
                    if att == 2:
                        # Google 429s every chunk once limited; stop instead of
                        # burning ~2 min per chunk. Untranslated titles stay
                        # in the original language and retry next run.
                        print("translate rate-limited, stopping", flush=True)
                        rate_limited = True
                    else:
                        time.sleep(20 * (att + 1))
            done += len(chunk)
            if done % 600 < 60:
                print("translated", done, "/", len(todo), flush=True)
                json.dump(cache, open(cache_path, "w", encoding="utf-8"), ensure_ascii=False)
            time.sleep(1)
        json.dump(cache, open(cache_path, "w", encoding="utf-8"), ensure_ascii=False)

    def zh_title(t):
        if CJK.search(t):
            return t
        z = cache.get(t)
        if z and z != t:
            return f"{z} ({t})"
        return t

    # write EPG (only if decent coverage, else keep old)
    nprog = sum(len(v) for v in progs.values())
    print("channels with prog", len(progs), "programmes", nprog, flush=True)
    if len(progs) < 100 or nprog < 5000:
        print("coverage too low, keep old files", flush=True); return 1
    buf = ['<?xml version="1.0" encoding="UTF-8"?>', "<tv>"]
    for tid in sorted(progs, key=lambda x: list(bound).index(x) if x in bound else 9999):
        buf.append(f'<channel id="{escape(tid, {chr(34): "&quot;"})}"><display-name>{escape(bound.get(tid, tid))}</display-name></channel>')
    for tid, lst in progs.items():
        for st, sp, t, d in sorted(lst):
            buf.append(f'<programme start="{st}" stop="{sp}" channel="{escape(tid, {chr(34): "&quot;"})}">'
                       f'<title>{escape(zh_title(t))}</title>'
                       + (f'<desc>{escape(d)}</desc>' if d else "") + "</programme>")
    buf.append("</tv>")
    xml = "\n".join(buf).encode("utf-8")
    outputs = [("smt-epg.xml.gz", gzip.compress(xml))]
    if not a.epg_only:
        outputs.append(("smt-epg.m3u", ("\n".join(out) + "\n").encode("utf-8")))
    for name, content in outputs:
        tmp = os.path.join(a.base, name + ".tmp")
        open(tmp, "wb").write(content)
        os.chmod(tmp, 0o644)
        os.replace(tmp, os.path.join(a.base, name))
    print("written", flush=True)
    return 0

if __name__ == "__main__":
    sys.exit(main())
