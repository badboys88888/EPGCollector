#!/usr/bin/env python3
"""体育频道中文 EPG 管线（GitHub Actions 每天跑）。

下载现成 XMLTV guide（kanya-us、broadcastatlas）+ sports/extra/ 下的
补充 guide（如以后 iptv-org/epg 抓取产物），只保留 channels.json 里
378 个体育频道的节目，去重后把 title/desc 翻译成简体中文
（Google 翻译批量 + translate_cache.json 缓存，只翻新增），
输出 sports-epg-zh.xml.gz 和 stats.json。
"""
import gzip
import json
import os
import re
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

BASE = os.path.dirname(os.path.abspath(__file__))
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36"
SOURCES = [
    ("kanya-us", "https://epg.kanya.io/us/guide.xml.gz"),
    ("broadcastatlas", "https://broadcastatlas.com/guide.xml.gz"),
]
CACHE_PATH = os.path.join(BASE, "translate_cache.json")
SEP = "\n@@@\n"


def download(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=60) as r:
        data = r.read()
    if url.endswith(".gz"):
        data = gzip.decompress(data)
    return data


def parse_guide(data, wanted):
    """返回 (channel_ids, programmes) 只留 wanted 频道。"""
    root = ET.fromstring(data)
    chans = set()
    progs = []
    for ch in root.iter("channel"):
        if ch.get("id") in wanted:
            chans.add(ch.get("id"))
    for p in root.iter("programme"):
        if p.get("channel") in wanted:
            title = p.findtext("title") or ""
            desc = p.findtext("desc") or ""
            progs.append({
                "channel": p.get("channel"),
                "start": p.get("start"),
                "stop": p.get("stop"),
                "title": title.strip(),
                "desc": desc.strip(),
            })
    return chans, progs


def is_chinese(text):
    return bool(re.search(r"[\u4e00-\u9fff]", text))


def fix_terms(src, dst):
    if 'court' in src.lower():
        dst = dst.replace('中央法院', '中央球场').replace('法院', '球场')
    return dst


def translate_batch(texts, cache):
    """翻译未缓存文本，批量拼接，限速。返回新翻译条数。"""
    todo = [t for t in texts if t and t not in cache and not is_chinese(t)]
    todo = sorted(set(todo))
    done = 0
    i = 0
    while i < len(todo):
        chunk, size = [], 0
        while i < len(todo) and size + len(todo[i]) < 3500 and len(chunk) < 50:
            chunk.append(todo[i])
            size += len(todo[i]) + len(SEP)
            i += 1
        q = SEP.join(chunk)
        url = ("https://translate.googleapis.com/translate_a/single"
               "?client=gtx&sl=auto&tl=zh-CN&dt=t&q=" + urllib.parse.quote(q))
        for attempt in range(5):
            try:
                req = urllib.request.Request(url, headers={"User-Agent": UA})
                with urllib.request.urlopen(req, timeout=30) as r:
                    resp = json.loads(r.read().decode("utf-8"))
                zh = "".join(seg[0] for seg in resp[0] if seg and seg[0])
                parts = zh.split("@@@")
                if len(parts) == len(chunk):
                    for src, dst in zip(chunk, parts):
                        cache[src] = fix_terms(src, dst.strip())
                        done += 1
                else:
                    # 分隔符被吃掉时逐条翻这一批
                    for src in chunk:
                        zh1 = translate_one(src)
                        if zh1 != src:
                            cache[src] = fix_terms(src, zh1)
                            done += 1
                        time.sleep(0.5)
                break
            except Exception as e:
                # 429 限流退避重试；失败不写缓存，下次运行再翻
                wait = 10 * (attempt + 1)
                print(f"translate batch failed ({e}), retry in {wait}s")
                time.sleep(wait)
        else:
            print("translate batch gave up, keep originals (not cached)")
        time.sleep(1.0)
    return done


def translate_one(text):
    url = ("https://translate.googleapis.com/translate_a/single"
           "?client=gtx&sl=auto&tl=zh-CN&dt=t&q=" + urllib.parse.quote(text))
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=30) as r:
            resp = json.loads(r.read().decode("utf-8"))
        return "".join(seg[0] for seg in resp[0] if seg and seg[0]).strip() or text
    except Exception:
        return text


