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
    # epgshare 等源 urllib 直读会 IncompleteRead（curl 正常）：先 urllib
    # 重试，失败再 curl 兜底（GitHub runner 与本地都有 curl）
    last = None
    for attempt in range(2):
        try:
            req = urllib.request.Request(url, headers={
                "User-Agent": UA, "Accept-Encoding": "identity"})
            with urllib.request.urlopen(req, timeout=90) as r:
                data = r.read()
            break
        except Exception as e:
            last = e
            time.sleep(2 * (attempt + 1))
    else:
        import subprocess
        r = subprocess.run(["curl", "-sL", "--max-time", "120",
                            "-A", UA, url], capture_output=True)
        if r.returncode != 0 or not r.stdout:
            raise last
        data = r.stdout
    if url.endswith(".gz") and data[:2] == b"\x1f\x8b":
        data = gzip.decompress(data)
    return data


def parse_guide(data, wanted):
    """返回 (channel_ids, programmes) 只留 wanted 频道。

    流式解析：xmltvfr 等源解压后 150MB，整树解析吃 1GB+ 内存。
    """
    import io
    chans = set()
    progs = []
    for _event, p in ET.iterparse(io.BytesIO(data), events=("end",)):
        if p.tag == "channel":
            if p.get("id") in wanted:
                chans.add(p.get("id"))
            p.clear()
            continue
        if p.tag != "programme":
            continue
        if p.get("channel") in wanted:
            title = p.findtext("title") or ""
            # 光抓标题不够，简介/副标题一起抓（2026-12-27 用户定）：
            # APTV 看不到简介，Emby 能看简介，所以简介完整保留输出，
            # 同时把简介/副标题里的对阵补进标题给 APTV 看。
            # tvpassport 等源标题是泛称（Baloncesto NBA），对阵在 sub-title
            sub = (p.findtext("sub-title") or "").strip()
            desc = p.findtext("desc") or ""
            # DAZN 官方等源标题是泛称赛事名（Liga Europa / Italian
            # Serie A Soccer），对阵在 sub-title（EpisodeTitle）里，
            # 写法是「Real Sociedad x Torreense」「Milan - Como」，
            # 简介只有球场。只认 vs/@ 会把对阵丢掉（2026-12-27
            # 用户指出 DAZN 节目单看不出谁打谁）。sub-title 是具体
            # 一集/一场时拼进标题，简介原样保留供 Emby 显示；
            # 没简介时用 sub-title 兜底简介，不让信息丢。
            if (sub and len(sub) <= 80 and sub.lower() not in title.lower()
                    and not re.match(r"(?i)(ep\.?|episode|part|folge|"
                                     r"第?\s*\d+\s*[集期回]?)$", sub)):
                _sub_matchup = re.search(
                    r"\bvs\.?\b|@|对阵|\s[xX]\s|\s[-–—]\s", sub)
                _title_matchup = re.search(
                    r"\bvs\.?\b|@|对阵|\s[xX]\s|\s[-–—]\s", title)
                if _sub_matchup and not _title_matchup:
                    title = f"{title.strip()}: {sub}" if title.strip() else sub
                elif (len(title.strip()) <= 45
                        and title.strip().lower() not in sub.lower()):
                    title = f"{title.strip()}: {sub}" if title.strip() else sub
                if not desc.strip():
                    desc = sub
            # TSN 等源标题是泛称（Live: NBA Basketball），对阵在简介
            # 「The Knicks host the Spurs in ...」/「X vs. Y」里，
            # 拼进标题才看得出打谁（不只 Live: 泛称，短标题都适用）
            if (len(title.strip()) <= 50 and not re.search(
                    r"\bvs\.?\b|@|对阵", title)
                    and not re.search(r"news|studio|magazine|show",
                                      title, re.I)):
                m = re.match(r"The (.+?) host the (.+?) in\b", desc.strip())
                if m and len(m.group(1)) <= 40 and len(m.group(2)) <= 40:
                    title = f"{title.strip()}: {m.group(2)} vs {m.group(1)}"
                else:
                    m = re.search(
                        r"\b([A-Z][\w.'-]+(?: [A-Z][\w.'-]+){0,3}) vs\.? "
                        r"([A-Z][\w.'-]+(?: [A-Z][\w.'-]+){0,3})\b",
                        desc.strip()[:200])
                    if m and m.group(1).split()[0].lower() not in title.lower() \
                            and m.group(2).split()[0].lower() not in title.lower():
                        title = f"{title.strip()}: {m.group(1)} vs {m.group(2)}"
            cats = " / ".join((c.text or "").strip()
                               for c in p.findall("category") if c.text)
            progs.append({
                "channel": p.get("channel"),
                "start": p.get("start"),
                "stop": p.get("stop"),
                "title": title.strip(),
                "desc": desc.strip(),
                "sub": sub,
                "cat": cats,
            })
        p.clear()
    return chans, progs


def is_chinese(text):
    return bool(re.search(r"[\u4e00-\u9fff]", text))


