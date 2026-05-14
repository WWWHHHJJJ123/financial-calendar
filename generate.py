import json
import hashlib
import logging
import re
from datetime import date, datetime, timedelta
from pathlib import Path

import requests
from ics import Calendar, Event, DisplayAlarm
from dateutil.rrule import rrule, MONTHLY, YEARLY

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger(__name__)

OUTPUT_DIR = Path("output")
OUTPUT_DIR.mkdir(exist_ok=True)
ICS_FILE = OUTPUT_DIR / "calendar.ics"

TZ_BEIJING = "Asia/Shanghai"
TZ_NY = "America/New_York"
TZ_LONDON = "Europe/London"
TZ_TOKYO = "Asia/Tokyo"
TZ_FRANKFURT = "Europe/Berlin"

CAT_COLORS = {
    "央行会议": "#FF0000",
    "中国经济数据": "#FF6600",
    "美国经济数据": "#0066FF",
    "欧洲经济数据": "#0099CC",
    "日本经济数据": "#CC0066",
    "中国重要会议": "#CC0000",
    "债券发行": "#996600",
    "OPEC/能源": "#008000",
    "加密货币": "#FF9900",
    "地缘政治": "#800080",
}


def event_id(title, dt):
    return hashlib.md5(f"{title}{dt.isoformat()}".encode()).hexdigest()[:8]


def make_event(title, dt, category, description="", location="", tz=TZ_BEIJING):
    e = Event()
    e.name = f"[{category}] {title}"
    e.begin = dt.isoformat()
    e.make_all_day()
    e.uid = event_id(title, dt) + "@financial-calendar"
    e.categories = [category]
    if description:
        e.description = description
    if location:
        e.location = location

    alarm = DisplayAlarm(trigger=timedelta(hours=9))
    e.alarms.append(alarm)

    return e


# ═══════════════════════════════════════════
# 中国市场
# ═══════════════════════════════════════════

def china_political_meetings(year):
    """中国重要政治会议"""
    events = []
    # 两会通常在3月初
    events.append(make_event(
        "全国两会（人大+政协）开幕",
        date(year, 3, 5),
        "中国重要会议",
        "关注政府工作报告中的GDP目标、财政赤字率、专项债额度等关键数字"
    ))
    events.append(make_event(
        "全国两会闭幕（总理记者会）",
        date(year, 3, 11),
        "中国重要会议",
        "总理答记者问，关注政策信号"
    ))
    # 中央经济工作会议通常在12月中旬
    events.append(make_event(
        "中央经济工作会议（预计）",
        date(year, 12, 15),
        "中国重要会议",
        "定调下一年经济政策方向，最重要的经济会议之一"
    ))
    # 政治局会议（每季度经济议题）
    for m, label in [(4, "一季度经济"), (7, "半年经济"), (10, "三季度经济"), (12, "四季度经济")]:
        events.append(make_event(
            f"政治局会议（{label}议题）",
            date(year, m, 25),
            "中国重要会议",
            "分析当前经济形势，部署下阶段政策"
        ))
    # 央行货政委例会
    for m in [1, 4, 7, 10]:
        events.append(make_event(
            "央行货币政策委员会季度例会",
            date(year, m, 15),
            "央行会议",
            "关注货币政策基调变化：稳健/宽松/紧缩"
        ))
    return events


def china_economic_data(year):
    """中国经济数据发布时间（按月推算）"""
    events = []
    data_items = [
        ("CPI / PPI", 9, "通胀数据，直接影响货币政策空间"),
        ("PMI（官方制造业+非制造业）", 30, "每月最后一天发布，经济先行指标"),
        ("财新PMI", 3, "中小企业和出口导向型企业的景气度"),
        ("社融/M2/新增人民币贷款", 10, "信用周期核心指标，A股流动性风向标"),
        ("进出口贸易数据", 7, "关注出口增速和贸易顺差变化"),
        ("工业增加值/社消零售总额/固定资产投资", 15, "实体经济三大核心数据"),
        ("GDP（季度）", 16, "季度经济增速"),
        ("LPR报价日", 20, "贷款市场报价利率，每月20日"),
        ("MLF操作日", 15, "中期借贷便利，央行流动性管理工具"),
        ("70城房价指数", 15, "房地产市场温度计"),
    ]
    for name, day, desc in data_items:
        for month in range(1, 13):
            try:
                d = date(year, month, min(day, 28))
            except ValueError:
                d = date(year, month, 28)
            events.append(make_event(name, d, "中国经济数据", desc, tz=TZ_BEIJING))

    return events


