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
    # 国家队（常见）
    "Spain": "西班牙", "Argentina": "阿根廷", "France": "法国",
    "Germany": "德国", "Italy": "意大利", "Portugal": "葡萄牙",
    "Netherlands": "荷兰", "Belgium": "比利时", "Croatia": "克罗地亚",
    "Brazil": "巴西", "Uruguay": "乌拉圭", "Colombia": "哥伦比亚",
    "Mexico": "墨西哥", "Japan": "日本", "South Korea": "韩国",
    "Australia": "澳大利亚", "Morocco": "摩洛哥", "Senegal": "塞内加尔",
    "Nigeria": "尼日利亚", "Cameroon": "喀麦隆", "Ghana": "加纳",
}
_GLOSSARY_RE = re.compile(
    r"(?<![A-Za-zÀ-ÿ])(" + "|".join(
        re.escape(k) for k in sorted(TEAM_GLOSSARY, key=len, reverse=True)
    ) + r")(?![A-Za-zÀ-ÿ])")


def apply_glossary(text):
    """队名/赛事术语替换 + vs 中文化；缓存命中与新翻译都走这里。"""
    if not text:
        return text
    text = _GLOSSARY_RE.sub(lambda m: TEAM_GLOSSARY[m.group(1)], text)
    text = re.sub(r"\s+vs\.?\s+", " 对阵 ", text)
    return text



def fix_terms(src, dst):
    if 'court' in src.lower():
        dst = dst.replace('中央法院', '中央球场').replace('法院', '球场')
    return apply_glossary(dst)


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
        t.text = apply_glossary(cache.get(p["title"], p["title"]))
        if p["desc"]:
            d = ET.SubElement(pe, "desc", {"lang": "zh"})
            d.text = apply_glossary(cache.get(p["desc"], p["desc"]))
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
