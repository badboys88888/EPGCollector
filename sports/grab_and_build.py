#!/usr/bin/env python3
"""体育 EPG 每日步：iptv-org/epg 按站抓取 -> sports/extra/*.xml ->
sports_epg.py 合并翻译 -> GitHub Actions 里自己提交成品。

由 epg_all.py 末尾调用（现有 epg-all.yml 每天北京时间 11:00 跑），
不用单独 workflow。任何一步失败只打日志，不拖垮主 EPG 管线。
本地手动跑：python3 sports/grab_and_build.py（不自动 git push，
只有 GITHUB_ACTIONS=true 时才提交推送）。
"""
import glob
import json
import os
import re
import subprocess
import sys
import time
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone

BASE = os.path.dirname(os.path.abspath(__file__))          # sports/
ROOT = os.path.dirname(BASE)                               # repo root
TOOL = os.environ.get("EPG_TOOL_DIR", "/tmp/iptv-org-epg")
DAYS = os.environ.get("SPORTS_EPG_DAYS", "2")


def grab_bein(channels_file, out, days):
    """bein.com 自抓：iptv-org 解析器把日期减一天且跨午夜重叠，
    改用页面 data-start/data-end 明确日期时间（卡塔尔时间 UTC+3）。"""
    qatar = timezone(timedelta(hours=3))
    ua = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
          "Chrome/120 Safari/537.36")
    wanted = {}
    for c in ET.parse(channels_file).getroot():
        sid = c.get("site_id") or ""
        if sid.startswith("sports#"):
            wanted[int(sid.split("#")[1])] = c.get("xmltv_id")
    today = datetime.now(qatar).date()
    found = {}
    for i in range(max(int(days), 2) + 1):
        cdate = (today + timedelta(days=i)).isoformat()
        url = ("https://www.bein.com/en/epg-ajax-template/?action=epg_fetch"
               f"&category=sports&cdate={cdate}&language=EN&loadindex=0"
               "&mins=00&offset=0&postid=25356&serviceidentity=bein.net")
        req = urllib.request.Request(url, headers={"User-Agent": ua})
        html = urllib.request.urlopen(req, timeout=60).read().decode(
            "utf-8", "ignore")
        for num, xid in wanted.items():
            m = re.search(
                rf"id=channels_{num}>(.*?)"
                r"(?=<div class='container container-tvguide contentheadercss'|$)",
                html, re.S)
            if not m:
                continue
            seg = m.group(1)
            ul = re.search(r"<ul[^>]*>(.*?)</ul>", seg, re.S)
            if ul:
                seg = ul.group(1)
            for li in re.findall(r"<li[^>]*>(.*?)</li>", seg, re.S):
                t = re.search(r"<p class=title>(.*?)</p>", li, re.S)
                p = re.search(
                    r"data-start='([\d\- :]+)' data-end='([\d\- :]+)'", li)
                if not t or not p:
                    continue
                title = re.sub(r"<[^>]+>", "", t.group(1)).strip()
                start = datetime.strptime(
                    p.group(1), "%Y-%m-%d %H:%M:%S").replace(tzinfo=qatar)
                stop = datetime.strptime(
                    p.group(2), "%Y-%m-%d %H:%M:%S").replace(tzinfo=qatar)
                key = (xid, start, stop, title)
                found[key] = key
    progs = sorted(found.values(), key=lambda x: (x[0], x[1]))
    kept, last = [], {}
    for xid, start, stop, title in progs:
        if xid in last and start < last[xid]:
            continue
        kept.append((xid, start, stop, title))
        last[xid] = stop
    tv = ET.Element("tv")
    for xid in sorted(set(wanted.values())):
        ch = ET.SubElement(tv, "channel", {"id": xid})
        ET.SubElement(ch, "display-name").text = xid
    for xid, start, stop, title in kept:
        pe = ET.SubElement(tv, "programme", {
            "start": start.astimezone(timezone.utc).strftime(
                "%Y%m%d%H%M%S +0000"),
            "stop": stop.astimezone(timezone.utc).strftime(
                "%Y%m%d%H%M%S +0000"),
            "channel": xid})
        ET.SubElement(pe, "title").text = title
    ET.ElementTree(tv).write(out, encoding="utf-8", xml_declaration=True)
    return len(kept)