# ═══════════════════════════════════════════
# 美国市场
# ═══════════════════════════════════════════

def us_fomc_meetings(year):
    """FOMC 利率决议会议时间（2026年预计）"""
    events = []
    fomc_dates_2026 = [
        (1, 28), (3, 18), (5, 6), (6, 17),
        (7, 29), (9, 16), (11, 5), (12, 16),
    ]
    for m, d in fomc_dates_2026:
        events.append(make_event(
            "FOMC 利率决议 + 点阵图/经济展望" if m in [3, 6, 9, 12] else "FOMC 利率决议",
            date(year, m, d),
            "央行会议",
            "美联储利率决议，全球资产定价的锚。季末会议有点阵图和经济展望。注意次日凌晨2:00（北京时间）公布",
            "Washington DC",
            TZ_NY,
        ))
    # 会议纪要（决议后3周）
    for m, d in fomc_dates_2026:
        minute_date = date(year, m, d) + timedelta(weeks=3)
        events.append(make_event(
            "FOMC 会议纪要",
            minute_date,
            "央行会议",
            "更详细的讨论内容，关注委员对利率路径的分歧"
        ))
    return events


def us_economic_data(year):
    """美国经济数据发布时间"""
    events = []
    data_map = {
        "CPI（消费者物价指数）": (12, "最核心通胀指标，直接影响加息/降息预期"),
        "PPI（生产者物价指数）": (13, "通胀前瞻指标"),
        "PCE（个人消费支出物价指数）": (27, "美联储最看重的通胀指标"),
        "非农就业 + 失业率": (7, "每月第一个周五，就业市场核心数据"),
        "GDP（季度）": (26, "季度经济增速"),
        "ISM 制造业 PMI": (1, "制造业景气度"),
        "ISM 服务业 PMI": (3, "服务业景气度"),
        "零售销售": (15, "消费支出数据"),
        "消费者信心指数（密歇根大学）": (14, "消费者信心前瞻"),
        "JOLTS 职位空缺": (2, "劳动力市场供需状况"),
    }
    for name, (day, desc) in data_map.items():
        for month in range(1, 13):
            try:
                d = date(year, month, min(day, 28))
            except ValueError:
                d = date(year, month, 28)
            events.append(make_event(name, d, "美国经济数据", desc, tz=TZ_NY))
    return events


# ═══════════════════════════════════════════
# 欧洲市场
# ═══════════════════════════════════════════

def ecb_meetings(year):
    """欧央行利率决议"""
    events = []
    ecb_dates_2026 = [
        (1, 22), (3, 12), (4, 23), (6, 11),
        (7, 23), (9, 10), (10, 29), (12, 17),
    ]
    for m, d in ecb_dates_2026:
        events.append(make_event(
            "ECB 利率决议",
            date(year, m, d),
            "央行会议",
            "欧央行利率决议，影响欧元和欧债。注意北京时间20:45公布，21:30拉加德发布会",
            "Frankfurt",
            TZ_FRANKFURT,
        ))
    return events


def boe_meetings(year):
    """英央行利率决议"""
    events = []
    boe_dates = [(2, 5), (3, 26), (5, 7), (6, 25), (8, 6), (9, 24), (11, 5), (12, 17)]
    for m, d in boe_dates:
        events.append(make_event(
            "BOE 利率决议",
            date(year, m, d),
            "央行会议",
            "英国央行利率决议，影响英镑",
            "London",
            TZ_LONDON,
        ))
    return events


# ═══════════════════════════════════════════
# 日本市场
# ═══════════════════════════════════════════

def boj_meetings(year):
    """日本央行利率决议"""
    events = []
    boj_dates = [(1, 23), (3, 19), (4, 28), (6, 19), (7, 30), (9, 18), (10, 30), (12, 18)]
    for m, d in boj_dates:
        events.append(make_event(
            "BOJ 利率决议 + 经济展望" if m in [1, 4, 7, 10] else "BOJ 利率决议",
            date(year, m, d),
            "央行会议",
            "日本央行利率决议。注意如有变动可能引发日元剧烈波动，影响套息交易",
            "Tokyo",
            TZ_TOKYO,
        ))
    return events


