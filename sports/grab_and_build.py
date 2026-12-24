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
import subprocess
import sys
import time

BASE = os.path.dirname(os.path.abspath(__file__))          # sports/
ROOT = os.path.dirname(BASE)                               # repo root
TOOL = os.environ.get("EPG_TOOL_DIR", "/tmp/iptv-org-epg")
DAYS = os.environ.get("SPORTS_EPG_DAYS", "2")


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