# 队名/赛事术语表：机翻常把队名留英文（如 Shanghai Shenhua），
# 输出时统一替换为常用中文名。拿不准的专名不收录、保留原文。
TEAM_GLOSSARY = {
    # 赛事
    "AFC Champions League Elite": "亚冠精英联赛",
    "AFC Champions League Two": "亚冠二级联赛",
    "AFC Champions League": "亚冠联赛",
    "English Premier League": "英超联赛",
    "Premier League": "英超",
    "UEFA Champions League": "欧冠联赛",
    "Champions League": "欧冠联赛",
    "UEFA Europa League": "欧联杯",
    "Europa League": "欧联杯",
    "UEFA Conference League": "欧协联",
    "Conference League": "欧协联",
    "French Cup": "法国杯",
    "Coupe de France": "法国杯",
    "LaLiga": "西甲",
    "La Liga": "西甲",
    "Ligue 1": "法甲",
    "Serie A": "意甲",
    "Bundesliga": "德甲",
    "Saudi Pro League": "沙特联赛",
    "Turkish Super League": "土耳其超级联赛",
    "Super Lig": "土耳其超级联赛",
    "Süper Lig": "土耳其超级联赛",
    # 英超/英格兰
    "Manchester City": "曼城", "Manchester United": "曼联",
    "Liverpool": "利物浦", "Arsenal": "阿森纳", "Chelsea": "切尔西",
    "Tottenham Hotspur": "热刺", "Tottenham": "热刺",
    "Newcastle United": "纽卡斯尔联", "Aston Villa": "阿斯顿维拉",
    "Brighton & Hove Albion": "布莱顿", "Brighton": "布莱顿",
    "West Ham United": "西汉姆联", "West Ham": "西汉姆联",
    "Everton": "埃弗顿", "Fulham": "富勒姆",
    "Crystal Palace": "水晶宫", "Brentford": "布伦特福德",
    "AFC Bournemouth": "伯恩茅斯", "Bournemouth": "伯恩茅斯",
    "Wolverhampton Wanderers": "狼队", "Wolves": "狼队",
    "Nottingham Forest": "诺丁汉森林", "Leicester City": "莱斯特城",
    "Leeds United": "利兹联", "Sunderland": "桑德兰",
    "Burnley": "伯恩利", "Hull City": "赫尔城",
    "Coventry City": "考文垂", "Ipswich Town": "伊普斯维奇",
    "Southampton": "南安普顿", "Sheffield United": "谢菲联",
    "Middlesbrough": "米德尔斯堡", "Blackburn Rovers": "布莱克本",
    "Stoke City": "斯托克城", "Watford": "沃特福德",
    "Norwich City": "诺维奇", "West Bromwich Albion": "西布朗",
    "Birmingham City": "伯明翰", "Derby County": "德比郡",
    "Preston North End": "普雷斯顿", "Swansea City": "斯旺西",
    "Cardiff City": "卡迪夫城", "Fleetwood Town": "弗利特伍德",
    "Fleetwood": "弗利特伍德", "Lincoln Red Imps": "林肯红魔",
    # 西甲/西班牙
    "Real Madrid": "皇家马德里", "Barcelona": "巴塞罗那",
    "Atlético de Madrid": "马德里竞技", "Atletico Madrid": "马德里竞技",
    "Atlético Madrid": "马德里竞技",
    "Sevilla": "塞维利亚", "Real Sociedad": "皇家社会",
    "Villarreal": "比利亚雷亚尔", "Real Betis": "皇家贝蒂斯",
    "Athletic Bilbao": "毕尔巴鄂竞技", "Athletic Club": "毕尔巴鄂竞技",
    "Valencia": "巴伦西亚", "Girona": "赫罗纳", "Osasuna": "奥萨苏纳",
    "Getafe": "赫塔费", "Celta de Vigo": "塞尔塔", "Celta Vigo": "塞尔塔",
    "Mallorca": "马略卡", "Rayo Vallecano": "巴列卡诺",
    "Las Palmas": "拉斯帕尔马斯", "Alavés": "阿拉维斯",
    "Espanyol": "西班牙人", "Elche": "埃尔切", "Levante": "莱万特",
    "Real Oviedo": "皇家奥维耶多",
    "Deportivo de A Coruña": "拉科鲁尼亚", "Deportivo La Coruña": "拉科鲁尼亚",
    "Racing de Santander": "桑坦德竞技", "Málaga": "马拉加",
    "Real Zaragoza": "萨拉戈萨", "Sporting Gijón": "希洪竞技",
    "Cadiz": "加的斯", "Cádiz": "加的斯",
    # 法甲/法国
    "Paris Saint-Germain": "巴黎圣日耳曼", "Paris SG": "巴黎圣日耳曼",
    "PSG": "巴黎圣日耳曼", "Paris FC": "巴黎FC",
    "Marseille": "马赛", "Monaco": "摩纳哥", "Lille": "里尔",
    "Lyon": "里昂", "Nice": "尼斯", "Lens": "朗斯", "Rennes": "雷恩",
    "Toulouse": "图卢兹", "Nantes": "南特", "Strasbourg": "斯特拉斯堡",
    "Brest": "布雷斯特", "Lorient": "洛里昂", "Auxerre": "欧塞尔",
    "Havre AC": "勒阿弗尔", "Le Havre": "勒阿弗尔", "Angers": "昂热",
    "Metz": "梅斯", "Troyes": "特鲁瓦", "Clermont": "克莱蒙",
    "Montpellier": "蒙彼利埃", "Nancy": "南锡", "Sochaux": "索肖",
    "Red Star": "红星", "Le Mans": "勒芒", "Nîmes": "尼姆",
    "Saint-Étienne": "圣埃蒂安", "Saint Etienne": "圣埃蒂安",
    "Bordeaux": "波尔多", "Limoges": "利摩日",
    # 意甲/意大利
    "Inter Milan": "国际米兰", "AC Milan": "AC米兰",
    "Juventus": "尤文图斯", "Napoli": "那不勒斯", "Roma": "罗马",
    "Lazio": "拉齐奥", "Atalanta": "亚特兰大", "Fiorentina": "佛罗伦萨",
    "Bologna": "博洛尼亚", "Torino": "都灵", "Udinese": "乌迪内斯",
    "Genoa": "热那亚", "Cagliari": "卡利亚里", "Verona": "维罗纳",
    "Lecce": "莱切", "Parma": "帕尔马", "Como": "科莫",
    "Empoli": "恩波利", "Monza": "蒙扎", "Venezia": "威尼斯",
    "Sassuolo": "萨索洛", "Pisa": "比萨", "Cremonese": "克雷莫内塞",
    # 德甲/德国
    "Bayern Munich": "拜仁慕尼黑", "Bayern München": "拜仁慕尼黑",
    "Borussia Dortmund": "多特蒙德", "Dortmund": "多特蒙德",
    "Bayer Leverkusen": "勒沃库森", "Leverkusen": "勒沃库森",
    "RB Leipzig": "莱比锡", "VfB Stuttgart": "斯图加特",
    "Stuttgart": "斯图加特", "Eintracht Frankfurt": "法兰克福",
    "Frankfurt": "法兰克福", "Wolfsburg": "沃尔夫斯堡",
    "Freiburg": "弗赖堡", "Hoffenheim": "霍芬海姆", "Mainz": "美因茨",
    "Augsburg": "奥格斯堡", "Borussia Mönchengladbach": "门兴格拉德巴赫",
    "Werder Bremen": "不来梅", "Union Berlin": "柏林联合",
    "Heidenheim": "海登海姆", "St. Pauli": "圣保利",
    "Cologne": "科隆", "Hamburger SV": "汉堡", "Schalke": "沙尔克",
    # 亚洲/亚冠
    "Shanghai Shenhua": "上海申花", "Shanghai Port": "上海海港",
    "Beijing Guoan": "北京国安", "Shandong Taishan": "山东泰山",
    "Chengdu Rongcheng": "成都蓉城", "Zhejiang FC": "浙江队",
    "Wuhan Three Towns": "武汉三镇",
    "Tianjin Jinmen Tiger": "天津津门虎",
    "Changchun Yatai": "长春亚泰", "Henan FC": "河南队",
    "Qingdao Hainiu": "青岛海牛", "Shenzhen Peng City": "深圳新鹏城",
    "Tampines Rovers": "淡滨尼流浪", "Lion City Sailors": "狮城水手",
    "Johor Darul Ta'zim": "柔佛DT", "Buriram United": "武里南联",
    "BG Pathum United": "巴吞联", "Port FC": "泰港",
    "Kashima Antlers": "鹿岛鹿角", "Gamba Osaka": "大阪钢巴",
    "Vissel Kobe": "神户胜利船", "Kawasaki Frontale": "川崎前锋",
    "Yokohama F. Marinos": "横滨水手", "Urawa Red Diamonds": "浦和红钻",
    "Kyoto Sanga": "京都不死鸟", "Kashiwa Reysol": "柏太阳神",
    "FC Machida Zelvia": "町田泽维亚", "Jeonbuk Hyundai Motors": "全北现代",
    "Jeonbuk": "全北现代", "Ulsan HD": "蔚山现代", "Ulsan Hyundai": "蔚山现代",
    "Pohang Steelers": "浦项制铁", "FC Seoul": "首尔FC",
    "Daejeon Hanacitizen": "大田韩亚市民",
    "Al Hilal SC": "苏丹新月", "Al Hilal": "利雅得新月",
    "Al Nassr Club": "利雅得胜利", "Al Nassr": "利雅得胜利",
    "Al Ittihad Club": "吉达联合", "Al Ittihad": "吉达联合",
    "Al Ahli Saudi": "吉达国民", "Al Ahli": "吉达国民",
    "Al Qadsiah Club": "卡迪西亚", "Al Qadsiah": "卡迪西亚",
    "Al Taawoun": "布赖代合作", "Al Sadd": "萨德",
    "Al Duhail": "杜海勒", "Al Rayyan SC": "赖扬", "Al Rayyan": "赖扬",
    "Al Gharafa": "加拉法", "Al Ain FC": "艾因", "Al Ain": "艾因",
    "Al Wasl FC": "迪拜瓦斯尔", "Al Wasl": "迪拜瓦斯尔",
    "Shabab Al Ahli": "迪拜青年国民", "Pakhtakor": "棉农",
    "Esteghlal FC": "德黑兰独立", "Esteghlal": "德黑兰独立",
    "Persepolis": "德黑兰胜利", "Tractor": "大不里士拖拉机",
    "Melbourne Victory": "墨尔本胜利", "Sydney FC": "悉尼FC",
    "Adelaide United": "阿德莱德联", "Newcastle Jets": "纽卡斯尔喷气机",
    "Wellington Phoenix": "惠灵顿凤凰", "Tai Po FC": "大埔",
    "Kitchee": "杰志", "East Bengal FC": "东孟加拉",
    "Al Shorta": "巴格达警察", "Air Force SC": "空军俱乐部",
    "Al Hussein": "侯赛因", "Al Faisaly": "费萨里",
    "Al Shamal": "沙马尔", "Al Wahda FC": "阿布扎比统一",
    "Kuwait SC": "科威特SC", "Al Seeb Club": "锡卜",
    "Al Nahda Club": "纳赫达", "PFC Neftchi": "费尔干纳纳夫巴霍",
    "Cong An Ha Noi": "河内公安", "The Cong": "军队体工",
    "Viettel": "越南电信", "Phnom Penh Crown": "金边皇冠",
    "Preah Khan Reach Svay Rieng": "柴桢",
    "Kuching City FC": "古晋城",
    # 中东/非洲
    "Al Ahly FC": "开罗国民", "Zamalek": "扎马雷克",
    "Pyramids FC": "金字塔", "Raja CA": "卡萨布兰卡拉贾",
    "Wydad AC": "卡萨布兰卡竞技", "MC Alger": "阿尔及尔青年",
    "USM Alger": "阿尔及尔USM", "Belouizdad": "贝卢伊兹达德",
    "Espérance de Tunis": "突尼斯希望", "Club Africain": "突尼斯非洲人",
    "CS Sfaxien": "斯法克斯", "RS Berkane": "贝尔卡内",
    "AS FAR": "拉巴特皇家军", "Mamelodi Sundowns": "马梅洛迪日落",
    "Young Africans": "青年非洲人", "Azam FC": "阿扎姆",
    "Al Ahli Tripoli": "的黎波里国民",
    "Atlético Petroleos": "罗安达石油", "AS Maniema Union": "马涅马联盟",
    "Durban City FC": "德班城", "Simba SC": "辛巴",
    # 土耳其/欧洲其他
    "Beşiktaş": "贝西克塔斯", "Fenerbahçe": "费内巴切",
    "Galatasaray": "加拉塔萨雷", "Trabzonspor": "特拉布宗体育",
    "Çaykur Rizespor": "里泽体育", "Kasımpaşa": "卡斯帕萨",
    # 土耳其版 beIN 节目单（beinsports.com.tr）队名与通用词
    "Samsunspor": "萨姆松体育", "Antalyaspor": "安塔利亚体育",
    "Kayserispor": "开塞利体育", "Konyaspor": "科尼亚体育",
    "T. Konyaspor": "科尼亚体育", "Alanyaspor": "阿拉尼亚体育",
    "C. Alanyaspor": "阿拉尼亚体育", "Gaziantep FK": "加济安泰普",
    "Eyüpspor": "埃于普体育", "Başakşehir FK": "巴沙克谢希尔",
    "Başakşehir": "巴沙克谢希尔", "Göztepe": "哥兹塔比",
    "Gençlerbirliği": "青年联合", "Kocaelispor": "科贾埃利体育",
    "Sivasspor": "锡瓦斯体育", "Bursaspor": "布尔萨体育",
    "Boluspor": "博卢体育", "İstanbulspor": "伊斯坦布尔体育",
    "Ümraniyespor": "于姆拉尼耶体育", "Pendikspor": "彭迪克体育",
    "Sarıyer": "萨勒耶尔", "Bandırmaspor": "班德尔马体育",
    "Manisa FK": "马尼萨", "Erzurumspor FK": "埃尔祖鲁姆体育",
    "Erzurumspor": "埃尔祖鲁姆体育", "Amedspor": "阿梅德体育",
    "F. Karagümrük": "卡拉古鲁克", "Karagümrük": "卡拉古鲁克",
    "Ç. Rizespor": "里泽体育", "Rizespor": "里泽体育",
    "A. Çorum FK": "乔鲁姆", "Çorum FK": "乔鲁姆",
    "A. Keçiörengücü": "凯奇奥伦力量", "Keçiörengücü": "凯奇奥伦力量",
    "Mardin 1969": "马尔丁1969", "Muğlaspor": "穆拉体育",
    "Vanspor FK": "凡体育", "Igdır FK": "厄德尔", "Iğdır FK": "厄德尔",
    "E. Erokspor": "埃罗克体育", "Erokspor": "埃罗克体育",
    "Batman P.": "巴特曼石油体育", "Batman Petrolspor": "巴特曼石油体育",
    "Bodrum FK": "博德鲁姆", "Marsilya": "马赛",
    "Man City": "曼城", "Man Utd": "曼联", "C. Palace": "水晶宫",
    "Newcastle": "纽卡斯尔联", "Nott'm Forest": "诺丁汉森林",
    "Leeds": "利兹联", "Coventry": "考文垂", "Ipswich": "伊普斯维奇",
    "Maç Özetleri": "比赛集锦", "Haftanın Golleri": "本周进球",
    "Maç Önü": "赛前节目", "Maç Sonu": "赛后节目",
    "İlk Yarının Ardından": "半程回顾", "Coupe De France": "法国杯",
    "TFF 1.Lig": "土耳其甲级联赛", "Tff 1.lig": "土耳其甲级联赛",
    "Panathinaikos": "帕纳辛奈科斯", "Olympiacos": "奥林匹亚科斯",
    "Benfica": "本菲卡", "Lisboa e Benfica": "本菲卡",
    "Sporting CP": "葡萄牙体育", "Porto": "波尔图",
    "Ajax": "阿贾克斯", "PSV": "埃因霍温", "Feyenoord": "费耶诺德",
    "Celtic": "凯尔特人", "Rangers": "流浪者",
    "Nordsjælland": "北西兰", "Midtjylland": "中日德兰",
    "KuPS": "库奥皮奥", "Hajduk Split": "哈伊杜克",
    # NBA
    "LA Lakers": "洛杉矶湖人", "Los Angeles Lakers": "洛杉矶湖人",
    "Boston Celtics": "波士顿凯尔特人", "Golden State Warriors": "金州勇士",
    "Golden State": "金州", "Chicago Bulls": "芝加哥公牛",
    "Miami Heat": "迈阿密热火", "New York Knicks": "纽约尼克斯",
    "Brooklyn Nets": "布鲁克林篮网", "LA Clippers": "洛杉矶快船",
    "Phoenix Suns": "菲尼克斯太阳", "Dallas Mavericks": "达拉斯独行侠",
    "Denver Nuggets": "丹佛掘金", "Milwaukee Bucks": "密尔沃基雄鹿",
    "Philadelphia 76ers": "费城76人", "Toronto Raptors": "多伦多猛龙",
    "Houston Rockets": "休斯敦火箭", "San Antonio Spurs": "圣安东尼奥马刺",
    "Oklahoma City Thunder": "俄克拉荷马城雷霆",
    "Minnesota Timberwolves": "明尼苏达森林狼",
    "Memphis Grizzlies": "孟菲斯灰熊", "New Orleans Pelicans": "新奥尔良鹈鹕",
    "Sacramento Kings": "萨克拉门托国王", "Utah Jazz": "犹他爵士",
    "Portland Trail Blazers": "波特兰开拓者",
    "Washington Wizards": "华盛顿奇才", "Charlotte Hornets": "夏洛特黄蜂",
    "Atlanta Hawks": "亚特兰大老鹰", "Cleveland Cavaliers": "克利夫兰骑士",
    "Detroit Pistons": "底特律活塞", "Indiana Pacers": "印第安纳步行者",
    "Orlando Magic": "奥兰多魔术",
    "Oklahoma City": "俄克拉荷马城", "San Antonio": "圣安东尼奥",
    "New York": "纽约", "Philadelphia": "费城", "Denver": "丹佛",
    "Miami": "迈阿密", "Boston": "波士顿", "Minnesota": "明尼苏达",
    "Detroit": "底特律", "Charlotte": "夏洛特", "Atlanta": "亚特兰大",
    # NFL
    "Kansas City Chiefs": "堪萨斯城酋长", "Philadelphia Eagles": "费城老鹰",
    "Dallas Cowboys": "达拉斯牛仔", "New England Patriots": "新英格兰爱国者",
    "Green Bay Packers": "绿湾包装工", "Pittsburgh Steelers": "匹兹堡钢人",
    "Baltimore Ravens": "巴尔的摩乌鸦", "Buffalo Bills": "布法罗比尔",
    "Miami Dolphins": "迈阿密海豚", "New York Jets": "纽约喷气机",
    "Denver Broncos": "丹佛野马", "Las Vegas Raiders": "拉斯维加斯突袭者",
    "Los Angeles Chargers": "洛杉矶闪电", "San Francisco 49ers": "旧金山49人",
    "Seattle Seahawks": "西雅图海鹰", "Los Angeles Rams": "洛杉矶公羊",
    "Arizona Cardinals": "亚利桑那红雀", "Minnesota Vikings": "明尼苏达维京人",
    "Chicago Bears": "芝加哥熊", "Detroit Lions": "底特律雄狮",
    "New Orleans Saints": "新奥尔良圣徒", "Tampa Bay Buccaneers": "坦帕湾海盗",
    "Atlanta Falcons": "亚特兰大猎鹰", "Carolina Panthers": "卡罗来纳黑豹",
    "Washington Commanders": "华盛顿指挥官", "New York Giants": "纽约巨人",
    "Cleveland Browns": "克利夫兰布朗", "Cincinnati Bengals": "辛辛那提猛虎",
    "Indianapolis Colts": "印第安纳波利斯小马", "Tennessee Titans": "田纳西泰坦",
    "Jacksonville Jaguars": "杰克逊维尔美洲虎", "Houston Texans": "休斯敦德州人",
    # 南美/解放者杯
    "Palmeiras": "帕尔梅拉斯", "Cerro Porteño": "波特诺山丘",
    "Flamengo": "弗拉门戈", "Fluminense": "弗鲁米嫩塞",
    "Botafogo": "博塔弗戈", "São Paulo": "圣保罗",
    "Corinthians": "科林蒂安", "Grêmio": "格雷米奥",
    "River Plate": "河床", "Boca Juniors": "博卡青年",
    "Racing Club": "阿韦亚内达竞技", "Independiente": "独立队",
    "Estudiantes": "拉普拉塔大学生", "Rosario Central": "罗萨里奥中央",
    "Vélez Sarsfield": "萨斯菲尔德", "Peñarol": "佩纳罗尔",
    "Olimpia": "奥林匹亚", "Libertad": "自由队",
    "Atlético Nacional": "国民竞技", "Millonarios": "百万富翁",
    "América de Cali": "卡利美洲", "LDU Quito": "基多大学",
    "Belgrano": "贝尔格拉诺", "Atlético Mineiro": "米内罗竞技",
    # 阿根廷甲级联赛（TNT Sports Premium Argentina / ESPN Premium 排期）
    "Boca Jrs.": "博卡青年", "San Lorenzo": "圣洛伦索",
    "Huracán": "飓风队", "Talleres (Cba.)": "塔列雷斯",
    "Instituto": "科尔多瓦学院", "Aldosivi": "阿尔多西维",
    "Central Córdoba": "圣地亚哥中央科尔多瓦", "Unión": "圣菲联合",
    "Sarmiento": "萨米恩托", "Platense": "普拉滕斯",
    "Argentinos Jrs.": "阿根廷青年人", "Atl. Tucumán": "图库曼竞技",
    "Banfield": "班菲尔德", "Lanús": "拉努斯",
    "Ind. Rivadavia": "里瓦达维亚独立",
    "Estudiantes (RC)": "里奥夸尔托大学生",
    "Estudiantes (LP)": "拉普拉塔大学生",
    "Barracas Central": "巴拉卡斯中央",
    "Cruzeiro": "克鲁塞罗", "Internacional": "南里奥格兰德国际",
    # MLS/墨西哥
    "Inter Miami": "迈阿密国际", "LA Galaxy": "洛杉矶银河",
    "Los Angeles FC": "洛杉矶FC", "New York City FC": "纽约城",
    "Seattle Sounders": "西雅图海湾人", "Atlanta United": "亚特兰大联",
    "Toronto FC": "多伦多FC", "Vancouver Whitecaps": "温哥华白帽",
    "Portland Timbers": "波特兰伐木工", "Austin FC": "奥斯汀FC",
    "Columbus Crew": "哥伦布机员", "FC Cincinnati": "辛辛那提FC",
    "Orlando City": "奥兰多城", "Nashville SC": "纳什维尔SC",
    "Charlotte FC": "夏洛特FC", "Chicago Fire": "芝加哥火焰",
    "Houston Dynamo": "休斯敦迪纳摩", "Real Salt Lake": "皇家盐湖城",
    "Colorado Rapids": "科罗拉多急流", "FC Dallas": "达拉斯FC",
    "Minnesota United": "明尼苏达联",
    "New England Revolution": "新英格兰革命",
    "Philadelphia Union": "费城联合", "New York Red Bulls": "纽约红牛",
    "Club América": "墨西哥美洲", "Cruz Azul": "蓝十字",
    "Pumas UNAM": "墨西哥美洲狮", "Tigres UANL": "老虎队",
    "Monterrey": "蒙特雷", "Toluca": "托卢卡", "Pachuca": "帕丘卡",
    "Santos Laguna": "桑托斯拉古纳", "Atlas": "阿特拉斯",
    "Necaxa": "内卡萨", "Tijuana": "蒂华纳", "Puebla": "普埃布拉",
    # 国家队（常见）
    "Spain": "西班牙", "Argentina": "阿根廷", "France": "法国",
    "Germany": "德国", "Italy": "意大利", "Portugal": "葡萄牙",
    "Netherlands": "荷兰", "Belgium": "比利时", "Croatia": "克罗地亚",
    "Brazil": "巴西", "Uruguay": "乌拉圭", "Colombia": "哥伦比亚",
    "Mexico": "墨西哥", "Japan": "日本", "South Korea": "韩国",
    "Australia": "澳大利亚", "Morocco": "摩洛哥", "Senegal": "塞内加尔",
    "Nigeria": "尼日利亚", "Cameroon": "喀麦隆", "Ghana": "加纳",
    "England": "英格兰", "Scotland": "苏格兰", "Wales": "威尔士",
    "USA": "美国", "United States": "美国", "Canada": "加拿大",
    "China": "中国", "Qatar": "卡塔尔", "Iran": "伊朗", "Iraq": "伊拉克",
    "Uzbekistan": "乌兹别克斯坦", "Saudi Arabia": "沙特阿拉伯",
    "United Arab Emirates": "阿联酋", "Tunisia": "突尼斯",
    "Egypt": "埃及", "Algeria": "阿尔及利亚", "Denmark": "丹麦",
    "Sweden": "瑞典", "Norway": "挪威", "Austria": "奥地利",
    "Switzerland": "瑞士", "Poland": "波兰", "Ukraine": "乌克兰",
    "Turkey": "土耳其", "Türkiye": "土耳其", "Greece": "希腊",
    "Czechia": "捷克", "Czech Republic": "捷克", "Serbia": "塞尔维亚",
    "Chile": "智利", "Peru": "秘鲁", "Ecuador": "厄瓜多尔",
    "Paraguay": "巴拉圭", "Bolivia": "玻利维亚", "Venezuela": "委内瑞拉",
    "New Zealand": "新西兰", "India": "印度", "Thailand": "泰国",
    "Vietnam": "越南", "Indonesia": "印度尼西亚", "Malaysia": "马来西亚",
    "Philippines": "菲律宾", "Singapore": "新加坡",
    "South Africa": "南非", "Costa Rica": "哥斯达黎加",
    "Panama": "巴拿马", "Honduras": "洪都拉斯", "Jamaica": "牙买加",
    "Iceland": "冰岛", "Ireland": "爱尔兰", "Finland": "芬兰",
    "Hungary": "匈牙利", "Romania": "罗马尼亚", "Slovakia": "斯洛伐克",
    "Slovenia": "斯洛文尼亚", "Albania": "阿尔巴尼亚",
    "Israel": "以色列", "Palestine": "巴勒斯坦", "Lebanon": "黎巴嫩",
    "Syria": "叙利亚", "Oman": "阿曼", "Bahrain": "巴林",
    "Kuwait": "科威特", "Kyrgyzstan": "吉尔吉斯斯坦",
    "Tajikistan": "塔吉克斯坦", "Turkmenistan": "土库曼斯坦",
    "Afghanistan": "阿富汗", "Bangladesh": "孟加拉国",
    "Sri Lanka": "斯里兰卡", "Nepal": "尼泊尔", "Myanmar": "缅甸",
    "Cambodia": "柬埔寨", "Laos": "老挝", "Hong Kong": "中国香港",
    "Chinese Taipei": "中国台北", "North Korea": "朝鲜",
    "Mongolia": "蒙古", "Mali": "马里", "Zambia": "赞比亚",
    "Angola": "安哥拉", "Gabon": "加蓬", "Benin": "贝宁",
    "Mozambique": "莫桑比克", "Zimbabwe": "津巴布韦",
    "Uganda": "乌干达", "Tanzania": "坦桑尼亚",
    "Ivory Coast": "科特迪瓦", "Côte d'Ivoire": "科特迪瓦",
    "Guinea": "几内亚", "Burkina Faso": "布基纳法索",
    # 网球球员（机翻会把 Sinner 译成「罪人」等，全名+常见姓氏都收）
    "Jannik Sinner": "辛纳", "Sinner": "辛纳",
    "Carlos Alcaraz": "阿尔卡拉斯", "Alcaraz": "阿尔卡拉斯",
    "Novak Djokovic": "德约科维奇", "Djokovic": "德约科维奇",
    "Rafael Nadal": "纳达尔", "Nadal": "纳达尔",
    "Roger Federer": "费德勒", "Federer": "费德勒",
    "Daniil Medvedev": "梅德韦杰夫", "Medvedev": "梅德韦杰夫",
    "Alexander Zverev": "兹维列夫", "Zverev": "兹维列夫",
    "Andrey Rublev": "卢布列夫", "Rublev": "卢布列夫",
    "Taylor Fritz": "弗里茨", "Fritz": "弗里茨", "Casper Ruud": "鲁德", "Ruud": "鲁德",
    "Stefanos Tsitsipas": "西西帕斯", "Tsitsipas": "西西帕斯",
    "Matteo Berrettini": "贝雷蒂尼", "Berrettini": "贝雷蒂尼",
    "Lorenzo Musetti": "穆塞蒂", "Musetti": "穆塞蒂",
    "Holger Rune": "鲁内", "Alex de Minaur": "德米纳尔",
    "De Minaur": "德米纳尔", "Grigor Dimitrov": "迪米特洛夫",
    "Dimitrov": "迪米特洛夫", "Hubert Hurkacz": "胡尔卡奇",
    "Hurkacz": "胡尔卡奇", "Tommy Paul": "汤米·保罗",
    "Ben Shelton": "谢尔顿", "Shelton": "谢尔顿",
    "Frances Tiafoe": "蒂亚福", "Tiafoe": "蒂亚福",
    "Jack Draper": "德雷珀", "Draper": "德雷珀",
    "Felix Auger-Aliassime": "阿利亚西姆", "Auger-Aliassime": "阿利亚西姆",
    "Félix Auger-Aliassime": "阿利亚西姆",
    "Ugo Humbert": "安贝尔", "Humbert": "安贝尔",
    "Karen Khachanov": "卡恰诺夫", "Khachanov": "卡恰诺夫",
    "Jiri Lehecka": "莱赫奇卡", "Lehecka": "莱赫奇卡",
    "Alejandro Davidovich Fokina": "达维多维奇·福基纳",
    "Davidovich Fokina": "达维多维奇·福基纳",
    "Flavio Cobolli": "科博利", "Cobolli": "科博利",
    "Luciano Darderi": "达尔代里", "Darderi": "达尔代里",
    "Joao Fonseca": "丰塞卡", "Fonseca": "丰塞卡",
    "Jakub Mensik": "门希克", "Mensik": "门希克",
    "Learner Tien": "勒纳·田", "Jenson Brooksby": "布鲁克斯比",
    "Cameron Norrie": "诺里", "Norrie": "诺里",
    "Denis Shapovalov": "沙波瓦洛夫", "Shapovalov": "沙波瓦洛夫",
    "Sebastian Korda": "科达", "Korda": "科达",
    "Arthur Fils": "菲斯", "Giovanni Mpetshi Perricard": "佩里卡尔",
    "Mpetshi Perricard": "佩里卡尔", "Alexei Popyrin": "波普林",
    "Popyrin": "波普林", "Brandon Nakashima": "中岛布兰登",
    "Nakashima": "中岛布兰登", "Tomas Machac": "马哈奇",
    "Machac": "马哈奇", "Tallon Griekspoor": "格里克斯普尔",
    "Griekspoor": "格里克斯普尔", "Alexander Bublik": "布勃利克",
    "Bublik": "布勃利克", "Jan-Lennard Struff": "施特鲁夫",
    "Struff": "施特鲁夫", "Miomir Kecmanovic": "凯茨马诺维奇",
    "Kecmanovic": "凯茨马诺维奇", "Marcos Giron": "吉隆",
    "Giron": "吉隆", "Nuno Borges": "博尔热斯", "Borges": "博尔热斯",
    "Zhang Zhizhen": "张之臻", "Shang Juncheng": "商竣程",
    "Bu Yunchaokete": "布云朝克特",
    "Aryna Sabalenka": "萨巴伦卡", "Sabalenka": "萨巴伦卡",
    "Iga Swiatek": "斯瓦泰克", "Swiatek": "斯瓦泰克",
    "Coco Gauff": "高芙", "Gauff": "高芙",
    "Elena Rybakina": "莱巴金娜", "Rybakina": "莱巴金娜",
    "Jessica Pegula": "佩古拉", "Pegula": "佩古拉",
    "Jasmine Paolini": "保利尼", "Paolini": "保利尼",
    "Mirra Andreeva": "安德烈耶娃", "Andreeva": "安德烈耶娃",
    "Qinwen Zheng": "郑钦文", "Zheng Qinwen": "郑钦文",
    "Naomi Osaka": "大坂直美", "Osaka": "大坂直美",
    "Emma Raducanu": "拉杜卡努", "Raducanu": "拉杜卡努",
    "Madison Keys": "凯斯", "Amanda Anisimova": "阿尼西莫娃",
    "Anisimova": "阿尼西莫娃", "Elina Svitolina": "斯维托丽娜",
    "Svitolina": "斯维托丽娜", "Ons Jabeur": "贾贝乌尔",
    "Jabeur": "贾贝乌尔", "Barbora Krejcikova": "克雷吉茨科娃",
    "Krejcikova": "克雷吉茨科娃", "Daria Kasatkina": "卡萨金娜",
    "Kasatkina": "卡萨金娜", "Beatriz Haddad Maia": "玛雅",
    "Haddad Maia": "玛雅", "Leylah Fernandez": "费尔南德斯",
    "Paula Badosa": "巴多萨", "Badosa": "巴多萨",
    "Donna Vekic": "维基奇", "Vekic": "维基奇",
    "Marta Kostyuk": "科斯秋克", "Kostyuk": "科斯秋克",
    "Xinyu Wang": "王欣瑜", "Wang Xinyu": "王欣瑜",
    "Yuan Yue": "袁悦", "Wang Yafan": "王雅繁",
    "Wang Xiyu": "王曦雨", "Zhu Lin": "朱琳",
    # TGL 高尔夫球队（各台译名不一会让直播同播传播对不上队名）
    "Jupiter Links Golf Club": "木星林克斯高尔夫俱乐部",
    "Jupiter Links": "木星林克斯",
    "Los Angeles Golf Club": "洛杉矶高尔夫俱乐部",
    "Boston Common Golf": "波士顿公园高尔夫",
    "Motor City Golf Club": "汽车城高尔夫俱乐部",
    "New York Golf Club": "纽约高尔夫俱乐部",
    "Atlanta Drive GC": "亚特兰大高尔夫俱乐部",
    "The Bay Golf Club": "海湾高尔夫俱乐部",
}
# 球队简称：电视转播记分牌左上角那种缩写，输出为「中文名(简称)」，
# 方便对着画面对号。只收能确定的，拿不准的不加；联赛/赛事名不加。
TEAM_ABBR = {
    # 英格兰
    "Manchester City": "MCI", "Manchester United": "MUN",
    "Liverpool": "LIV", "Arsenal": "ARS", "Chelsea": "CHE",
    "Tottenham Hotspur": "TOT", "Tottenham": "TOT",
    "Newcastle United": "NEW", "Aston Villa": "AVL",
    "Brighton & Hove Albion": "BHA", "Brighton": "BHA",
    "West Ham United": "WHU", "West Ham": "WHU", "Everton": "EVE",
    "Fulham": "FUL", "Crystal Palace": "CRY", "Brentford": "BRE",
    "AFC Bournemouth": "BOU", "Bournemouth": "BOU",
    "Wolverhampton Wanderers": "WOL", "Wolves": "WOL",
    "Nottingham Forest": "NFO", "Leicester City": "LEI",
    "Leeds United": "LEE", "Sunderland": "SUN", "Burnley": "BUR",
    "Hull City": "HUL", "Coventry City": "COV", "Ipswich Town": "IPS",
    "Southampton": "SOU", "Sheffield United": "SHU",
    "Middlesbrough": "MID", "Blackburn Rovers": "BLA",
    "Stoke City": "STO", "Watford": "WAT", "Norwich City": "NOR",
    "West Bromwich Albion": "WBA", "Birmingham City": "BIR",
    "Derby County": "DER", "Preston North End": "PNE",
    "Swansea City": "SWA", "Cardiff City": "CAR",
    # 西班牙
    "Real Madrid": "RMA", "Barcelona": "BAR",
    "Atlético de Madrid": "ATM", "Atletico Madrid": "ATM",
    "Atlético Madrid": "ATM", "Sevilla": "SEV",
    "Real Sociedad": "RSO", "Villarreal": "VIL", "Real Betis": "BET",
    "Athletic Bilbao": "ATH", "Athletic Club": "ATH",
    "Valencia": "VAL", "Girona": "GIR", "Osasuna": "OSA",
    "Getafe": "GET", "Celta de Vigo": "CEL", "Celta Vigo": "CEL",
    "Mallorca": "MLL", "Rayo Vallecano": "RAY", "Las Palmas": "LPA",
    "Alavés": "ALA", "Espanyol": "ESP", "Elche": "ELC",
    "Levante": "LEV", "Real Oviedo": "OVI",
    "Deportivo de A Coruña": "DEP", "Deportivo La Coruña": "DEP",
    "Racing de Santander": "RAC", "Málaga": "MAL",
    "Real Zaragoza": "ZAR", "Cadiz": "CAD", "Cádiz": "CAD",
    # 法国
    "Paris Saint-Germain": "PSG", "Paris SG": "PSG", "PSG": "PSG",
    "Paris FC": "PFC", "Marseille": "OM", "Monaco": "MON",
    "Lille": "LIL", "Lyon": "OL", "Nice": "NIC", "Lens": "RCL",
    "Rennes": "REN", "Toulouse": "TFC", "Nantes": "NAN",
    "Strasbourg": "STR", "Brest": "BRE", "Lorient": "LOR",
    "Auxerre": "AUX", "Havre AC": "HAC", "Le Havre": "HAC",
    "Angers": "ANG", "Metz": "MET", "Troyes": "ESTAC",
    "Montpellier": "MHSC", "Saint-Étienne": "ASSE",
    "Saint Etienne": "ASSE", "Bordeaux": "BOR",
    # 意大利
    "Inter Milan": "INT", "AC Milan": "MIL", "Juventus": "JUV",
    "Napoli": "NAP", "Roma": "ROM", "Lazio": "LAZ",
    "Atalanta": "ATA", "Fiorentina": "FIO", "Bologna": "BOL",
    "Torino": "TOR", "Udinese": "UDI", "Genoa": "GEN",
    "Cagliari": "CAG", "Verona": "VER", "Lecce": "LEC",
    "Parma": "PAR", "Como": "COM", "Empoli": "EMP", "Monza": "MON",
    "Venezia": "VEN", "Sassuolo": "SAS", "Pisa": "PIS",
    "Cremonese": "CRE",
    # 德国
    "Bayern Munich": "BAY", "Bayern München": "BAY",
    "Borussia Dortmund": "BVB", "Dortmund": "BVB",
    "Bayer Leverkusen": "B04", "Leverkusen": "B04",
    "RB Leipzig": "RBL", "VfB Stuttgart": "VFB", "Stuttgart": "VFB",
    "Eintracht Frankfurt": "SGE", "Frankfurt": "SGE",
    "Wolfsburg": "WOB", "Freiburg": "SCF", "Hoffenheim": "TSG",
    "Mainz": "M05", "Augsburg": "FCA",
    "Borussia Mönchengladbach": "BMG", "Werder Bremen": "SVW",
    "Union Berlin": "FCU", "Heidenheim": "FCH", "St. Pauli": "STP",
    "Cologne": "KOE", "Hamburger SV": "HSV", "Schalke": "S04",
    # 亚洲
    "Tampines Rovers": "TAM", "Lion City Sailors": "LCS",
    "Johor Darul Ta'zim": "JDT", "Buriram United": "BUR",
    "Kashima Antlers": "KAS", "Gamba Osaka": "GAM",
    "Vissel Kobe": "VIS", "Kawasaki Frontale": "KAW",
    "Yokohama F. Marinos": "MAR", "Urawa Red Diamonds": "URA",
    "Kashiwa Reysol": "REY", "Jeonbuk Hyundai Motors": "JEO",
    "Jeonbuk": "JEO", "Ulsan HD": "ULS", "Ulsan Hyundai": "ULS",
    "Pohang Steelers": "POH", "FC Seoul": "SEO",
    "Al Hilal SC": "HIL", "Al Hilal": "HIL", "Al Nassr Club": "NSR",
    "Al Nassr": "NSR", "Al Ittihad Club": "ITT", "Al Ittihad": "ITT",
    "Al Ahli Saudi": "AHL", "Al Ahli": "AHL", "Al Sadd": "SAD",
    "Al Duhail": "DUH", "Al Rayyan SC": "RAY", "Al Rayyan": "RAY",
    "Al Gharafa": "GHA", "Al Ain FC": "AIN", "Al Ain": "AIN",
    "Esteghlal FC": "EST", "Esteghlal": "EST", "Persepolis": "PER",
    "Melbourne Victory": "MVC", "Sydney FC": "SYD",
    "Adelaide United": "ADL", "Wellington Phoenix": "WEL",
    "Kitchee": "KIT", "East Bengal FC": "EB",
    # 中东/非洲
    "Al Ahly FC": "AHL", "Zamalek": "ZAM", "Pyramids FC": "PYR",
    "Raja CA": "RAJ", "Wydad AC": "WYD", "MC Alger": "MCA",
    "USM Alger": "USM", "Belouizdad": "CRB",
    "Espérance de Tunis": "EST", "CS Sfaxien": "CSS",
    "RS Berkane": "RSB", "AS FAR": "FAR",
    "Mamelodi Sundowns": "SUN", "Young Africans": "YAN",
    "Simba SC": "SIM",
    # 土耳其/欧洲其他
    "Beşiktaş": "BJK", "Fenerbahçe": "FEN", "Galatasaray": "GAL",
    "Trabzonspor": "TRA", "Panathinaikos": "PAO",
    "Olympiacos": "OLY", "Benfica": "BEN", "Lisboa e Benfica": "BEN",
    "Sporting CP": "SCP", "Porto": "FCP", "Ajax": "AJA",
    "PSV": "PSV", "Feyenoord": "FEY", "Celtic": "CEL",
    "Rangers": "RAN", "Nordsjælland": "FCN", "Midtjylland": "FCM",
    "Hajduk Split": "HAJ",
    # NBA
    "LA Lakers": "LAL", "Los Angeles Lakers": "LAL",
    "Boston Celtics": "BOS", "Golden State Warriors": "GSW",
    "Chicago Bulls": "CHI", "Miami Heat": "MIA",
    "New York Knicks": "NYK", "Brooklyn Nets": "BKN",
    "LA Clippers": "LAC", "Phoenix Suns": "PHX",
    "Dallas Mavericks": "DAL", "Denver Nuggets": "DEN",
    "Milwaukee Bucks": "MIL", "Philadelphia 76ers": "PHI",
    "Toronto Raptors": "TOR", "Houston Rockets": "HOU",
    "San Antonio Spurs": "SAS", "Oklahoma City Thunder": "OKC",
    "Minnesota Timberwolves": "MIN", "Memphis Grizzlies": "MEM",
    "New Orleans Pelicans": "NOP", "Sacramento Kings": "SAC",
    "Utah Jazz": "UTA", "Portland Trail Blazers": "POR",
    "Washington Wizards": "WAS", "Charlotte Hornets": "CHA",
    "Atlanta Hawks": "ATL", "Cleveland Cavaliers": "CLE",
    "Detroit Pistons": "DET", "Indiana Pacers": "IND",
    "Orlando Magic": "ORL",
    # NFL（记分牌常用写法，含两字母）
    "Kansas City Chiefs": "KC", "Philadelphia Eagles": "PHI",
    "Dallas Cowboys": "DAL", "New England Patriots": "NE",
    "Green Bay Packers": "GB", "Pittsburgh Steelers": "PIT",
    "Baltimore Ravens": "BAL", "Buffalo Bills": "BUF",
    "Miami Dolphins": "MIA", "New York Jets": "NYJ",
    "Denver Broncos": "DEN", "Las Vegas Raiders": "LV",
    "Los Angeles Chargers": "LAC", "San Francisco 49ers": "SF",
    "Seattle Seahawks": "SEA", "Los Angeles Rams": "LAR",
    "Arizona Cardinals": "ARI", "Minnesota Vikings": "MIN",
    "Chicago Bears": "CHI", "Detroit Lions": "DET",
    "New Orleans Saints": "NO", "Tampa Bay Buccaneers": "TB",
    "Atlanta Falcons": "ATL", "Carolina Panthers": "CAR",
    "Washington Commanders": "WAS", "New York Giants": "NYG",
    "Cleveland Browns": "CLE", "Cincinnati Bengals": "CIN",
    "Indianapolis Colts": "IND", "Tennessee Titans": "TEN",
    "Jacksonville Jaguars": "JAX", "Houston Texans": "HOU",
    # 南美/MLS/墨西哥
    "Palmeiras": "PAL", "Cerro Porteño": "CCP", "Flamengo": "FLA",
    "Fluminense": "FLU", "Botafogo": "BOT", "São Paulo": "SAO",
    "Corinthians": "COR", "Grêmio": "GRE", "River Plate": "RIV",
    "Boca Juniors": "BOC", "Racing Club": "RAC",
    "Independiente": "IND", "Estudiantes": "EST",
    "Rosario Central": "ROS", "Vélez Sarsfield": "VEL",
    "Peñarol": "PEN", "Olimpia": "OLI", "Libertad": "LIB",
    "Atlético Nacional": "ATL", "Millonarios": "MIL",
    "América de Cali": "AME", "LDU Quito": "LDU",
    "Belgrano": "BEL", "Atlético Mineiro": "CAM",
    "Cruzeiro": "CRU", "Internacional": "INT",
    "Inter Miami": "MIA", "LA Galaxy": "LA", "Los Angeles FC": "LAFC",
    "New York City FC": "NYC", "Seattle Sounders": "SEA",
    "Atlanta United": "ATL", "Toronto FC": "TOR",
    "Vancouver Whitecaps": "VAN", "Portland Timbers": "POR",
    "Austin FC": "ATX", "Columbus Crew": "CLB",
    "FC Cincinnati": "CIN", "Orlando City": "ORL",
    "Nashville SC": "NSH", "Charlotte FC": "CLT",
    "Chicago Fire": "CHI", "Houston Dynamo": "HOU",
    "Real Salt Lake": "RSL", "Colorado Rapids": "COL",
    "FC Dallas": "DAL", "Minnesota United": "MIN",
    "New England Revolution": "NE", "Philadelphia Union": "PHI",
    "New York Red Bulls": "RBNY", "Club América": "AME",
    "Cruz Azul": "CAZ", "Pumas UNAM": "PUM", "Tigres UANL": "TIG",
    "Monterrey": "MTY", "Toluca": "TOL", "Pachuca": "PAC",
    "Santos Laguna": "SAN", "Atlas": "ATS", "Necaxa": "NEC",
    "Tijuana": "TIJ", "Puebla": "PUE",
    # 国家队（FIFA 三字母码）
    "Spain": "ESP", "Argentina": "ARG", "France": "FRA",
    "Germany": "GER", "Italy": "ITA", "Portugal": "POR",
    "Netherlands": "NED", "Belgium": "BEL", "Croatia": "CRO",
    "Brazil": "BRA", "Uruguay": "URU", "Colombia": "COL",
    "Mexico": "MEX", "Japan": "JPN", "South Korea": "KOR",
    "Australia": "AUS", "Morocco": "MAR", "Senegal": "SEN",
    "Nigeria": "NGA", "Cameroon": "CMR", "Ghana": "GHA",
    "England": "ENG", "Scotland": "SCO", "Wales": "WAL",
    "USA": "USA", "United States": "USA", "Canada": "CAN",
    "China": "CHN", "Qatar": "QAT", "Iran": "IRN", "Iraq": "IRQ",
    "Uzbekistan": "UZB", "Saudi Arabia": "KSA",
    "United Arab Emirates": "UAE", "Tunisia": "TUN", "Egypt": "EGY",
    "Algeria": "ALG", "Denmark": "DEN", "Sweden": "SWE",
    "Norway": "NOR", "Austria": "AUT", "Switzerland": "SUI",
    "Poland": "POL", "Ukraine": "UKR", "Turkey": "TUR",
    "Türkiye": "TUR", "Greece": "GRE", "Czechia": "CZE",
    "Czech Republic": "CZE", "Serbia": "SRB", "Chile": "CHI",
    "Peru": "PER", "Ecuador": "ECU", "Paraguay": "PAR",
    "Bolivia": "BOL", "Venezuela": "VEN", "New Zealand": "NZL",
    "India": "IND", "Thailand": "THA", "Vietnam": "VIE",
    "Indonesia": "IDN", "Malaysia": "MAS", "Philippines": "PHI",
    "Singapore": "SIN", "South Africa": "RSA", "Costa Rica": "CRC",
    "Panama": "PAN", "Honduras": "HON", "Jamaica": "JAM",
    "Iceland": "ISL", "Ireland": "IRL", "Finland": "FIN",
    "Hungary": "HUN", "Romania": "ROU", "Slovakia": "SVK",
    "Slovenia": "SVN", "Albania": "ALB", "Israel": "ISR",
    "Palestine": "PLE", "Lebanon": "LBN", "Syria": "SYR",
    "Oman": "OMA", "Bahrain": "BHR", "Kuwait": "KUW",
    "Kyrgyzstan": "KGZ", "Tajikistan": "TJK", "Turkmenistan": "TKM",
    "Afghanistan": "AFG", "Bangladesh": "BAN", "Sri Lanka": "SRI",
    "Nepal": "NEP", "Myanmar": "MYA", "Cambodia": "CAM",
    "Laos": "LAO", "Hong Kong": "HKG", "Chinese Taipei": "TPE",
    "North Korea": "PRK", "Mongolia": "MNG", "Mali": "MLI",
    "Zambia": "ZAM", "Angola": "ANG", "Gabon": "GAB",
    "Benin": "BEN", "Mozambique": "MOZ", "Zimbabwe": "ZIM",
    "Uganda": "UGA", "Tanzania": "TAN", "Ivory Coast": "CIV",
    "Côte d'Ivoire": "CIV", "Guinea": "GUI", "Burkina Faso": "BFA",
}
# 机翻已是中文时的别名（中文名→简称），含翻译变体，防子串误伤
ZH_ABBR_EXTRA = {
    "约旦": "JOR", "香港": "HKG", "阿尔萨德": "SAD", "阿尔雷扬": "RAY",
    "阿尔希拉尔": "HIL", "利雅得新月": "HIL", "阿尔纳斯尔": "NSR",
    "阿尔加拉法": "GHA", "阿尔艾因": "AIN", "阿尔杜海勒": "DUH",
    "杜海尔": "DUH", "阿尔瓦克拉": "WAK", "皇马": "RMA",
    "巴萨": "BAR", "拜仁": "BAY", "国米": "INT", "尤文": "JUV",
    "多特": "BVB",
}
_GLOSSARY_RE = re.compile(
    r"(?<![A-Za-zÀ-ÿ(])(" + "|".join(
        re.escape(k) for k in sorted(TEAM_GLOSSARY, key=len, reverse=True)
    ) + r")(?![A-Za-zÀ-ÿ)])")