def main():
    channels = json.load(open(os.path.join(BASE, "channels.json"), encoding="utf-8"))
    wanted = {c["id"] for c in channels}
    name_of = {c["id"]: c["name"] for c in channels}

    all_progs = {}
    per_source = {}
    covered = set()
    sources = list(SOURCES)
    extra_dir = os.path.join(BASE, "extra")
    if os.path.isdir(extra_dir):
        for fn in sorted(os.listdir(extra_dir)):
            if fn.endswith((".xml", ".xml.gz")):
                sources.append((f"extra:{fn}", os.path.join(extra_dir, fn)))

    for name, url in sources:
        try:
            data = open(url, "rb").read() if os.path.exists(url) else download(url)
            if url.endswith(".gz") and data[:2] == b"\x1f\x8b":
                data = gzip.decompress(data)
            chans, progs = parse_guide(data, wanted)
        except Exception as e:
            per_source[name] = {"ok": False, "error": str(e)[:200]}
            print(name, "FAILED", e)
            continue
        new = 0
        for p in progs:
            key = (p["channel"], p["start"], p["stop"], p["title"])
            if key not in all_progs:
                p["source"] = name
                all_progs[key] = p
                new += 1
        covered |= chans
        per_source[name] = {"ok": True, "channels": len(chans),
                            "programmes": len(progs), "new_programmes": new}
        print(name, per_source[name])

    # 同台重叠去重：按来源优先级（bein.com 官方优先）再按开始时间，
    # 与已保留节目时间重叠的丢弃，避免 APTV 显示错位/重复节目。
    def _prio(p):
        src = p.get("source", "")
        if src == "extra:bein.com.xml":
            return 0
        if src.startswith("extra:"):
            return 1
        return 2

    ordered = sorted(all_progs.values(),
                     key=lambda p: (p["channel"], _prio(p), p["start"] or ""))
    progs, last_stop = [], {}
    dropped_overlap = 0
    for p in ordered:
        ch, start, stop = p["channel"], p["start"] or "", p["stop"] or ""
        if ch in last_stop and start < last_stop[ch]:
            dropped_overlap += 1
            continue
        progs.append(p)
        if stop > last_stop.get(ch, ""):
            last_stop[ch] = stop
    progs.sort(key=lambda p: (p["channel"], p["start"] or ""))
    print(f"dropped overlapping programmes={dropped_overlap}")
    covered = {p["channel"] for p in progs}

    cache = {}
    if os.path.exists(CACHE_PATH):
        cache = json.load(open(CACHE_PATH, encoding="utf-8"))
    texts = [p["title"] for p in progs] + [p["desc"] for p in progs if p["desc"]]
    new_translated = translate_batch(texts, cache)
    json.dump(cache, open(CACHE_PATH, "w", encoding="utf-8"),
              ensure_ascii=False, sort_keys=True)
    print(f"translated new={new_translated} cache={len(cache)}")

    tv = ET.Element("tv", {"generator-info-name": "sports-epg-zh"})
    for cid in sorted(covered):
        ch = ET.SubElement(tv, "channel", {"id": cid})
        dn = ET.SubElement(ch, "display-name")
        dn.text = name_of.get(cid, cid)
    for p in progs:
        attrs = {"start": p["start"] or "", "channel": p["channel"]}
        if p["stop"]:
            attrs["stop"] = p["stop"]
        pe = ET.SubElement(tv, "programme", attrs)
        t = ET.SubElement(pe, "title", {"lang": "zh"})
        t.text = cache.get(p["title"], p["title"])
        if p["desc"]:
            d = ET.SubElement(pe, "desc", {"lang": "zh"})
            d.text = cache.get(p["desc"], p["desc"])
    xml_bytes = ET.tostring(tv, encoding="utf-8", xml_declaration=True)
    out = os.path.join(BASE, "sports-epg-zh.xml.gz")
    with gzip.open(out, "wb") as f:
        f.write(xml_bytes)

    stats = {
        "updated_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "channels_total": len(channels),
        "channels_covered": len(covered),
        "programmes": len(progs),
        "per_source": per_source,
        "new_translated": new_translated,
        "cache_size": len(cache),
        "missing_channels": sorted(wanted - covered),
    }
    json.dump(stats, open(os.path.join(BASE, "stats.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)
    print(json.dumps({k: stats[k] for k in
                      ("channels_total", "channels_covered", "programmes")},
                     ensure_ascii=False))


if __name__ == "__main__":
    main()