def grab_alkass(channels_file, out, days):
    """Alkass 官网自抓（shoofapi tv-guide-web.php）：beIN 排期只到
    Alkass Seven，Eight 的 sports#40 在 bein.com 页面不存在。
    官网接口只有当天排期（卡塔尔时间 UTC+3），每天 11:00 班抓当天。"""
    qatar = timezone(timedelta(hours=3))
    ua = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
          "Chrome/120 Safari/537.36")
    wanted = {}
    for c in ET.parse(channels_file).getroot():
        wanted[c.get("site_id")] = c.get("xmltv_id")
    found = {}
    for name, xid in wanted.items():
        url = ("https://shoofapi.alkass.net/Mix/tv-guide-web.php"
               f"?channel_name={name}")
        req = urllib.request.Request(url, headers={"User-Agent": ua})
        data = json.loads(urllib.request.urlopen(req, timeout=60).read())
        for it in data or []:
            title = (it.get("name") or "").strip()
            if not title:
                continue
            start = datetime.strptime(
                it["start_time"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=qatar)
            stop = datetime.strptime(
                it["end_time"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=qatar)
            if it.get("live"):
                title = "Live: " + title
            found[(xid, start, stop, title)] = (xid, start, stop, title)
    progs = sorted(found.values(), key=lambda x: (x[0], x[1]))
    kept, last = [], {}
    for xid, start, stop, title in progs:
        if xid in last and start < last[xid]:
            continue
        kept.append((xid, start, stop, title))
        last[xid] = stop
    tv = ET.Element("tv")
    for xid in sorted(set(wanted.values())):
        ch = ET.SubElement(tv, "channel", {"id": xid})
        ET.SubElement(ch, "display-name").text = xid
    for xid, start, stop, title in kept:
        pe = ET.SubElement(tv, "programme", {
            "start": start.astimezone(timezone.utc).strftime(
                "%Y%m%d%H%M%S +0000"),
            "stop": stop.astimezone(timezone.utc).strftime(
                "%Y%m%d%H%M%S +0000"),
            "channel": xid})
        ET.SubElement(pe, "title").text = title
    ET.ElementTree(tv).write(out, encoding="utf-8", xml_declaration=True)
    return len(kept)


def grab_bein_turk(channels_file, out, days):
    """beinsports.com.tr 官网自抓（Turk 1-4）：digiturk 接口地区封锁 403，
    改抓官网 /yayin-akisi/<rewriteId>/<星期> 页 __NEXT_DATA__ 里的
    listTvGuides（土耳其时间 UTC+3，只有开始时间，结束取下一条开始）。"""
    tr = timezone(timedelta(hours=3))
    ua = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
          "Chrome/120 Safari/537.36")
    day_tags = ["pazartesi", "sali", "carsamba", "persembe",
                "cuma", "cumartesi", "pazar"]  # 周一..周日
    wanted = {}
    for c in ET.parse(channels_file).getroot():
        wanted[c.get("site_id")] = c.get("xmltv_id")
    today = datetime.now(tr).date()
    progs = []
    for rid, xid in wanted.items():
        seen = set()
        for i in range(max(int(days), 2) + 1):
            date = today + timedelta(days=i)
            url = ("https://www.beinsports.com.tr/yayin-akisi/"
                   f"{rid}/{day_tags[date.weekday()]}")
            req = urllib.request.Request(url, headers={"User-Agent": ua})
            html = urllib.request.urlopen(req, timeout=60).read().decode(
                "utf-8", "ignore")
            m = re.search(r'id="__NEXT_DATA__"[^>]*>(.*?)</script>', html, re.S)
            if not m:
                continue
            data = json.loads(m.group(1))["props"]["pageProps"]["data"]
            if data.get("event_date") != date.isoformat():
                continue  # 星期页回的是别周的排期，不收
            items = []
            for g in data.get("listTvGuides", []):
                name = (g.get("name") or "").strip()
                t = g.get("event_time") or ""
                if not name or not re.match(r"\d{2}:\d{2}", t):
                    continue
                start = datetime.strptime(
                    f"{date.isoformat()} {t[:8]}",
                    "%Y-%m-%d %H:%M:%S").replace(tzinfo=tr)
                items.append((start, name))
            items.sort()
            for j, (start, name) in enumerate(items):
                stop = (items[j + 1][0] if j + 1 < len(items)
                        else start + timedelta(hours=2))
                key = (xid, start, stop, name)
                if key not in seen:
                    seen.add(key)
                    progs.append(key)
    progs.sort(key=lambda x: (x[0], x[1]))
    tv = ET.Element("tv")
    for xid in sorted(set(wanted.values())):
        ch = ET.SubElement(tv, "channel", {"id": xid})
        ET.SubElement(ch, "display-name").text = xid
    for xid, start, stop, title in progs:
        pe = ET.SubElement(tv, "programme", {
            "start": start.astimezone(timezone.utc).strftime(
                "%Y%m%d%H%M%S +0000"),
            "stop": stop.astimezone(timezone.utc).strftime(
                "%Y%m%d%H%M%S +0000"),
            "channel": xid})
        ET.SubElement(pe, "title").text = title
    ET.ElementTree(tv).write(out, encoding="utf-8", xml_declaration=True)
    return len(progs)


def grab_starhub(channels_file, out, days):
    """StarHub 节目单自抓：dbghelp/StarHub-TV-EPG 的 starhub.xml
    （tvg-id 是频道号，如 Hub Premier 1 = 221），按映射表换成我们的
    xmltv_id。源文件时间已是 UTC 标注。"""
    wanted = {}
    for c in ET.parse(channels_file).getroot():
        wanted[c.get("site_id")] = c.get("xmltv_id")
    url = ("https://raw.githubusercontent.com/dbghelp/"
           "StarHub-TV-EPG/master/starhub.xml")
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                      "AppleWebKit/537.36 Chrome/120 Safari/537.36"})
    data = urllib.request.urlopen(req, timeout=60).read()
    src = ET.fromstring(data)
    tv = ET.Element("tv")
    for xid in sorted(set(wanted.values())):
        ch = ET.SubElement(tv, "channel", {"id": xid})
        ET.SubElement(ch, "display-name").text = xid
    n = 0
    for p in src.iter("programme"):
        xid = wanted.get(p.get("channel"))
        if not xid:
            continue
        attrs = {"start": p.get("start") or "", "channel": xid}
        if p.get("stop"):
            attrs["stop"] = p.get("stop")
        pe = ET.SubElement(tv, "programme", attrs)
        ET.SubElement(pe, "title").text = (p.findtext("title") or "").strip()
        desc = (p.findtext("desc") or "").strip()
        if desc:
            ET.SubElement(pe, "desc").text = desc
        n += 1
    ET.ElementTree(tv).write(out, encoding="utf-8", xml_declaration=True)
    return n