# 中文名→简称：由 TEAM_ABBR 推导，冲突的中文名不收（宁缺毋滥）
_ZH_ABBR = dict(ZH_ABBR_EXTRA)
for _en, _abbr in TEAM_ABBR.items():
    _zh = TEAM_GLOSSARY.get(_en)
    if _zh and _ZH_ABBR.get(_zh, _abbr) == _abbr:
        _ZH_ABBR[_zh] = _abbr
    elif _zh:
        _ZH_ABBR.pop(_zh, None)
_ZH_NAMES = "|".join(re.escape(k) for k in sorted(_ZH_ABBR, key=len, reverse=True))
# 只在「对阵」相邻处加简称，避免罗马尼亚/蒙扎赛道/纽约证券交易所这类误伤
_ZH_BEFORE_RE = re.compile(r"(" + _ZH_NAMES + r")(?=\s*对阵)")
_ZH_AFTER_RE = re.compile(r"(对阵\s*)(" + _ZH_NAMES + r")(?![\u4e00-\u9fff(（]|\s*\([A-Z0-9]{2,4}\))")
# 「阿森纳 - 曼联」式：两边都是已知队名才加，单边（如蒙扎赛道）不加
_ZH_DASH_RE = re.compile(
    r"(" + _ZH_NAMES + r")(\s+-\s+)(" + _ZH_NAMES + r")"
    r"(?![\u4e00-\u9fff(（]|\s*\([A-Z0-9]{2,4}\))")