# ═══════════════════════════════════════════
# OPEC/能源
# ═══════════════════════════════════════════

def opec_meetings(year):
    """OPEC+ 会议"""
    events = []
    opec_dates = [(6, 1), (12, 1)]
    for m, d in opec_dates:
        events.append(make_event(
            "OPEC+ 部长级会议",
            date(year, m, d),
            "OPEC/能源",
            "决定产量政策，直接影响油价。每半年一次",
            "Vienna",
        ))
    # 每月联合监督委员会
    for m in range(1, 13):
        if (m, 1) not in [(6, 1), (12, 1)]:
            events.append(make_event(
                "OPEC+ JMMC 会议",
                date(year, m, 3),
                "OPEC/能源",
                "联合部长级监督委员会，评估减产执行情况"
            ))
    return events


# ═══════════════════════════════════════════
# 加密货币
# ═══════════════════════════════════════════

def crypto_events(year):
    """加密货币重要事件"""
    events = []
    # BTC 减半（2028年下一次），2026年暂无
    events.append(make_event(
        "BTC ETF 季度再平衡（预计）",
        date(year, 3, 31),
        "加密货币",
        "机构ETF调仓窗口"
    ))
    events.append(make_event(
        "BTC ETF 季度再平衡（预计）",
        date(year, 6, 30),
        "加密货币",
        "机构ETF调仓窗口"
    ))
    events.append(make_event(
        "BTC ETF 季度再平衡（预计）",
        date(year, 9, 30),
        "加密货币",
        "机构ETF调仓窗口"
    ))
    events.append(make_event(
        "BTC ETF 季度再平衡（预计）",
        date(year, 12, 31),
        "加密货币",
        "机构ETF调仓窗口"
    ))
    # 加密货币相关监管日期
    events.append(make_event(
        "欧盟 MiCA 法规全面实施日",
        date(2026, 7, 1),
        "加密货币",
        "欧盟加密资产市场监管法规全面生效"
    ))
    return events


# ═══════════════════════════════════════════
# 在线源抓取
# ═══════════════════════════════════════════

def fetch_investing_calendar():
    """尝试从 Investing.com 抓取财经日历（公开页面解析）"""
    events = []
    try:
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
        }
        url = "https://www.investing.com/economic-calendar/"
        resp = requests.get(url, headers=headers, timeout=15)
        if resp.status_code == 200:
            # 页面中含有嵌入的 JSON 数据
            match = re.search(r'"eventData"\s*:\s*(\[.+?\])', resp.text, re.DOTALL)
            if match:
                raw = match.group(1)
                data = json.loads(raw)
                for item in data[:100]:
                    try:
                        title = item.get("name", item.get("event", ""))
                        dt_str = item.get("date", "")
                        country = item.get("country", "")
                        importance = item.get("importance", "")

                        if not title or not dt_str:
                            continue
                        dt = datetime.strptime(dt_str[:10], "%Y-%m-%d").date()
                        category = "美国经济数据" if country == "US" else "经济数据"
                        if importance == "3":
                            category = "重要经济数据"

                        events.append(make_event(title, dt, category, f"{country} | importance={importance}"))
                    except Exception:
                        continue
            log.info(f"Investing.com: 抓取到 {len(events)} 个事件")
    except Exception as e:
        log.warning(f"Investing.com 抓取失败: {e}")
    return events


def fetch_fed_speeches():
    """抓取美联储官员讲话日历"""
    # 美联储官网通常有公开的讲话日历
    events = []
    try:
        headers = {"User-Agent": "Mozilla/5.0"}
        url = "https://www.federalreserve.gov/newsevents/calendar.htm"
        resp = requests.get(url, headers=headers, timeout=15)
        if resp.status_code == 200:
            # 匹配日期和事件标题
            matches = re.findall(
                r'(\d{4}-\d{2}-\d{2})[^<]*</[^>]*>[^<]*<[^>]*>([^<]+)',
                resp.text
            )
            for dt_str, title in matches:
                try:
                    dt = datetime.strptime(dt_str, "%Y-%m-%d").date()
                    title = title.strip()
                    if title and len(title) > 5:
                        events.append(make_event(
                            title, dt, "央行会议",
                            "美联储官员讲话/活动"
                        ))
                except ValueError:
                    continue
            log.info(f"美联储日历: 抓取到 {len(events)} 个事件")
    except Exception as e:
        log.warning(f"美联储日历抓取失败: {e}")
    return events


