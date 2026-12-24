#!/usr/bin/env python3
"""体育 EPG 每日步：iptv-org/epg 按站抓取 -> sports/extra/*.xml ->
sports_epg.py 合并翻译 -> GitHub Actions 里自己提交成品。

由 epg_all.py 末尾调用（现有 epg-all.yml 每天北京时间 11:00 跑），
不用单独 workflow。任何一步失败只打日志，不拖垮主 EPG 管线。
本地手动跑：python3 sports/grab_and_build.py（不自动 git push，
只有 GITHUB_ACTIONS=true 时才提交推送）。
"""
import glob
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
            else:
                rc = run(["npm", "run", "grab", "---",
                          f"--channels={cf}", f"--output={out}",
                          f"--days={DAYS}", "--maxConnections=5"],
                         cwd=TOOL, timeout=150)
        except subprocess.TimeoutExpired:
            print(site, "TIMEOUT")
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
    rc = run([sys.executable, os.path.join(BASE, "sports_epg.py")], timeout=1800)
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