# ESPN 美国版（epg.iptvx.one espn-us）标题/简介常整段英文，机翻限速时
# 只剩队名被术语表替换（如「NBA Basketball. 圣安东尼奥马刺 at 纽约尼克斯」）。
# 固定节目名/赛事前缀/常见简介句式确定性中文化，不依赖机翻。
_ESPN_US_TERMS = [
    ("SportsCenter Special", "《体育中心》特别节目"),
    ("SportsCenter. Year in Review", "体育中心年度回顾"),
    ("SportsCenter", "体育中心"),
    ("NBA Basketball.", "NBA篮球："),
    ("NBA Basketball", "NBA篮球"),
    ("College Football.", "大学橄榄球："),
    ("College Football", "大学橄榄球"),
    ("NBA Tip-Off", "NBA赛前秀"),
    ("Inside the NBA", "NBA内幕秀"),
    ("Lockheed Martin Armed Forces Bowl", "洛克希德·马丁武装部队碗赛"),
    ("Frisco Bowl", "弗里斯科碗赛"),
    ("Wasabi Fenway Bowl", "山葵芬威碗赛"),
    ("68 Ventures Bowl", "68 Ventures碗赛"),
    ("Air Force", "空军学院"),
    ("James Madison", "詹姆斯·麦迪逊大学"),
    ("Central Michigan", "中央密歇根大学"),
    ("Pittsburgh", "匹兹堡大学"),
    ("Marshall", "马歇尔大学"),
    ("Liberty", "自由大学"),
    ("New 墨西哥", "新墨西哥大学"),
    ("Madison Square Garden", "麦迪逊广场花园"),
    ("TD Garden", "北岸花园球馆"),
    ("Crypto.com Arena", "加密货币网竞技场"),
    ("Target Center", "标靶中心"),
    ("Chase Center", "大通中心"),
    ("ESPN's flagship program provides sports news, highlights and analysis.",
     "ESPN王牌节目，提供体育新闻、集锦和分析。"),
    ("Presenting the news, current affairs and game analysis from the world "
     "of sports, complete with exclusive interviews.",
     "播报体坛新闻、时事与比赛分析，含独家专访。"),
    ("Stephen A. Smith debates the hottest topics in sports.",
     "斯蒂芬·A·史密斯辩论体坛最热门话题。"),
    ("Ernie Johnson, Shaquille O'Neal, Charles Barkley and Kenny Smith "
     "ready viewers for NBA action.",
     "厄尼·约翰逊、奥尼尔、巴克利和肯尼·史密斯为观众预热NBA比赛。"),
    ("Ernie Johnson, Charles Barkley, Kenny Smith and Shaquille O'Neal "
     "discuss and give analysis of tonight's games, including highlights "
     "and interviews.", "厄尼·约翰逊、巴克利、肯尼·史密斯和奥尼尔点评今晚比赛，含集锦与采访。"),
    ("A look at the moments that drove sports bettors wild during recent games.",
     "回顾近期让球迷抓狂的倒霉时刻。"),
    ("From Fenway Park in 波士顿.", "来自波士顿芬威球场。"),
    ("From Hancock Whitney Stadium in Mobile, Ala.", "来自阿拉巴马州莫比尔的汉考克·惠特尼体育场。"),
    ("Texas-圣安东尼奥", "德州圣安东尼奥大学"),
    ("Host Mike Greenberg is joined by ESPN analysts to analyze the latest "
     "news from the world of sports on a morning show originating from "
     "Hudson Square in Lower Manhattan.",
     "主持人迈克·格林伯格与ESPN分析师在曼哈顿下城哈德逊广场解析体坛最新动态。"),
    ("Months after the Knicks beat the Spurs in the NBA Championship, the "
     "two sides meet again on Christmas Day at MSG.",
     "数月前尼克斯在NBA总决赛击败马刺，两队圣诞节在麦迪逊广场花园再相遇。"),
    ("Boston have won four straight meetings against Miami, including a "
     "147-129 victory in April, as the Heat arrive on Christmas Day looking "
     "to end the run.", "波士顿已四连胜迈阿密，包括4月147-129大胜，热火圣诞节力争终结连败。"),
    ("波士顿 have won four straight meetings against 迈阿密, including a "
     "147-129 victory in April, as the Heat arrive on Christmas Day looking "
     "to end the run.", "波士顿已四连胜迈阿密，包括4月147-129大胜，热火圣诞节力争终结连败。"),
    ("Los Angeles have won four of the last five meetings between these "
     "sides, including a 119-115 decision at this venue in February.",
     "洛杉矶近五次交锋赢了四次，包括2月在此地119-115获胜。"),
    ("The top-ranked Thunder visit a Minnesota side that beat them, 113-106, "
     "in Oklahoma City last month.", "排名第一的雷霆客战明尼苏达，后者上月在俄克拉荷马城113-106击败过他们。"),
    ("The top-ranked Thunder visit a 明尼苏达 side that beat them, 113-106, "
     "in 俄克拉荷马城 last month.", "排名第一的雷霆客战明尼苏达，后者上月在俄克拉荷马城113-106击败过他们。"),
    ("Golden State have won their last two meetings with Denver, including "
     "a 142-117 victory at Chase Center on Dec. 10.",
     "金州近两次交锋全胜丹佛，包括12月10日在大通中心142-117大胜。"),
    ("金州 have won their last two meetings with 丹佛, including a 142-117 "
     "victory at 大通中心 on Dec. 10.",
     "金州近两次交锋全胜丹佛，包括12月10日在大通中心142-117大胜。"),
    ("The UTSA Roadrunners (11-2) face the Air Force Falcons (9-3) at "
     "Amon G. Carter Stadium in the Lockheed Martin Armed Forces Bowl. UTSA "
     "brings a four-game win streak with Owen McCown, while Air Force "
     "enters after a 42-19 road loss to New Mexico.",
     "德州圣安东尼奥大学（11胜2负）对阵空军学院（9胜3负），洛克希德·马丁武装部队碗赛。"),
    ("The UTSA Roadrunners (11-2) face the 空军学院 Falcons (9-3) at "
     "Amon G. Carter Stadium in the 洛克希德·马丁武装部队碗赛. UTSA brings "
     "a four-game win streak with Owen McCown, while 空军学院 enters after "
     "a 42-19 road loss to 新墨西哥大学。",
     "德州圣安东尼奥大学（11胜2负）对阵空军学院（9胜3负），洛克希德·马丁武装部队碗赛。"),
    ("The Liberty Flames (11-2) face the New Mexico Lobos (11-2) at Ford "
     "Center at The Star in the Frisco Bowl. Liberty features Deshawn "
     "Purdie after a 20-17 loss to Jacksonville State, while New Mexico "
     "brings a three-game win streak with Kiefer Sibley.",
     "自由大学（11胜2负）对阵新墨西哥大学（11胜2负），弗里斯科碗赛。"),
    ("The 自由大学 Flames (11-2) face the 新墨西哥大学 Lobos (11-2) at Ford "
     "Center at The Star in the 弗里斯科碗赛. 自由大学 features Deshawn "
     "Purdie after a 20-17 loss to Jacksonville State, while 新墨西哥大学 "
     "brings a three-game win streak with Kiefer Sibley。",
     "自由大学（11胜2负）对阵新墨西哥大学（11胜2负），弗里斯科碗赛。"),
]
_ESPN_NBA_SHORT = {
    "Knicks": "纽约尼克斯队", "Spurs": "圣安东尼奥马刺队",
    "Celtics": "波士顿凯尔特人队", "Heat": "迈阿密热火队",
    "Lakers": "洛杉矶湖人队", "76ers": "费城76人队",
    "Timberwolves": "明尼苏达森林狼队", "Thunder": "俄克拉荷马城雷霆队",
    "Warriors": "金州勇士队", "Nuggets": "丹佛掘金队",
}