# ═══════════════════════════════════════════
# 主流程
# ═══════════════════════════════════════════

def build_calendar():
    year = date.today().year
    cal = Calendar()

    all_events = []

    # 中国市场
    all_events.extend(china_political_meetings(year))
    all_events.extend(china_economic_data(year))

    # 美国市场
    all_events.extend(us_fomc_meetings(year))
    all_events.extend(us_economic_data(year))

    # 欧洲
    all_events.extend(ecb_meetings(year))
    all_events.extend(boe_meetings(year))

    # 日本
    all_events.extend(boj_meetings(year))

    # OPEC
    all_events.extend(opec_meetings(year))

    # 加密货币
    all_events.extend(crypto_events(year))

    # 在线抓取（补充精确日期）
    try:
        online_events = fetch_investing_calendar()
        all_events.extend(online_events)
    except Exception as e:
        log.warning(f"在线抓取跳过: {e}")

    try:
        fed_events = fetch_fed_speeches()
        all_events.extend(fed_events)
    except Exception as e:
        log.warning(f"美联储日历抓取跳过: {e}")

    # 去重 + 添加到日历
    seen = set()
    for e in all_events:
        cal.events.add(e)
        seen.add(e.uid)

    # 写入文件
    with open(ICS_FILE, "w", encoding="utf-8") as f:
        f.write(cal.serialize())

    log.info(f"日历已生成: {ICS_FILE} ({len(cal.events)} 个事件)")

    # 也输出一份带统计的 JSON 方便调试
    stats = {}
    for e in cal.events:
        cat = list(e.categories)[0] if e.categories else "Other"
        stats[cat] = stats.get(cat, 0) + 1
    log.info(f"事件分布: {json.dumps(stats, ensure_ascii=False, indent=2)}")

    # 输出 index.html 方便 GitHub Pages 展示
    index_html = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<title>财经日历</title>
<style>
  body {{ font-family: -apple-system, sans-serif; max-width: 800px; margin: 2rem auto; padding: 0 1rem; }}
  h1 {{ color: #333; }}
  .link {{ background: #f0f7ff; padding: 1rem; border-radius: 8px; margin: 1rem 0; }}
  code {{ background: #eee; padding: 2px 6px; border-radius: 3px; word-break: break-all; }}
  table {{ border-collapse: collapse; width: 100%; }}
  td, th {{ padding: 6px 12px; text-align: left; border-bottom: 1px solid #ddd; }}
</style>
</head>
<body>
<h1>财经日历订阅</h1>
<p>共 {len(cal.events)} 个事件，每日自动更新</p>
<div class="link">
  <strong>订阅链接（复制到手机日历）：</strong><br>
  <code id="url"></code>
  <button onclick="copy()" style="margin-top:8px;padding:6px 16px;">复制链接</button>
</div>
<h2>使用说明</h2>
<ol>
  <li><strong>iPhone</strong>: 设置 → 日历 → 账户 → 添加账户 → 其他 → 添加已订阅的日历 → 粘贴链接</li>
  <li><strong>Android</strong>: Google 日历 → 设置 → 添加日历 → 通过网址 → 粘贴链接</li>
  <li><strong>华为/小米等</strong>: 日历App → 设置 → 订阅日历 → 添加 → 粘贴链接</li>
</ol>
<h2>事件分布</h2>
<table>
<tr><th>类别</th><th>数量</th></tr>
{"".join(f'<tr><td>{k}</td><td>{v}</td></tr>' for k, v in sorted(stats.items()))}
</table>
<p style="color:#999;font-size:12px;">最后更新: {datetime.now().strftime("%Y-%m-%d %H:%M UTC")}</p>
<script>
document.getElementById('url').textContent = window.location.href.replace('index.html', 'calendar.ics');
function copy() {{
  navigator.clipboard.writeText(document.getElementById('url').textContent);
  alert('已复制！');
}}
</script>
</body>
</html>"""
    (OUTPUT_DIR / "index.html").write_text(index_html, encoding="utf-8")


if __name__ == "__main__":
    build_calendar()