def grab_tvguide_ie(channels_file, out, days):
    """tvguide.ie 自抓（Premier Sports 爱尔兰版）：whattowatch 是英国版
    节目单（西甲亮点），填进 .ie id 与画面（周六15:00英超）对不上，
    2026-12-27 改爱尔兰站。页面给未来4天，爱尔兰时间（冬令时UTC+0，
    夏令时UTC+1 用 zoneinfo）。只有开始时间，结束取下一条。"""
    try:
        from zoneinfo import ZoneInfo
        tz = ZoneInfo("Europe/Dublin")
    except Exception:
        tz = timezone.utc
    ua = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
          "Chrome/120 Safari/537.36")
    wanted = {}
    for c in ET.parse(channels_file).getroot():
        wanted[c.get("site_id")] = c.get("xmltv_id")
    progs = []
    for slug, xid in wanted.items():
        url = f"https://www.tvguide.ie/channel/{slug}/"
        req = urllib.request.Request(url, headers={"User-Agent": ua})
        html = urllib.request.urlopen(req, timeout=60).read().decode(
            "utf-8", "ignore")
        items = []
        for day in re.finditer(
                r'datetime="(\d{4}-\d{2}-\d{2})"(.*?)(?=<section class="channel-day"|</main>)',
                html, re.S):
            date, seg = day.group(1), day.group(2)
            for it in re.finditer(
                    r'program-time[^>]*>\s*(\d{2}:\d{2})\s*</span>.*?'
                    r'program-title">([^<]+)</span>', seg, re.S):
                start = datetime.strptime(
                    f"{date} {it.group(1)}", "%Y-%m-%d %H:%M").replace(tzinfo=tz)
                title = it.group(2).strip()
                if title:
                    items.append((start, title))
        items = sorted(set(items))
        for j, (start, title) in enumerate(items):
            stop = (items[j + 1][0] if j + 1 < len(items)
                    else start + timedelta(hours=2))
            if stop <= start:
                stop = start + timedelta(hours=1)
            progs.append((xid, start, stop, title))
    progs.sort(key=lambda x: (x[0], x[1]))
    tv = ET.Element("tv")
    for xid in sorted(set(wanted.values())):
        ch = ET.SubElement(tv, "channel", {"id": xid})
        ET.SubElement(ch, "display-name").text = xid
    for xid, start, stop, title in progs:
        pe = ET.SubElement(tv, "programme", {
            "start": start.astimezone(timezone.utc).strftime(
                "%Y%m%d%H%M%S +0000"),
            "stop": stop.astimezone(timezone.utc).strftime(
                "%Y%m%d%H%M%S +0000"),
            "channel": xid})
        ET.SubElement(pe, "title").text = title
    ET.ElementTree(tv).write(out, encoding="utf-8", xml_declaration=True)
    return len(progs)