_TSN_TERMS = [
    ("Live: NBA Basketball", "直播：NBA篮球"),
    ("Live: NFL Football", "直播：NFL橄榄球"),
    ("Live: NHL Hockey", "直播：NHL冰球"),
    ("Live: MLB Baseball", "直播：MLB棒球"),
    ("Live: NBA Tip-Off", "NBA赛前秀"),
    ("NBA Tip-Off", "NBA赛前秀"),
    ("Live: NFL Christmas Day Pregame", "NFL圣诞节赛前秀"),
    ("NFL Christmas Day Pregame", "NFL圣诞节赛前秀"),
    ("Live: SportsCentre", "SportsCentre体育新闻"),
    ("SportsCentre", "SportsCentre体育新闻"),
    ("SC With Jay Onrait", "《SC》Jay Onrait主持的体育新闻"),
    ("2027 IIHF World Junior Championship", "2027年IIHF世界青年冰球锦标赛"),
    ("IIHF World Junior Preview Show", "IIHF世界青年冰球锦标赛前瞻"),
    ("IIHF World Junior Pregame", "IIHF世界青年冰球锦标赛赛前秀"),
    ("TSN World Juniors in 30", "【重播】TSN世青赛30分钟精华"),
    ("CFL Playoffs in 30", "【重播】CFL季后赛30分钟精华"),
    ("Why We Love Sports", "我们为什么热爱体育"),
    ("PGA Tour Highlight Show", "PGA巡回赛集锦"),
    ("Golf Talk Canada", "加拿大高尔夫谈话"),
    ("Live: Overdrive", "《Overdrive》体育谈话"),
    ("TSN's flagship show providing news, highlights, analysis and "
     "interviews from the world of sports.",
     "TSN王牌节目，提供体育新闻、集锦、分析和专访。"),
    ("A look ahead at the IIHF World Juniors Championship to be held in "
     "Red Deer and Edmonton, Alberta.",
     "前瞻在阿尔伯塔省红鹿市和埃德蒙顿举行的IIHF世界青年冰球锦标赛。"),
    ("Coverage of the 51st tournament featuring under-20 hockey teams "
     "from around the world. From host cities Red Deer and Edmonton in "
     "Alberta, Canada.",
     "第51届赛事，全球U20冰球队参赛，主办城市为加拿大阿尔伯塔省红鹿市和埃德蒙顿。"),
    ("From Rogers Place in Edmonton, Alberta.", "来自埃德蒙顿罗杰斯体育馆。"),
    ("The top plays from 2026.", "2026年最佳镜头。"),
    ("The top games from 2026.", "2026年最佳比赛。"),
    ("Discussions of the positive aspects of sports.", "聊聊体育的美好一面。"),
    ("Pregame coverage for NFL football game.", "NFL比赛赛前报道。"),
    ("76ers", "费城76人"), ("Lakers", "洛杉矶湖人"),
    ("Jaguars", "杰克逊维尔美洲虎"), ("Cowboys", "达拉斯牛仔"),
    ("地点crypto。com Arena", "地点加密货币网竞技场"),
    ("crypto.com Arena", "加密货币网竞技场"),
    ("Lumen Field", "流明球场"), ("AT&T Stadium", "AT&T体育场"),
    ("Host Ernie Johnson and analysts Shaquille O'Neal, Charles Barkley "
     "and Kenny Smith ready viewers for NBA action before ESPN's "
     "Wednesday night doubleheaders (and other select telecasts). Guest "
     "analysts also are featured from time to time.",
     "厄尼·约翰逊主持，奥尼尔、巴克利和肯尼·史密斯为观众预热NBA比赛，嘉宾分析师一起聊最新新闻与集锦。"),
    ("The latest scores and highlights, with host Jay Onrait.",
     "最新比分与集锦，Jay Onrait主持。"),
    ("The best and worst from the world of sports.", "体坛最佳与最差时刻。"),
    ("Shortened replays of CFL Playoffs games.", "CFL季后赛浓缩重播。"),
    ("Featuring round recaps and highlights from tournament events.",
     "各轮回顾与赛事集锦。"),
    ("2026 SC Top 10-SC: Top World Junior Moments.",
     "2026年SC十大：世青赛最佳时刻。"),
    ("TSN's Mark Zecchino and Bob Weeks discuss the news in the world "
     "of golf.", "TSN的Mark Zecchino与Bob Weeks聊高尔夫新闻。"),
    ("Expert analysis on the day's biggest sports stories.",
     "专家解析今日体坛大事件。"),
    ("Pregame coverage of the 2027 IIHF World Juniors.",
     "2027年IIHF世青赛赛前报道。"),
    ("From Dec. 26, 2026.", "2026年12月26日比赛。"),
    ("Stephen A. Smith hosts this weekday morning sports debate show. "
     "Smith provides his expert takes on the day's trending sports topics "
     "and under-the-radar news. They're regularly joined by veteran "
     "analysts and the top guests in sports and entertainment.",
     "斯蒂芬·A·史密斯主持工作日早间体育辩论秀，点评当日热门话题与冷门新闻，常有资深分析师和体坛娱乐嘉宾加入。"),
    ("Host Ernie Johnson and analysts Shaquille O'Neal, Charles Barkley "
     "and Kenny Smith ready viewers for NBA action before ESPN's "
     "Wednesday night doubleheaders (and other select telecasts). Guest "
     "analysts also are featured from time to time.",
     "厄尼·约翰逊主持，奥尼尔、巴克利和肯尼·史密斯为观众预热NBA比赛，嘉宾分析师一起聊最新新闻与集锦。"),
    ("Seattle enters at 9-5, having won three straight while the Rams "
     "arrive at 8-6 off a win over Dallas in this late-season NFC West "
     "clash.",
     "西雅图9胜5负三连胜，公羊8胜6负刚赢达拉斯，这是一场赛季末的国联西区对决。"),
    ("Dallas enter at 5-9 and losers of three straight, while "
     "Jacksonville arrive at 10-4 and winners of three of their last "
     "four.", "达拉斯5胜9负三连败，杰克逊维尔10胜4负近四场赢了三场。"),
    ("The Detroit Lions host the New York Giants in NFL regular-season "
     "play at Ford Field. At 11-3, the Lions have won nine of their last "
     "ten games; the Giants arrive at 8-5-1 after back-to-back losses "
     "before last week's win over the Browns.",
     "底特律雄狮主场迎战纽约巨人，NFL常规赛，地点福特球场。雄狮11胜3负近十场赢九场；巨人8胜5负1平，上周赢布朗前曾两连败。"),
]


def _espn_us_terms(text):
    text = re.sub(r"^[⋗>]\s*", "", text)
    for en, zh in _TSN_TERMS:
        text = text.replace(en, zh)
    if text.strip() == "SC":
        text = "SC体育中心"
    text = re.sub(r"^Live:\s*", "直播：", text)
    text = text.replace("体育新闻体育新闻", "体育新闻")
    # 简介尾巴的分类词先去掉，整句替换才对得上
    text = re.sub(r"[.。]\s+(?:News|Football|Basketball|Talk Show|eSports)$", "。", text)
    for en, zh in _ESPN_US_TERMS:
        text = text.replace(en, zh)
        # 尾巴分类词去掉后句尾变成「。」版也要对上
        if en.endswith("."):
            text = text.replace(en[:-1] + "。", zh)
    text = re.sub(r"(?<!《)Get Up(?!》)", "《Get Up》早间秀", text)
    text = text.replace("《Get Up》早间秀 早间秀", "《Get Up》早间秀")
    text = re.sub(r"(?<!《)First Take(?!》)", "《First Take》辩论秀", text)
    text = text.replace("《First Take》辩论秀 辩论秀", "《First Take》辩论秀")
    text = re.sub(r"(?<!《)Bad Beats(?!》)", "《Bad Beats》倒霉时刻", text)
    # 简介句式：The Knicks host the Spurs in NBA regular-season play at X.
    def _host(m):
        home = _ESPN_NBA_SHORT.get(m.group(1), m.group(1))
        away = _ESPN_NBA_SHORT.get(m.group(2), m.group(2))
        return f"{home}主场迎战{away}，NBA常规赛，地点{m.group(3)}。"
    text = re.sub(r"The (?:金州勇士|丹佛掘金|[\w ]+?) host the "
                  r"(?:金州勇士|丹佛掘金|[\w ]+?) in NBA regular-season "
                  r"play at ([^.]+)\.",
                  lambda m: _host(type("M", (), {"group": lambda s, i, m=m: (
                      m.group(0).split(" host the ")[0][4:],
                      m.group(0).split(" host the ")[1].split(" in NBA")[0],
                      m.group(1))[i - 1]})()), text)
    def _host_nfl(m):
        home = _ESPN_NBA_SHORT.get(m.group(1), m.group(1))
        away = _ESPN_NBA_SHORT.get(m.group(2), m.group(2))
        return f"{home}主场迎战{away}，NFL常规赛，地点{m.group(3)}。"
    text = re.sub(r"The ([\w ]+?) host the ([\w ]+?) in (?:NFL "
                  r"regular-season play|regular-season Week \d+ NFL action) "
                  r"at ([^.]+)\.", _host_nfl, text)
    return text.replace("。。", "。")


def apply_glossary(text):
    """队名/赛事术语替换 + 简称 + vs 中文化；缓存命中与新翻译都走这里。

    英文队名替换成「中文(简称)」；机翻已是中文的，只在「对阵」相邻
    位置补简称。已有括号的不重复加，联赛/赛事名不加。
    """
    if not text:
        return text
    text = _espn_us_terms(text)
    text = re.sub(r"\s+(?:vs\.?|VS)\s+", " 对阵 ", text)

    # 英文名先译中文，简称统一由下面「对阵」相邻规则补，
    # 避免科威特骆驼赛这类非比赛语境也挂国家码
    text = _GLOSSARY_RE.sub(lambda m: TEAM_GLOSSARY[m.group(1)], text)
    # 队名已中文化后的「中文 at 中文」是客场对阵（如马刺 at 尼克斯）
    text = re.sub(r"(?<=[\u4e00-\u9fff0-9])\s+at\s+(?=[\u4e00-\u9fff])",
                  " 对阵 ", text)
    text = _ZH_BEFORE_RE.sub(lambda m: f"{m.group(1)}({_ZH_ABBR[m.group(1)]})", text)
    text = _ZH_AFTER_RE.sub(
        lambda m: f"{m.group(1)}{m.group(2)}({_ZH_ABBR[m.group(2)]})", text)
    text = _ZH_DASH_RE.sub(
        lambda m: f"{m.group(1)}({_ZH_ABBR[m.group(1)]}){m.group(2)}"
                  f"{m.group(3)}({_ZH_ABBR[m.group(3)]})", text)
    return text



# 中文后保留英文原文（2026-12-26 用户定：辛纳(Sinner)—贝雷蒂尼
# (Berrettini)，防机翻笑话）。联赛/赛事名不带原文（太长且无歧义），
# 队名已有简称括号的（曼城(MCI)）不重复带，标题总长封顶防 APTV 截断。
_NO_ORIG = {
    "AFC Champions League Elite", "AFC Champions League Two",
    "AFC Champions League", "English Premier League", "Premier League",
    "UEFA Champions League", "Champions League", "UEFA Europa League",
    "Europa League", "UEFA Conference League", "Conference League",
    "French Cup", "Coupe de France", "LaLiga", "La Liga", "Ligue 1",
    "Serie A", "Bundesliga", "Saudi Pro League", "Turkish Super League",
    "Super Lig", "Süper Lig", "TFF 1.Lig", "Tff 1.lig",
    "Maç Özetleri", "Haftanın Golleri", "Maç Önü", "Maç Sonu",
    "İlk Yarının Ardından", "Coupe De France", "PSG", "USA",
}
# 网球全名只带姓氏原文，标题不至于过长
_ORIG_SHORT = {
    "Jannik Sinner": "Sinner", "Carlos Alcaraz": "Alcaraz",
    "Novak Djokovic": "Djokovic", "Rafael Nadal": "Nadal",
    "Roger Federer": "Federer", "Daniil Medvedev": "Medvedev",
    "Alexander Zverev": "Zverev", "Andrey Rublev": "Rublev",
    "Taylor Fritz": "Fritz", "Casper Ruud": "Ruud",
    "Stefanos Tsitsipas": "Tsitsipas", "Matteo Berrettini": "Berrettini",
    "Lorenzo Musetti": "Musetti", "Holger Rune": "Rune",
    "Alex de Minaur": "De Minaur", "Grigor Dimitrov": "Dimitrov",
    "Hubert Hurkacz": "Hurkacz", "Ben Shelton": "Shelton",
    "Frances Tiafoe": "Tiafoe", "Jack Draper": "Draper",
    "Felix Auger-Aliassime": "Auger-Aliassime",
    "Félix Auger-Aliassime": "Auger-Aliassime",
    "Ugo Humbert": "Humbert", "Karen Khachanov": "Khachanov",
    "Jiri Lehecka": "Lehecka", "Flavio Cobolli": "Cobolli",
    "Luciano Darderi": "Darderi", "Joao Fonseca": "Fonseca",
    "Jakub Mensik": "Mensik", "Cameron Norrie": "Norrie",
    "Denis Shapovalov": "Shapovalov", "Sebastian Korda": "Korda",
    "Alexei Popyrin": "Popyrin", "Brandon Nakashima": "Nakashima",
    "Tomas Machac": "Machac", "Alexander Bublik": "Bublik",
    "Jan-Lennard Struff": "Struff", "Miomir Kecmanovic": "Kecmanovic",
    "Marcos Giron": "Giron", "Nuno Borges": "Borges",
    "Aryna Sabalenka": "Sabalenka", "Iga Swiatek": "Swiatek",
    "Coco Gauff": "Gauff", "Elena Rybakina": "Rybakina",
    "Jessica Pegula": "Pegula", "Jasmine Paolini": "Paolini",
    "Mirra Andreeva": "Andreeva", "Naomi Osaka": "Osaka",
    "Emma Raducanu": "Raducanu", "Madison Keys": "Keys",
    "Amanda Anisimova": "Anisimova", "Elina Svitolina": "Svitolina",
    "Ons Jabeur": "Jabeur", "Barbora Krejcikova": "Krejcikova",
    "Daria Kasatkina": "Kasatkina", "Paula Badosa": "Badosa",
    "Donna Vekic": "Vekic", "Marta Kostyuk": "Kostyuk",
}
_GLOSSARY_KEYS_BY_LEN = sorted(TEAM_GLOSSARY, key=len, reverse=True)


def annotate_original(src, dst):
    """dst 中文译名后补 (英文原文)：原文里有的术语表人名/队名，
    译文里出现对应中文且后面没括号时补。最多 4 个、总长封顶。"""
    if not src or not dst or len(dst) > 80:
        return dst
    picks, used_zh, spans = [], set(), []
    for key in _GLOSSARY_KEYS_BY_LEN:
        if len(picks) >= 4:
            break
        if key in _NO_ORIG or len(key) < 3:
            continue
        zh = TEAM_GLOSSARY[key]
        if zh in used_zh or zh not in dst:
            continue
        if not re.search(r"(?<![A-Za-zÀ-ÿ])" + re.escape(key) +
                         r"(?![A-Za-zÀ-ÿ])", src):
            continue
        pos = dst.find(zh)
        end = pos + len(zh)
        if end < len(dst) and dst[end] in "(（":
            used_zh.add(zh)
            continue  # 已有简称/原文括号，不重复带
        if any(pos < e and end > s for s, e in spans):
            continue
        orig = _ORIG_SHORT.get(key, key)
        if len(dst) + sum(len(o) + 2 for _, o in picks) + len(orig) + 2 > 72:
            continue
        picks.append((end, orig))
        spans.append((pos, end))
        used_zh.add(zh)
    for end, orig in sorted(picks, reverse=True):
        dst = dst[:end] + "(" + orig + ")" + dst[end:]
    return dst


# 赛事名提取（2026-12-26 用户定：标题带赛事名，如【重播】温网
# 辛纳(Sinner)—贝雷蒂尼）。只从源标题/副标题/分类/简介里真有的
# 赛事名提取，没有的不编。顺序：具体赛事在前，泛称在后。
_EVENT_PATTERNS = [
    (r"roland[\s-]*garros|french open|internationaux de france", "法网"),
    (r"wimbledon", "温网"),
    (r"australian open", "澳网"),
    (r"us open|u\.s\. open", "美网"),
    (r"davis cup", "戴维斯杯"),
    (r"billie jean king cup|fed cup", "比利·简·金杯"),
    (r"atp finals|nitto atp", "ATP年终总决赛"),
    (r"wta finals", "WTA年终总决赛"),
    (r"masters 1000|atp masters|atp 1000", "ATP大师赛"),
    (r"indian wells", "印第安维尔斯大师赛"),
    (r"miami open", "迈阿密公开赛"),
    (r"monte[\s-]*carlo", "蒙特卡洛大师赛"),
    (r"madrid open|mutua madrid", "马德里公开赛"),
    (r"italian open|internazionali bnl|atp roma|atp 1000 roma", "罗马大师赛"),
    (r"cincinnati open", "辛辛那提公开赛"),
    (r"shanghai masters", "上海大师赛"),
    (r"paris masters|rolex paris", "巴黎大师赛"),
    (r"atp 500", "ATP500"), (r"atp 250", "ATP250"),
    (r"wta 1000", "WTA1000"), (r"wta 500", "WTA500"),
    (r"formula 1|\bf1\b", "F1大奖赛"),
    (r"motogp", "MotoGP"), (r"moto2", "Moto2"), (r"moto3", "Moto3"),
    (r"world superbike|wsbk", "世界超级摩托车锦标赛"),
    (r"\bwrc\b|world rally", "WRC拉力赛"),
    (r"nascar", "NASCAR"), (r"indycar", "IndyCar"),
    (r"champions league|ligue des champions|champions-league", "欧冠"),
    (r"europa league|ligue europa", "欧联杯"),
    (r"conference league", "欧协联"),
    (r"premier league", "英超"),
    (r"la ?liga", "西甲"), (r"serie a", "意甲"),
    (r"bundesliga", "德甲"), (r"ligue 1", "法甲"),
    (r"coupe de france|french cup", "法国杯"),
    (r"fa cup", "足总杯"), (r"copa del rey", "国王杯"),
    (r"coppa italia", "意大利杯"), (r"dfb[\s-]*pokal", "德国杯"),
    (r"world cup|coupe du monde", "世界杯"),
    (r"european championship|euro 20\d\d|championnat d'europe", "欧洲杯"),
    (r"copa am[eé]rica", "美洲杯"),
    (r"africa cup of nations|can 20\d\d", "非洲杯"),
    (r"afc champions|asian champions", "亚冠"),
    (r"libertadores", "解放者杯"), (r"sudamericana", "南美杯"),
    (r"\bnba\b", "NBA"), (r"\bnfl\b", "NFL"), (r"\bnhl\b", "NHL"),
    (r"\bmlb\b", "MLB"), (r"\bufc\b", "UFC"),
    (r"super bowl", "超级碗"),
    (r"six nations", "六国橄榄球锦标赛"),
    (r"rugby world cup", "橄榄球世界杯"),
    (r"the masters|masters tournament", "美国大师赛高尔夫"),
    (r"pga tour", "PGA巡回赛"), (r"dp world tour|european tour", "DP世界巡回赛"),
    (r"ryder cup", "莱德杯"),
    (r"tour de france", "环法自行车赛"),
    (r"giro d'italia", "环意自行车赛"),
    (r"vuelta", "环西自行车赛"),
    (r"olympic|jeux olympiques", "奥运会"),
    (r"gallagher prem|premiership rugby", "英超橄榄球"),
    (r"top 14|top14", "法甲橄榄球Top14"),
    (r"world darts|pdc world", "世界飞镖锦标赛"),
    (r"world snooker|snooker world", "世界斯诺克锦标赛"),
    (r"\bwnba\b", "WNBA"), (r"\bmls\b|major league soccer", "美职联"),
    (r"euroleague", "欧洲篮球联赛"),
    (r"college football", "大学橄榄球"),
    (r"college basketball", "大学篮球"),
    (r"atp\b", "ATP网球"), (r"wta\b", "WTA网球"),
]
_EVENT_RES = [(re.compile(rx, re.I), zh) for rx, zh in _EVENT_PATTERNS]


def extract_event(orig_title, sub, cat, desc, zh_title):
    """源文本里真有赛事名且译文标题还没带时返回中文赛事名，否则 ''。"""
    for text in (cat or "", orig_title or "", sub or "", desc or ""):
        if not text:
            continue
        for rx, zh in _EVENT_RES:
            if rx.search(text):
                if zh in (zh_title or ""):
                    return ""
                # 泛称 ATP/WTA 只在对阵标题时才加，避免新闻节目乱加
                if zh in ("ATP网球", "WTA网球") and not re.search(
                        r"对阵|—|–|\bvs\b", (zh_title or "") + (orig_title or ""), re.I):
                    continue
                return zh
    return ""


def fix_terms(src, dst):
    low = src.lower()
    _it = {'Salto con gli Sci': '跳台滑雪', 'Ciclocross': '公路越野', 'Pattinaggio di Figura': '花样滑冰', 'Skeleton': '钢架雪车', 'Passaggi': '过场', 'Snowboard': '单板滑雪', 'Pallavolo: Serie A Femminile': '排球：意甲女排', 'Pallavolo: Serie A Maschile': '排球：意甲男排', 'Nuoto': '游泳', 'Freestyle': '自由式滑雪', 'Bob': '雪车', 'Sollevamento Pesi': '举重', 'Pallanuoto': '水球', 'Sci Alpino: Coppa del Mondo femminile': '高山滑雪：女子世界杯'}
    if src.strip() in _it:
        return _it[src.strip()]
    # 网球 Sinner 机翻成「罪人」（2026-12-26 用户截图）；缓存旧译也改回
    if 'sinner' in low:
        dst = dst.replace('罪人', '辛纳').replace('辛纳辛纳', '辛纳')
    if 'ruud' in low:
        dst = dst.replace('路德', '鲁德')
    if 'court' in low:
        dst = dst.replace('中央法院', '中央球场').replace('法院', '球场')
    # 西语 baloncesto / 英语 basketball 机翻常成「气球」或音译「巴隆塞斯托」
    # （ESPN Deportes 简介「气球对决」）；真气球原文是 balloon，不在此列
    if 'baloncesto' in low or 'basketball' in low:
        dst = dst.replace('气球对决', '篮球对决').replace('巴隆塞斯托', '篮球')
        dst = dst.replace('气球', '篮球')
    # 西语 balón 是球不是气球：节目名 Balón Dividido 机翻「分裂气球」
    if 'balón' in low or 'balon' in low:
        dst = dst.replace('分裂气球', '争球').replace('气球', '球')
    # 英式 Hlts=Highlights 集锦，机翻成「冠军」（GB Sky F1 冬休变
    # 飞镖台，World Darts Championship Hlts 译成「世界飞镖锦标赛冠军」，
    # 2026-12-27 用户指出节目单看着还是 F1/对不上画面）
    if re.search(r"\bhlts\b|h'lts", low):
        dst = dst.replace('世界飞镖锦标赛冠军', '世界飞镖锦标赛集锦')
        dst = re.sub(r'锦标赛冠军$', '锦标赛集锦', dst)
        if '集锦' not in dst and '亮点' not in dst:
            dst = dst.rstrip('。') + '集锦'
    # 葡语 Direto=直播，机翻常音译「迪雷托」或保留原文（2026-12-30
    # 用户截图 Sport TV 葡超标 (Direto) 没认出直播）；改成直播后
    # 下面的直播判定自然命中
    if re.search(r"\bdireto\b|ao vivo|em direto", low):
        dst = re.sub(r"迪雷托|迪亚托", "直播", dst)
        dst = re.sub(r"(?i)\bdireto\b", "直播", dst)
    return annotate_original(src, apply_glossary(dst))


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


# ---- 现场直播 / 重播标记 ----
# 源数据基本没有专门的直播字段（category 只是联赛名，标题 Live 多为
# Live Studio/填充），判定在翻译后的中文标题上做，宁可不标不误标：
# 直播：①标题明写直播（排除演播室/新闻/填充/游戏中心等非赛事直播）
#       ②简介以「直播：/现场直播：」开头且是对阵赛事
#       ③同一对阵 ≥75 分钟时段在 ≥3 个频道近乎同时播（真直播多台联播；
#         重播循环通常单台，2 台同播多为同源联播/重播，不标）
# 重播：①标题含重播/回放/集锦/回顾/精选/Replay/Highlights 等
#       ②对阵时段 <60 分钟（beIN 式 30 分钟浓缩重播）
#       ③同一对阵在首播时段之后再次出现
#       ④频道单日 ≥8 场完整对阵时段（全天重播循环台），其中未判直播的
# 新闻/谈话/杂志类不标任何一种。
LIVE_PREFIX = "🔴现场直播 "
REPLAY_PREFIX = "【重播】"
_REPLAY_WORD_RE = re.compile(
    r"重播|回放|集锦|亮点|回顾|精选|硬木经典|经典比赛|经典赛事|经典日"
    r"|replay|highlights|condensed", re.I)
_LIVE_EXCLUDE_RE = re.compile(
    r"演播室|已验证直播|直播独家|独家报道|新闻|游戏中心|早间节目|直播间|赛前秀|赛前报道"
    r"|比赛日直播|全职现场直播|联赛直播$|除夕|flash"
    r"|live studio|verified live|live aid", re.I)
# 对阵两侧出现这些词说明是节目名不是队名（欢迎秀 - 日期、新闻简报 - 演播室）
_NOT_TEAM_RE = re.compile(
    r"演播室|新闻|简报|报道|节目|杂志|秀|故事|前瞻|访谈|采访|摘要|独家|已验证"
    r"|\d+月\d+日|周[一二三四五六日天]|\d{1,2}/\d{1,2}/\d{2,4}|news", re.I)
_DESC_LIVE_RE = re.compile(r"^(现场直播|直播)[：:]")
# 外语直播词：葡 Direto/Ao Vivo/Em Direto、西 En Directo/En Vivo、
# 意 Diretta、法 En Direct；标题翻译后可能保留原文或音译迪雷托
_FOREIGN_LIVE_RE = re.compile(
    r"\bdireto\b|ao vivo|em direto|en directo|en vivo|\bdiretta\b"
    r"|en direct\b|迪雷托|迪亚托", re.I)


def _parse_xmltv_time(s):
    """'20261226120000 +0000' -> epoch 秒，解析不了返回 None。"""
    if not s:
        return None
    m = re.match(r"(\d{14})\s*([+-]\d{4})?", s)
    if not m:
        return None
    import calendar
    t = time.strptime(m.group(1), "%Y%m%d%H%M%S")
    epoch = calendar.timegm(t)
    if m.group(2):
        sign = 1 if m.group(2)[0] == "+" else -1
        epoch -= sign * (int(m.group(2)[1:3]) * 3600 + int(m.group(2)[3:5]) * 60)
    return epoch


def _matchup_key(title):
    """对阵双方（无序）作键；不是对阵标题返回 None。"""
    t = re.sub(r"\([^)]*\)", "", title or "")  # 简称/原文括号不进对阵键
    if "对阵" in t:
        a, b = t.split("对阵", 1)
        a = re.split(r"[：:|-]", a)[-1].strip()
        b = re.split(r"\s+-\s+|[（(]", b)[0].strip()
        pair = (a, b)
    else:
        m = re.match(r"^([^-–—]{2,30})\s*[-–—]{1,2}\s*([^-–—]{2,30})$", t.strip())
        if not m:
            m = re.match(r"^(.{2,30}?)\s+v\s+(.{2,30})$", t.strip())
        if not m:
            return None
        pair = (m.group(1).strip(), m.group(2).strip())
    if not all(pair) or _NOT_TEAM_RE.search(pair[0]) or _NOT_TEAM_RE.search(pair[1]):
        return None
    # 队名后缀写法不一归一（2026-12-27 Calcio「考文垂市」vs 别台
    # 「考文垂城/考文垂」对阵键对不上、没进同播桶被密度规则误标重播）：
    # ≥3 字剥城/市后缀，2 字曼市->曼城
    def _norm(side):
        side = side.strip()
        if len(side) >= 3 and side[-1] in "城市":
            return side[:-1]
        if len(side) == 2 and side.endswith("市"):
            return side[:-1] + "城"
        return side
    return tuple(sorted(_norm(x) for x in pair))