def run(cmd, cwd=None, timeout=600):
    print("+", " ".join(cmd), flush=True)
    r = subprocess.run(cmd, cwd=cwd, timeout=timeout)
    print("exit", r.returncode, flush=True)
    return r.returncode


def main():
    t0 = time.time()
    channels = sorted(glob.glob(os.path.join(BASE, "channels", "*.channels.xml")))
    print(f"sports epg: {len(channels)} sites")
    if not os.path.isdir(os.path.join(TOOL, "sites")):
        run(["git", "clone", "--depth", "1",
             "https://github.com/iptv-org/epg.git", TOOL], timeout=300)
    if not os.path.isdir(os.path.join(TOOL, "node_modules")):
        run(["npm", "ci", "--ignore-scripts", "--no-audit", "--no-fund"],
            cwd=TOOL, timeout=600)
    extra = os.path.join(BASE, "extra")
    os.makedirs(extra, exist_ok=True)
    ok = fail = 0
    for cf in channels:
        site = os.path.basename(cf)[:-len(".channels.xml")]
        out = os.path.join(extra, site + ".xml")
        try:
            if site == "bein.com":
                n_bein = grab_bein(cf, out, DAYS)
                print(f"bein.com custom grab programmes={n_bein}")
                rc = 0
            elif site == "alkass.net":
                n_alk = grab_alkass(cf, out, DAYS)
                print(f"alkass.net custom grab programmes={n_alk}")
                rc = 0
            elif site == "beinsports.com.tr":
                n_tr = grab_bein_turk(cf, out, DAYS)
                print(f"beinsports.com.tr custom grab programmes={n_tr}")
                rc = 0
            elif site == "tvguide.ie":
                n_ie = grab_tvguide_ie(cf, out, DAYS)
                print(f"tvguide.ie custom grab programmes={n_ie}")
                rc = 0
            elif site == "starhub":
                n_sh = grab_starhub(cf, out, DAYS)
                print(f"starhub custom grab programmes={n_sh}")
                rc = 0
            else:
                rc = run(["npm", "run", "grab", "---",
                          f"--channels={cf}", f"--output={out}",
                          f"--days={DAYS}", "--maxConnections=5"],
                         cwd=TOOL, timeout=150)
        except subprocess.TimeoutExpired:
            print(site, "TIMEOUT")
            rc = -1
        except Exception as e:
            print(site, "FAILED", type(e).__name__, e)
            rc = -1
        n = 0
        if os.path.exists(out):
            with open(out, encoding="utf-8", errors="ignore") as f:
                n = f.read().count("<programme")
        print(f"{site}: rc={rc} programmes={n}")
        if n:
            ok += 1
        else:
            fail += 1
    print(f"grab done ok={ok} fail={fail} {time.time()-t0:.0f}s")
    rc = run([sys.executable, os.path.join(BASE, "sports_epg.py")], timeout=5400)
    if rc != 0:
        print("sports_epg.py failed")
        return rc
    if os.environ.get("GITHUB_ACTIONS") == "true":
        run(["git", "config", "user.name", "github-actions[bot]"], cwd=ROOT)
        run(["git", "config", "user.email",
             "github-actions[bot]@users.noreply.github.com"], cwd=ROOT)
        run(["git", "add", "sports/sports-epg-zh.xml.gz", "sports/stats.json",
             "sports/translate_cache.json"], cwd=ROOT)
        r = subprocess.run(["git", "diff", "--cached", "--quiet"], cwd=ROOT)
        if r.returncode != 0:
            run(["git", "commit", "-m",
                 "Update sports EPG zh " + time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime())],
                cwd=ROOT)
            for attempt in range(3):
                if run(["git", "push"], cwd=ROOT, timeout=300) == 0:
                    break
                # 期间有人推了新提交：rebase 后重试
                print(f"push rejected, pull --rebase retry {attempt + 1}")
                run(["git", "pull", "--rebase"], cwd=ROOT, timeout=300)
        else:
            print("sports outputs unchanged, no commit")
    print(f"sports epg total {time.time()-t0:.0f}s")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:
        print(f"sports epg FAILED (isolated): {type(e).__name__}: {e}")
        sys.exit(0)