# 泛称联赛标题（NFL Football / NFL 国家橄榄球联盟）对阵只在简介里：
# 不提取进标题，用户看不出打谁，直播判定也够不着（2026-12-27
# NFL Network 正直播华盛顿指挥官对阵明尼苏达维京人，标题只写
# 「NFL 国家橄榄球联盟」没提直播，用户当场指出）。
_GENERIC_LEAGUE_RE = re.compile(
    r"^(?:直播[：:]\s*)?(NFL|NBA|NHL|MLB|WNBA|NCAA)"
    r"(?:\s*(?:直播)?(?:美国|国家)?(?:橄榄球联盟|橄榄球|篮球|冰球|棒球|"
    r"Football|Basketball|Hockey|Baseball))?(?:\s*\d{2}/\d{2})?$", re.I)
_GENERIC_LEAGUE2_RE = re.compile(
    r"^美式橄榄球[：:]\s*(NFL)$", re.I)


# 简介对阵提取（2026-12-27 用户定：光抓标题不够，简介一起抓）。
# APTV 看不到简介、Emby 能看：简介完整保留在成品 desc 里供 Emby
# 显示，同时把简介里的对阵补进标题供 APTV 看。所有泛称/短标题都
# 适用，不只 NFL/NBA 联盟泛称；新闻/演播室/杂志类不补（简介里提
# 到的对阵多半是新闻内容，不是本节目对阵），提取两侧做散文过滤，
# 宁可不补不乱补。
_TITLE_NO_ENRICH_RE = re.compile(
    r"新闻|演播室|工作室|杂志|体育中心|故事|文档|纪录片|访谈|采访"
    r"|前瞻|节目页面|电视指南|暂停|付费节目|下一场|收藏|电影", re.I)
# 提取侧出现这些词说明是散文句子不是队名
_PROSE_SIDE_RE = re.compile(
    r"将在|已经|有机会|重温|经典的|上周|本周|作为|锁定|取得|连胜"
    r"|最近|对决中|比赛中|举行|力争|带领|领衔|失利后|拉开|进行一场"
    r"|期待|排名第|赛季|将于|20\d\d\s*年|频道信息|编辑|发现每一个"
    r"|也更?精彩|的胜利|争夺|较量|伟大|参加角逐|在这里|拉开帷幕"
    r"|闭幕海报|希望|渴望|击败|战胜|输给|赢得|全取|晋级|淘汰|获胜"
    r"|我们看到|他在|戏剧|赞助人|权力交接|结束时|战绩|实力最弱|替补球员|竞争者|[（(]\d+\s*[-:]\s*\d+[）)]")


def _clean_side(t, left=True):
    t = (t or "").strip(" ，。；：:、-–—")
    if left:
        # 只看最后一句/最后一个分句：前面多半是背景介绍
        t = re.split(r"[。；]", t)[-1].strip()
        if "，" in t:
            tail = t.rsplit("，", 1)[-1].strip()
            if len(tail) >= 2:
                t = tail
        t = re.sub(r"^(?:.*?)(?:决赛|半决赛|四分之一决赛|强赛|"
                   r"第\s*\d+\s*场比赛|比赛|直播|现场直播|重播|广播重播)"
                   r"[：:]\s*", "", t)
        t = re.sub(r"^(?:决赛|半决赛|四分之一决赛)\s+", "", t)
        t = re.sub(r"^(?:单打|双打|另外|收录有|今年的卫冕冠军|卫冕"
                   r"(?:世界)?冠军)[：:]?\s*", "", t)
        t = re.sub(r"^\d{4}\s*年\s*\d{1,2}\s*月\s*\d{1,2}\s*日(?:起)?"
                   r"[，,：:]?\s*", "", t)
        t = re.sub(r"^.*?(?:海报是|举行的|拉开帷幕[，,]?)", "", t) \
            if re.search(r"海报是|举行的", t) else t
        t = re.sub(r"^(?:从|在|来自)[^，。]{0,30}?"
                   r"(?:体育场|球场|球馆|中心|竞技场)(?:观看|举行)?\s*",
                   "", t)
        t = re.sub(r"^.*?(?:体育场|球场|球馆|竞技场|中心)的", "", t)
        t = re.sub(r"^(?:报道|转播|直播|现场直播)[：:]?\s*", "", t)
        t = re.sub(r"^(?:NHL|NBA|NFL|MLB)\s*(?:比赛|常规赛)(?:中)?"
                   r"[，,]?\s*", "", t, flags=re.I)
        t = re.sub(r"^(?:NHL|NBA|NFL|MLB)\s*中", "", t, flags=re.I)
        t = re.sub(r"^这是.+?的(?=.+队)", "", t)
        # 左侧尾巴的场馆/时间/赛事从句：X在Y体育场 / X将在Y中 / X于…日
        for _ in range(3):
            t2 = re.sub(
                r"(?:将)?(?:在|于)[^，。]{1,30}?"
                r"(?:体育场|球场|球馆|竞技场|中心|Arena|Stadium|Park|"
                r"中|上|举行|以一场|第\s*\d+\s*(?:轮|周|日)|"
                r"20\d\d\s*年[^，。]{0,15}?(?:日|周|轮))$",
                "", t, flags=re.I)
            t2 = re.sub(r"(?:将|在这里|主场|客场)$", "", t2)
            if t2 == t:
                break
            t = t2.strip()
    else:
        t = re.split(r"[，。；]", t)[0].strip()
        t = re.sub(r"^排名第\s*\d+\s*的", "", t)
        t = re.sub(r"^(?:被看好的|积分榜榜首的|来自[^，。]{0,12}?的)", "", t)
        if re.search(r"(?:巷|体育场|球场|球馆|竞技场|中心)的", t):
            t = re.sub(r"^.*?(?:巷|体育场|球场|球馆|竞技场|中心)的", "", t)
        t = re.sub(r"^(?:来自|在)[^，。]{0,25}?"
                   r"(?:体育场|球场|球馆)的?", "", t)
        t = re.sub(r"\s*(?:的比赛|比赛|参加.*|"
                   r"在[^，。]{0,30}?(?:体育场|球场|球馆|竞技场|中心)"
                   r"(?:举行|比赛)?|"
                   r"[（(](?:上午|下午|晚上)?\s*[\d.:：]+\s*点?\s*开球[）)]|"
                   r"[（(][^）)]*(?:体育场|Stadium|Arena|Park|Center|"
                   r"Centre)[^）)]*[）)]|"
                   r"\([^)]*(?:Stadium|Arena|Park|Center|Centre)[^)]*\))"
                   r"\s*$", "", t, flags=re.I)
    return t.strip(" ，。；：:、")


def _valid_side(t):
    if not (2 <= len(t) <= 40):
        return False
    if _NOT_TEAM_RE.search(t) or _PROSE_SIDE_RE.search(t):
        return False
    if re.match(r"^在[^，。]{0,20}?(?:体育馆|体育场|球场|球馆|中心|竞技场)$", t):
        return False
    if re.search(r"[。；！？]", t) or t.count(" ") > 6:
        return False
    return True


def _extract_desc_matchup(desc):
    """中文简介里提取对阵双方，提取不到/像散文返回 None。"""
    d = (desc or "").strip()
    if not d:
        return None
    pats = [
        # 牛仔队与美洲虎队在 NFL 常规赛中对阵
        (r"(.{2,50}?)与(.{2,50}?)(?:在[^，。]{0,25}?)?对阵", False),
        (r"(.{2,80}?)对阵\s*(.{2,80})", False),
        (r"(.{2,80}?)(?:主场|客场)?迎战\s*(.{2,80})", False),
        (r"(.{2,60}?)队(?:\([^)]*\))?与(.{2,40}?)队"
         r"(?:\([^)]*\))?(?:的比赛|比赛)", True),
    ]
    for pat, add_team in pats:
        m = re.search(pat, d)
        if not m:
            continue
        a, b = _clean_side(m.group(1), True), _clean_side(m.group(2), False)
        if add_team:
            a, b = a + "队", b + "队"
        if _valid_side(a) and _valid_side(b) and a != b:
            return a, b
    return None


# 散文简介对阵（2026-12-27 用户指出 DAZN 1 西班牙版标题就一个
# 「英超联赛」）：简介是散文「考文垂(Coventry)在面对哈维·阿隆索的
# 切尔西(Chelsea)时遇到了困难」，没有 vs/对阵字样，旧提取够不着。
# 用队名术语表扫简介里的队名（含括号英文原文），两队之间有面对/
# 迎战/迎来了/交锋等对阵线索才拼；只提一队（如泛称简介只提阿森纳
# 是卫冕冠军）、纪录片/职业生涯类散文不拼，宁缺毋滥。
_LEAGUE_ZH = {v for v in TEAM_GLOSSARY.values()
              if re.search(r"联赛|杯$|欧冠|欧联|欧协联", v)}
_ZH_TEAMS = sorted({v for v in TEAM_GLOSSARY.values()
                    if len(v) >= 2 and v not in _LEAGUE_ZH},
                   key=len, reverse=True)
# 简介里常见的队名省写 -> 术语表全名
_ZH_TEAM_ALIAS = {"纽卡斯尔": "纽卡斯尔联", "西汉姆": "西汉姆联",
                  "莱斯特": "莱斯特城", "利兹": "利兹联"}
_PROSE_CUE_RE = re.compile(
    r"面对|迎战|迎来了|迎来|对阵|交锋|相遇|碰面|造访|挑战|主场迎|客场")
_PROSE_NO_RE = re.compile(r"纪录片|职业生涯|回顾|的故事|传记|访谈")
_GENERIC_TITLE_RE = re.compile(
    r"^(?:🔴现场直播\s*|【重播】)?(?:英超联赛|英超|西甲|意甲|德甲|法甲"
    r"|欧冠联赛|欧冠|欧联杯|欧协联|亚冠[^：:]{0,6}|沙特联赛|法乙|西乙"
    r"|意乙|德乙|英冠|荷甲|葡超|土超|苏超|美职联|墨西哥联赛"
    r"|NFL[^：:]{0,12}|NBA[^：:]{0,12}|NHL[^：:]{0,12}|MLB[^：:]{0,12})$")


def _team_mentions(desc):
    """简介里队名出现位置 [(pos, 展示名, 规范名)]，长名优先不重叠。"""
    found = []
    # 括号英文原文：考文垂(Coventry) / 切尔西(Chelsea)，英文在术语表
    for m in re.finditer(r"([\u4e00-\u9fff]{2,10})\(([A-Za-z][^)]{1,40})\)", desc):
        en = m.group(2).strip()
        if en in TEAM_GLOSSARY and TEAM_GLOSSARY[en] not in _LEAGUE_ZH:
            # 中文部分可能粘上前文（哈维·阿隆索的切尔西(Chelsea)），
            # 展示名只用术语表规范名+括号英文
            canon = TEAM_GLOSSARY[en]
            found.append((m.start(), f"{canon}({en})", canon, m.end()))
    taken = [(s, e) for s, _, _, e in found]
    names = _ZH_TEAMS + sorted(_ZH_TEAM_ALIAS, key=len, reverse=True)
    for name in names:
        for m in re.finditer(re.escape(name), desc):
            if any(m.start() < e and m.end() > s for s, e in taken):
                continue
            canon = _ZH_TEAM_ALIAS.get(name, name)
            found.append((m.start(), canon, canon, m.end()))
            taken.append((m.start(), m.end()))
    found.sort()
    # 同一队重复提及只留第一次
    seen, out = set(), []
    for pos, disp, canon, end in found:
        if canon in seen:
            continue
        seen.add(canon)
        out.append((pos, disp, canon, end))
    return out


def _extract_prose_team_pair(desc):
    d = (desc or "").strip()
    if not d or _PROSE_NO_RE.search(d):
        return None
    ms = _team_mentions(d)
    if len(ms) < 2:
        return None
    (p1, disp1, _, e1), (p2, disp2, _, _e2) = ms[0], ms[1]
    between = d[e1:p2]
    if not _PROSE_CUE_RE.search(between):
        return None
    if len(ms) > 2:
        # 第三队须在后面的分句里（如「迎来了曼城队，落后阿森纳六分」
        # 阿森纳只是积分榜参照），否则三队混在一起分不清谁打谁
        tail = d[ms[1][3]:ms[2][0]]
        if not re.search(r"[，。；]", tail):
            return None
    return disp1, disp2


def enrich_title_from_desc(title, desc):
    """泛称/短标题 + 简介里有对阵 -> 标题带对阵；否则原样返回。

    简介本身不动（完整保留供 Emby 显示），这里只补标题给 APTV。
    """
    core = (title or "").strip()
    if not core or not desc:
        return title
    # 标题已有对阵（对阵/迎战/vs/v/@/x/斜杠/破折号对阵键）不重复补
    if re.search(r"对阵|迎战|VS|\bvs\.?\b|\bv\b|@|\bx\b|/|诉|与", core, re.I):
        return title
    _dash_tail = re.split(r"[-–—]", core)[-1].strip()
    if re.search(r"[-–—]", core) and not re.search(
            r"经典|集锦|亮点|回顾", _dash_tail):
        return title
    if _matchup_key(re.sub(r"^(🔴现场直播\s*|【重播】)", "", core)):
        return title
    if _TITLE_NO_ENRICH_RE.search(core) or len(core) > 42:
        return title
    pair = _extract_desc_matchup(desc)
    if not pair and _GENERIC_TITLE_RE.match(core):
        # 泛称联赛标题 + 散文简介：术语表扫两队+对阵线索才拼
        pair = _extract_prose_team_pair(desc)
    if not pair:
        return title
    a, b = pair
    # 标题里已经写了其中一方，多半是已具体化的标题，不硬凑
    bare = re.sub(r"\([^)]*\)|（[^）]*）", "", core)
    if (len(a) >= 3 and a[:3] in bare) or (len(b) >= 3 and b[:3] in bare):
        return title
    m = _GENERIC_LEAGUE_RE.match(core) or _GENERIC_LEAGUE2_RE.match(core)
    if m:
        return f"{m.group(1).upper()} {a}对阵{b}"
    new = f"{core}：{a}对阵{b}"
    return new if len(new) <= 84 else title


# 旧名保留（管线内外可能引用）
enrich_generic_league_title = enrich_title_from_desc


def mark_live_replay(items):
    """items: [{channel,start,stop,title,desc}]（中文标题），原地加前缀。

    返回 (直播条数, 重播条数)。
    """
    for p in items:
        p["_start"] = _parse_xmltv_time(p.get("start"))
        p["_stop"] = _parse_xmltv_time(p.get("stop"))
        p["_dur"] = ((p["_stop"] - p["_start"]) / 60
                     if p["_start"] is not None and p["_stop"] is not None
                     else None)
        p["_mu"] = (None if p["title"].startswith("下一场：")
                    else _matchup_key(p["title"]))
        p["_mark"] = None

    # 同一对阵按开始时间分桶：与桶首相差 ≤75 分钟算同一时段
    from collections import defaultdict
    groups = defaultdict(list)
    for p in items:
        if p["_mu"] and p["_start"] is not None:
            groups[p["_mu"]].append(p)
    for ps in groups.values():
        ps.sort(key=lambda p: p["_start"])
        buckets = []
        for p in ps:
            if buckets and p["_start"] - buckets[-1][0]["_start"] <= 75 * 60:
                buckets[-1].append(p)
            else:
                buckets.append([p])
        live_bucket = None
        for i, bucket in enumerate(buckets):
            chans = {p["channel"] for p in bucket}
            if len(chans) >= 3 and live_bucket is None:
                live_bucket = i  # 首个多台同播时段才是直播
            for p in bucket:
                if len(chans) >= 2:
                    p["_simul"] = True  # 多台同播大概率直播，不按密度标重播
                if (i == live_bucket and p["_dur"] and p["_dur"] >= 75
                        and not _REPLAY_WORD_RE.search(p["title"])):
                    p["_mark"] = "live"
                elif i > 0:
                    # 非首播时段多台同播只是同步重播（如 beIN AR/EN/4K
                    # 次日同播全场重播，2026-12-27 赫尔城-利物浦误标直播）
                    p["_repeat"] = True

    # 频道单日完整对阵密度（全天重播循环）
    day_count = defaultdict(int)
    for p in items:
        if p["_mu"] and p["_dur"] and p["_dur"] >= 75 and p.get("start"):
            day_count[(p["channel"], p["start"][:8])] += 1

    live_n = replay_n = 0
    for p in items:
        title, desc = p["title"], (p.get("desc") or "").strip()
        if title.startswith("下一场："):
            continue  # 球队 feed 占位块，不标直播/重播
        explicit_live = (
            ("直播" in title or title.startswith("现场")
             or _FOREIGN_LIVE_RE.search(title))
            and not re.search(r"不直播|非直播|没有直播", title)
            and not re.match(r"^(?:🔴)?(?:蓝色运动|Blue Sport).*直播$", title)
            and not _LIVE_EXCLUDE_RE.search(title)
            and not _REPLAY_WORD_RE.search(title)
            and not re.search(r"news|cnn", p["channel"], re.I)
            and (p["_mu"] or "对阵" in title or title.rstrip().endswith("直播")
                 or _FOREIGN_LIVE_RE.search(title)
                 or "锦标赛" in title))
        # 简介一起参与直播判定（2026-12-27 用户定）：简介明写直播/
        # 现场直播且是对阵/决赛/锦标赛赛事的标直播，新闻演播室除外
        desc_live = (
            (_DESC_LIVE_RE.match(desc)
             or "现场直播" in desc[:60]
             or re.search(r"(?:决赛|锦标赛|比赛)现场直播", desc))
            and ("对阵" in title or "对阵" in desc or "迎战" in desc
                 or "决赛" in title or "锦标赛" in title
                 or "决赛" in desc[:60])
            and not _REPLAY_WORD_RE.search(title)
            and not re.search(r"不直播|非直播", title)
            and not re.search(r"新闻|杂志|演播室|工作室|抽签", desc[:40])
            and not re.search(r"news|cnn", p["channel"], re.I))
        # 简介明写重播（重播：/广播重播：/完整比赛重播）且标题是对阵
        # 赛事的标重播，不靠标题猜
        desc_replay = (
            re.match(r"^(?:广播)?重播[：:]", desc)
            or "完整比赛重播" in desc
            or re.search(r"比赛重播[。．.]?$", desc[:80]))
        # NFL Network / Sky Sports NFL 是联盟台：完整对阵时段落在美东
        # 比赛窗口（UTC 17:00–次日 03:00，即美东中午–晚间）且不是
        # 同对阵重播桶的，按直播标。源标题泛称、无 Live 字样，靠
        # 多台同播（≥3）够不着（独家场次常只有 1–2 台同播）。
        # 白天 UTC 时段（美东清晨）多为重播，不标。
        nfl_league_live = (
            p["channel"] in ("NFLNetwork.us@SD", "SkySportsNFL.gb@SD")
            and p["_mu"] and p["_dur"] and p["_dur"] >= 120
            and not p.get("_repeat")
            and not _REPLAY_WORD_RE.search(title)
            and p["_start"] is not None
            and (time.gmtime(p["_start"]).tm_hour >= 17
                 or time.gmtime(p["_start"]).tm_hour <= 2))
        # NFL RedZone 标题「直播：NFL RedZone」无对阵、简介明写现场直播
        redzone_live = (
            "RedZone" in title and "直播" in title
            and "现场直播" in desc)
        if desc_replay and not explicit_live:
            p["_mark"] = "replay"
        elif (p["_mark"] == "live" or explicit_live or desc_live
                or nfl_league_live or redzone_live):
            p["_mark"] = "live"
        elif _REPLAY_WORD_RE.search(title):
            p["_mark"] = "replay"
        elif (p.get("_event") and (p["_mu"] or "对阵" in title
                                   or "—" in title or "–" in title)
              and p["_start"] is not None
              and p["_start"] < time.time() - 3 * 3600):
            # 赛事对阵已过时段且没明写直播的默认重播（网球旧赛漏标教训）；
            # 未来/正在播的不标，避免把待播直播误标重播
            p["_mark"] = "replay"
        elif p["_mu"] and p["_dur"] is not None and p["_dur"] < 60:
            p["_mark"] = "replay"
        elif p.get("_repeat"):
            p["_mark"] = "replay"
        elif (p["_mu"] and p["_dur"] and p["_dur"] >= 75 and not p.get("_simul")
              and day_count.get((p["channel"], (p.get("start") or "")[:8]), 0) >= 8):
            p["_mark"] = "replay"
            p["_density"] = True  # 仅密度推断，下面的同播传播可推翻

    # 直播同播传播（2026-12-27 Ziggo TGL 漏判）：同一场真直播各台
    # 写法不一（「现场 TGL：波士顿对阵汽车城」/「TGL 高尔夫联赛」+
    # 简介对阵），对阵键凑不齐 ≥3 台同播、标题又不写直播的台漏标。
    # 已判直播的对阵双方队名都出现在另一台同时段（±75 分钟）完整
    # 时段的标题/简介里，就跟标直播；重播词/同步重播桶不传播。
    live_items = [p for p in items if p["_mark"] == "live" and p["_mu"]
                  and p["_start"] is not None]
    for p in items:
        if p.get("_repeat") or p["_start"] is None:
            continue
        if p["_mark"] and not (p["_mark"] == "replay" and p.get("_density")):
            continue
        if not p["_dur"] or p["_dur"] < 75:
            continue
        if _REPLAY_WORD_RE.search(p["title"]):
            continue
        hay = p["title"] + " " + (p.get("desc") or "")
        for q in live_items:
            if q["channel"] == p["channel"]:
                continue
            if abs(q["_start"] - p["_start"]) > 75 * 60:
                continue
            toks = []
            for side in q["_mu"]:
                side = re.split(r"[：:]", side)[-1].strip()
                side = re.split(r"[，,、]", side)[0].strip()
                side = re.sub(r"^(?:现场|直播)\s*", "", side)
                if len(side) >= 3 and side[-1] in "城市":
                    side = side[:-1]
                if len(side) >= 2:
                    toks.append(side)
            if len(toks) == 2 and all(t in hay for t in toks):
                p["_mark"] = "live"
                break

    for p in items:
        title = p["title"]
        if p["_mark"] == "live":
            live_n += 1
            if not title.startswith("🔴"):
                clean = re.sub(r"^直播[：:]\s*", "", title)
                if clean.startswith("现场直播"):
                    p["title"] = "🔴" + clean
                else:
                    # 「现场世界飞镖锦标赛」式机翻去掉现场再加标准前缀
                    clean = re.sub(r"^现场\s*", "", clean)
                    p["title"] = LIVE_PREFIX + clean
        elif p["_mark"] == "replay":
            replay_n += 1
            if not title.startswith(REPLAY_PREFIX):
                p["title"] = REPLAY_PREFIX + title
        for k in ("_start", "_stop", "_dur", "_mu", "_mark", "_repeat", "_simul", "_density"):
            p.pop(k, None)
    return live_n, replay_n


def _load_panel_map():
    """panel 订阅扩充映射（panel_epg_map.json，可缺省）。

    channels: 额外想要的频道 [{id,name}]（并入 channels.json 的 wanted）
    remap_sources: [{name,url,map:{源id:目标id},days}] 现成 XMLTV 源
      按映射表过滤+改 id 后并入；days 为保留窗口（今起 N 天，默认 4），
      防球队占位/9 天节目撑爆翻译与成品。panel_bindings 只给
      panel 订阅 update.py 用，管线不读。
    """
    path = os.path.join(BASE, "panel_epg_map.json")
    if not os.path.exists(path):
        return {"channels": [], "remap_sources": []}
    return json.load(open(path, encoding="utf-8"))


# Now TV 官网 EPG（用户 GitHub EPGCollector/nowtv 同源接口
# nowplayer.now.com/tvguide/epglist，zh_HK 中文标题）。
# 台号 -> panel tvg-id；635-637/616/617 事件槽平时无节目，
# 有赛程时官网自动出，绑定保留。批量 8 个会随机空返回，用 4 个一批。
NOWTV_MAP = {
    "630": ["nowSportsPrime.hk"],
    "631": ["nowSports1.hk"],
    "632": ["nowSports2.hk"],
    "633": ["nowSports3.hk", "nowSports3.hk@SD"],
    "634": ["nowSports4.hk"],
    "635": ["nowSports5.hk", "nowSports5.hk@SD"],
    "636": ["nowSports6.hk", "nowSports6.hk@SD"],
    "637": ["nowSports7.hk"],
    "616": ["nowSports616.hk"],
    "617": ["nowSports617.hk"],
    "621": ["nowPremierSports1.hk"], "622": ["nowPremierSports2.hk"],
    "623": ["nowPremierSports3.hk"], "624": ["nowPremierSports4.hk"],
    "625": ["nowPremierSports5.hk"], "626": ["nowPremierSports6.hk"],
    "627": ["nowPremierSports7.hk"], "628": ["nowPremierSports8.hk"],
}


def fetch_nowtv(wanted, days=4):
    """返回 programmes 列表（与 parse_guide 同格式）。失败返回 []。"""
    import datetime as _dt
    ids = [i for i, tgts in NOWTV_MAP.items() if any(t in wanted for t in tgts)]
    progs = []
    tz8 = _dt.timezone(_dt.timedelta(hours=8))
    for day in range(days):
        for i in range(0, len(ids), 4):
            batch = ids[i:i + 4]
            qs = "&".join(f"channelIdList[]={c}" for c in batch)
            url = (f"https://nowplayer.now.com/tvguide/epglist?{qs}"
                   f"&day={day}&locale=zh_HK&lang=zh")
            # curl 拉: urllib 对官网常 IncompleteRead; 不用 download()
            # (90s 超时+重试+curl 兜底, 20 批能拖爆 1800s 总超时)
            data = None
            for _att in range(2):
                try:
                    import subprocess as _sp
                    out = _sp.run(
                        ["curl", "-s", "--max-time", "20", "-A", UA,
                         "-e", "https://nowplayer.now.com/tv-guide", url],
                        capture_output=True, timeout=30).stdout
                    data = json.loads(out)
                    break
                except Exception as e:
                    print("nowtv fetch failed", batch, day, e)
                    time.sleep(2)
            if data is None:
                continue
            if not isinstance(data, list):
                continue
            for cid, plist in zip(batch, data):
                if not isinstance(plist, list):
                    continue
                for p in plist:
                    if not p.get("start") or not p.get("end") or not p.get("name"):
                        continue
                    fmt = lambda ts: _dt.datetime.fromtimestamp(
                        ts / 1000, tz8).strftime("%Y%m%d%H%M%S +0800")
                    for tgt in NOWTV_MAP[cid]:
                        if tgt in wanted:
                            progs.append({
                                "channel": tgt, "start": fmt(p["start"]),
                                "stop": fmt(p["end"]),
                                "title": str(p["name"]).strip(),
                                "desc": "", "sub": "", "cat": ""})
            time.sleep(0.5)
    return progs


def main():
    channels = json.load(open(os.path.join(BASE, "channels.json"), encoding="utf-8"))
    panel_map = _load_panel_map()
    known = {c["id"] for c in channels}
    for c in panel_map.get("channels", []):
        if c["id"] not in known:
            channels.append(c)
            known.add(c["id"])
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

    # panel 扩充源：现成 XMLTV 按映射表改 id 并入（优先级低于 extra 抓取，
    # 高于 kanya/broadcastatlas，见 _prio）。窗口过滤防占位节目灌爆。
    now_epoch = time.time()
    for spec in panel_map.get("remap_sources", []):
        name = "remap:" + spec["name"]
        id_map = {k: v for k, v in spec["map"].items() if v in wanted}
        days = spec.get("days", 4)
        try:
            data = download(spec["url"])
            chans, progs = parse_guide(data, set(id_map))
        except Exception as e:
            per_source[name] = {"ok": False, "error": str(e)[:200]}
            print(name, "FAILED", e)
            continue
        new = kept = 0
        for p in progs:
            start = _parse_xmltv_time(p.get("start"))
            if start is not None and not (
                    now_epoch - 36 * 3600 <= start <= now_epoch + days * 86400):
                continue
            p["channel"] = id_map[p["channel"]]
            # 球队 feed 占位块模板中文化，不送机翻、不标直播
            m = re.match(r"^Next game:\s*(.+?)\s+at\s+(.+?)\s+at\s+.*$",
                         p["title"])
            if m:
                p["title"] = f"下一场：{m.group(1)} 对阵 {m.group(2)}"
                p["desc"] = ""
            kept += 1
            key = (p["channel"], p["start"], p["stop"], p["title"])
            if key not in all_progs:
                p["source"] = name
                all_progs[key] = p
                new += 1
        per_source[name] = {"ok": True, "channels": len({id_map[c] for c in chans}),
                            "programmes": kept, "new_programmes": new}
        print(name, per_source[name])

    # Now TV 官网源（官方中文节目单，优先级最高，见 _prio）
    try:
        nt_progs = fetch_nowtv(wanted)
    except Exception as e:
        nt_progs = []
        print("nowtv FAILED", e)
    nt_new = 0
    for p in nt_progs:
        key = (p["channel"], p["start"], p["stop"], p["title"])
        if key not in all_progs:
            p["source"] = "nowtv-official"
            all_progs[key] = p
            nt_new += 1
    per_source["nowtv-official"] = {
        "ok": bool(nt_progs),
        "channels": len({p["channel"] for p in nt_progs}),
        "programmes": len(nt_progs), "new_programmes": nt_new}
    print("nowtv-official", per_source["nowtv-official"])

    # 同台重叠去重：按来源优先级（bein.com 官方优先）再按开始时间，
    # 与已保留节目时间重叠的丢弃，避免 APTV 显示错位/重复节目。
    def _prio(p):
        src = p.get("source", "")
        if src == "nowtv-official":
            return 0
        if src == "extra:bein.com.xml":
            return 0
        if src.startswith("extra:"):
            return 1
        if src.startswith("remap:"):
            return 2
        return 3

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

    # 翻译后统一判定直播/重播并加标题前缀
    # 简介完整保留在 desc 输出（Emby 能显示简介），同时用简介补
    # 标题对阵/赛事/直播判定（APTV 看不到简介，只看标题）
    event_n = enrich_n = 0
    for p in progs:
        # 缓存命中也过 fix_terms，旧缓存里的机翻笑话（如气球对决）自动修正
        orig_title, orig_desc = p["title"], p["desc"]
        p["title"] = fix_terms(p["title"], cache.get(p["title"], p["title"]))
        p["desc"] = fix_terms(p["desc"], cache.get(p["desc"], p["desc"])) if p["desc"] else ""
        # 赛事名提到标题前（源标题/副标题/分类/简介里真有才加，没有不编）
        ev = extract_event(orig_title, p.get("sub", ""), p.get("cat", ""),
                           orig_desc, p["title"])
        p["_event"] = ev
        if ev:
            p["title"] = ev + " " + p["title"]
            event_n += 1
        enriched = enrich_title_from_desc(p["title"], p["desc"])
        if enriched != p["title"]:
            enrich_n += 1
            p["title"] = enriched
    print(f"event prefix added={event_n} desc-matchup enriched={enrich_n}")
    live_n, replay_n = mark_live_replay(progs)
    for p in progs:
        p.pop("_event", None); p.pop("sub", None); p.pop("cat", None)
    print(f"marked live={live_n} replay={replay_n}")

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
        t.text = p["title"]
        if p["desc"]:
            d = ET.SubElement(pe, "desc", {"lang": "zh"})
            d.text = p["desc"]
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
        "desc_matchup_enriched": enrich_n,
        "programmes_with_desc": sum(1 for p in progs if p["desc"]),
        "marked_live": live_n,
        "marked_replay": replay_n,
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
