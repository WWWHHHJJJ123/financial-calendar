import json
import hashlib
import logging
import re
import os
import pickle
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import quote

import requests
from ics import Calendar, Event, DisplayAlarm

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger(__name__)

OUTPUT_DIR = Path("output")
OUTPUT_DIR.mkdir(exist_ok=True)
ICS_FILE = OUTPUT_DIR / "calendar.ics"
CACHE_FILE = Path("cache.pkl")

# ── 工具函数 ─────────────────────────────────────────

def event_id(title, dt):
    return hashlib.md5(f"{title}{dt.isoformat()}".encode()).hexdigest()[:8]


def make_event(title, dt, category, description="", url=""):
    """创建日历事件，带利好/利空标注和链接"""
    e = Event()
    e.name = title
    e.begin = dt.isoformat()
    e.make_all_day()
    e.uid = event_id(title, dt) + "@financial-calendar"
    e.categories = [category]

    # 描述：解读 + 链接
    desc_parts = []
    if description:
        desc_parts.append(description)
    if url:
        desc_parts.append(f"详情: {url}")
    if desc_parts:
        e.description = "\n\n".join(desc_parts)

    # URL 附加到事件
    if url:
        e.url = url

    # 当天早上提醒
    alarm = DisplayAlarm(trigger=timedelta(hours=9))
    e.alarms.append(alarm)

    return e


def _clean_num(v):
    """清理数值字符串: '0.7%' → 0.7, '1.2M' → 1200000, '-2.5B' → -2500000000"""
    if v is None:
        return None
    s = str(v).strip().replace("&nbsp;", "").replace("%", "").replace(",", "")
    # 处理 K/M/B 后缀
    s = s.upper()
    try:
        if s.endswith("K"):
            return float(s[:-1]) * 1000
        elif s.endswith("M"):
            return float(s[:-1]) * 1000000
        elif s.endswith("B"):
            return float(s[:-1]) * 1000000000
        return float(s)
    except (ValueError, TypeError):
        return None


def impact_label(actual, forecast, previous):
    """判断利好/利空"""
    a = _clean_num(actual)
    f = _clean_num(forecast)
    if a is None or f is None:
        return ""
    if abs(f) < 0.0001:
        return ""
    diff = a - f
    pct = (diff / abs(f)) * 100
    if pct > 0.5:
        return "🟢 利好"
    elif pct < -0.5:
        return "🔴 利空"
    else:
        return "⚪ 中性"


def format_value(v):
    """格式化数值"""
    n = _clean_num(v)
    if n is None:
        return str(v).replace("&nbsp;", "").strip() if v else "N/A"
    if abs(n) >= 10000:
        return f"{n:,.0f}"
    elif abs(n) >= 1:
        return f"{n:.2f}"
    else:
        return f"{n:.4f}"


# ── 预设数据（固定会议 + 数据发布日历）─────────────────

def china_political_meetings(year):
    events = []
    events.append(make_event(
        "📋 全国两会开幕",
        date(year, 3, 5),
        "中国重要会议",
        "政府工作报告：GDP目标、财政赤字率、专项债额度 → 决定全年政策基调",
        "https://www.gov.cn/"
    ))
    events.append(make_event(
        "📋 全国两会闭幕 / 总理记者会",
        date(year, 3, 11),
        "中国重要会议",
        "总理答记者问，关注经济政策和改革信号",
        "https://www.gov.cn/"
    ))
    events.append(make_event(
        "📋 中央经济工作会议（预计）",
        date(year, 12, 15),
        "中国重要会议",
        "定调下一年经济政策方向，最重要的经济会议",
        "https://www.gov.cn/"
    ))
    for m, label in [(4, "一季度"), (7, "半年"), (10, "三季度"), (12, "四季度")]:
        events.append(make_event(
            f"📋 政治局会议（{label}经济）",
            date(year, m, 25),
            "中国重要会议",
            "分析当前经济形势，部署下阶段政策方向",
            "https://www.gov.cn/"
        ))
    for m in [1, 4, 7, 10]:
        events.append(make_event(
            "🏦 央行货币政策委员会例会",
            date(year, m, 15),
            "央行会议",
            "货币政策基调信号：稳健/宽松/紧缩",
            "http://www.pbc.gov.cn/"
        ))
    return events


def china_economic_data(year):
    events = []
    items = [
        ("CPI / PPI 月度数据", 9, "通胀指标，影响货币政策空间", "https://www.stats.gov.cn/"),
        ("PMI（官方制造业+非制造业）", 30, "经济先行指标，>50扩张 <50收缩", "https://www.stats.gov.cn/"),
        ("财新PMI", 3, "中小企业及出口导向景气度", "https://www.investing.com/economic-calendar/chinese-caixin-manufacturing-pmi-711"),
        ("社融 / M2 / 新增贷款", 10, "信用周期核心指标，A股流动性风向标", "http://www.pbc.gov.cn/"),
        ("进出口贸易数据", 7, "出口增速和贸易顺差变化", "http://www.customs.gov.cn/"),
        ("工业增加值 / 社消零售 / 固投", 15, "实体经济三大核心月度数据", "https://www.stats.gov.cn/"),
        ("GDP（季度）", 16, "季度经济增速", "https://www.stats.gov.cn/"),
        ("LPR 报价日", 20, "贷款市场报价利率，影响房贷和企业融资成本", "http://www.pbc.gov.cn/"),
        ("MLF 操作日", 15, "中期借贷便利，央行流动性调节工具", "http://www.pbc.gov.cn/"),
        ("70城房价指数", 15, "房地产温度计", "https://www.stats.gov.cn/"),
    ]
    for name, day, desc, url in items:
        for month in range(1, 13):
            try:
                d = date(year, month, min(day, 28))
            except ValueError:
                d = date(year, month, 28)
            events.append(make_event(name, d, "中国经济数据", desc, url))
    return events


def us_fomc_meetings(year):
    events = []
    fomc = [(1, 28), (3, 18), (5, 6), (6, 17), (7, 29), (9, 16), (11, 5), (12, 16)]
    for m, d in fomc:
        is_sep = m in [3, 6, 9, 12]
        events.append(make_event(
            "🏦 FOMC 利率决议" + (" + 点阵图/经济展望" if is_sep else ""),
            date(year, m, d),
            "央行会议",
            "次日凌晨2:00(北京时间)公布。季末会议有点阵图和经济展望，市场波动最大",
            "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm"
        ))
        events.append(make_event(
            "📄 FOMC 会议纪要",
            date(year, m, d) + timedelta(weeks=3),
            "央行会议",
            "详细讨论内容，关注委员对利率路径的分歧",
            "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm"
        ))
    return events


def us_economic_data(year):
    events = []
    items = [
        ("CPI 消费者物价指数", 12, "最核心通胀指标，直接决定加息/降息预期", "https://www.investing.com/economic-calendar/cpi-733"),
        ("PPI 生产者物价指数", 13, "通胀前瞻指标，CPI的前奏", "https://www.investing.com/economic-calendar/producer-price-index-738"),
        ("PCE 物价指数", 27, "美联储最看重的通胀指标", "https://www.investing.com/economic-calendar/pce-price-index-905"),
        ("非农就业 + 失业率", 7, "每月第一个周五，就业市场最核心数据", "https://www.investing.com/economic-calendar/nonfarm-payrolls-227"),
        ("GDP（季度）", 26, "季度经济增速", "https://www.investing.com/economic-calendar/gdp-375"),
        ("ISM 制造业 PMI", 1, "制造业景气度", "https://www.investing.com/economic-calendar/ism-manufacturing-pmi-173"),
        ("ISM 服务业 PMI", 3, "服务业景气度", "https://www.investing.com/economic-calendar/ism-non-manufacturing-pmi-176"),
        ("零售销售", 15, "消费支出数据，经济动力核心", "https://www.investing.com/economic-calendar/retail-sales-256"),
        ("密歇根消费者信心", 14, "消费者信心前瞻指标", "https://www.investing.com/economic-calendar/michigan-consumer-sentiment-102"),
        ("JOLTS 职位空缺", 2, "劳动力市场供需状况", "https://www.investing.com/economic-calendar/jolts-job-openings-1057"),
    ]
    for name, day, desc, url in items:
        for month in range(1, 13):
            try:
                d = date(year, month, min(day, 28))
            except ValueError:
                d = date(year, month, 28)
            events.append(make_event(name, d, "美国经济数据", desc, url))
    return events


def ecb_boe_boj_meetings(year):
    events = []
    ecb = [(1, 22), (3, 12), (4, 23), (6, 11), (7, 23), (9, 10), (10, 29), (12, 17)]
    for m, d in ecb:
        events.append(make_event(
            "🏦 ECB 欧央行利率决议",
            date(year, m, d),
            "央行会议",
            "北京时间20:45公布，21:30拉加德发布会",
            "https://www.ecb.europa.eu/press/calendars/mgcgc/html/index.en.html"
        ))
    boe = [(2, 5), (3, 26), (5, 7), (6, 25), (8, 6), (9, 24), (11, 5), (12, 17)]
    for m, d in boe:
        events.append(make_event(
            "🏦 BOE 英央行利率决议",
            date(year, m, d),
            "央行会议",
            "影响英镑汇率和英债",
            "https://www.bankofengland.co.uk/news"
        ))
    boj = [(1, 23), (3, 19), (4, 28), (6, 19), (7, 30), (9, 18), (10, 30), (12, 18)]
    for m, d in boj:
        events.append(make_event(
            "🏦 BOJ 日央行利率决议" + (" + 经济展望" if m in [1, 4, 7, 10] else ""),
            date(year, m, d),
            "央行会议",
            "如有变动可能引发日元剧烈波动，影响套息交易和全球风险资产",
            "https://www.boj.or.jp/en/mopo/mpmsche_minu/index.htm"
        ))
    return events


def opec_and_crypto_events(year):
    events = []
    events.append(make_event("🛢️ OPEC+ 部长级会议", date(year, 6, 1), "OPEC/能源",
        "决定产量政策，直接影响油价。半年一次", "https://www.opec.org/opec_web/en/"))
    events.append(make_event("🛢️ OPEC+ 部长级会议", date(year, 12, 1), "OPEC/能源",
        "决定产量政策，直接影响油价。半年一次", "https://www.opec.org/opec_web/en/"))
    for m in range(1, 13):
        if m not in (6, 12):
            events.append(make_event("🛢️ OPEC+ JMMC 监督会议", date(year, m, 3), "OPEC/能源",
                "联合部长级监督委员会，评估减产执行情况"))
    # 加密货币
    for m in [3, 6, 9, 12]:
        events.append(make_event(f"₿ BTC ETF 季度再平衡", date(year, m, 28), "加密货币",
            "机构ETF调仓窗口，关注资金流向", "https://www.investing.com/crypto/bitcoin"))
    events.append(make_event("₿ 欧盟 MiCA 法规全面实施", date(2026, 7, 1), "加密货币",
        "欧盟加密资产市场监管法规全面生效", "https://www.esma.europa.eu/"))
    return events


# ── 实时数据抓取：Investing.com ──────────────────────

def fetch_investing_data():
    """
    抓取 Investing.com 财经日历，获取 actual/forecast/previous。
    Investing.com 的 API 返回 JSON 包装的 HTML 片段，需要正则解析。
    """
    events = []
    cache = _load_cache()

    # 缓存 2 小时内不重复请求
    if cache.get("investing_ts"):
        age = (datetime.now() - cache["investing_ts"]).total_seconds()
        if age < 7200:
            return cache.get("investing_events", [])

    try:
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
            "Referer": "https://www.investing.com/economic-calendar/",
            "X-Requested-With": "XMLHttpRequest",
        }

        url = "https://www.investing.com/economic-calendar/Service/getCalendarFilteredData"
        resp = requests.get(url, headers=headers, timeout=20)
        if resp.status_code != 200:
            log.warning(f"Investing.com HTTP {resp.status_code}")
            return events

        raw = resp.json()
        html = raw.get("data", "")
        if not html:
            log.warning("Investing.com 返回空数据")
            return events

        # 用正则拆分每行 <tr ...> ... </tr>
        rows = re.findall(r'<tr[^>]*event_attr_ID="(\d+)"[^>]*data-event-datetime="([^"]+)"[^>]*>(.*?)</tr>', html, re.DOTALL)

        country_map = {
            "USD": "US", "GBP": "GB", "EUR": "EU", "JPY": "JP",
            "CNY": "CN", "CAD": "CA", "AUD": "AU", "NZD": "NZ", "CHF": "CH",
        }

        cat_map = {
            "US": "美国经济数据", "CN": "中国经济数据",
            "EU": "欧洲经济数据", "JP": "日本经济数据",
            "GB": "欧洲经济数据", "CA": "美国经济数据",
        }

        for attr_id, dt_str, row_html in rows:
            try:
                # 跳过节假日
                if "Holiday" in row_html and "event_attr_ID" not in row_html:
                    continue

                # 事件名
                name_match = re.search(r'class="left event"[^>]*>(.*?)</td>', row_html, re.DOTALL)
                if not name_match:
                    continue
                name = re.sub(r'<[^>]+>', '', name_match.group(1)).strip()
                name = re.sub(r'\s+', ' ', name)
                if not name or len(name) < 3:
                    continue

                # actual / forecast / previous
                act_m = re.search(r'class="[^"]*\bact\b[^"]*"[^>]*>([^<]+)', row_html)
                fore_m = re.search(r'class="[^"]*\bfore\b[^"]*"[^>]*>([^<]+)', row_html)
                prev_m = re.search(r'class="[^"]*\bprev\b[^"]*"[^>]*>([^<]+)', row_html)

                actual = act_m.group(1).strip() if act_m else None
                forecast = fore_m.group(1).strip() if fore_m else None
                previous = prev_m.group(1).strip() if prev_m else None

                # 清理 &nbsp;
                if actual == "&nbsp;":
                    actual = None
                if forecast == "&nbsp;":
                    forecast = None
                if previous == "&nbsp;":
                    previous = None

                # 重要级别
                imp_m = re.search(r'data-img_key="bull(\d)"', row_html)
                importance = imp_m.group(1) if imp_m else "1"

                # 日期
                dt = datetime.strptime(dt_str[:10], "%Y/%m/%d").date()

                # 货币 → 国家
                curr_m = re.search(r'<td[^>]*flagCur[^>]*>\s*(?:<[^>]*>)*\s*(\w+)', row_html, re.DOTALL)
                country = "US"
                if curr_m:
                    curr = curr_m.group(1).strip()
                    if curr in country_map:
                        country = country_map[curr]

                cat = cat_map.get(country, "经济数据")

                # 链接
                link_match = re.search(r'href="(/economic-calendar/[^"]+)"', row_html)
                url_link = ""
                if link_match:
                    url_link = "https://www.investing.com" + link_match.group(1)

                # 构建描述
                desc_parts = []
                if previous:
                    desc_parts.append(f"前值: {format_value(previous)}")
                if forecast:
                    desc_parts.append(f"预期: {format_value(forecast)}")
                if actual:
                    desc_parts.append(f"实际: {format_value(actual)}")
                    label = impact_label(actual, forecast, previous)
                    if label:
                        desc_parts.append(f"→ {label}")

                desc = " | ".join(desc_parts) if desc_parts else f"重要性: {importance}"

                # 标题加标签
                title = name
                if actual and forecast and actual != forecast:
                    label = impact_label(actual, forecast, previous)
                    if label:
                        title = f"{label} {name}"

                if importance == "3":
                    title = "⭐ " + title

                events.append(make_event(title, dt, cat, desc, url_link))

            except Exception:
                continue

        log.info(f"Investing.com: 抓取到 {len(events)} 条实时数据")

        cache["investing_ts"] = datetime.now()
        cache["investing_events"] = events
        _save_cache(cache)

    except Exception as e:
        log.warning(f"Investing.com 抓取失败: {e}")
        events = cache.get("investing_events", [])

    return events


# ── 实时数据抓取：ForexFactory（备用源）────────────────

def fetch_forexfactory():
    """ForexFactory 日历抓取（备用）"""
    events = []
    try:
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
        }
        url = "https://www.forexfactory.com/calendar"
        resp = requests.get(url, headers=headers, timeout=15)
        if resp.status_code != 200:
            return events

        # FF 的日历数据通常在 JS 里
        match = re.search(r'window\.__INITIAL_STATE__\s*=\s*({.+?});', resp.text, re.DOTALL)
        if not match:
            return events

        data = json.loads(match.group(1))
        cal_entries = data.get("calendar", {}).get("entries", {})

        for entry_id, entry in cal_entries.items():
            try:
                name = entry.get("name", "").strip()
                country = entry.get("country", "").strip()
                date_str = entry.get("date", "")
                actual = entry.get("actual", "")
                forecast = entry.get("forecast", "")
                previous = entry.get("previous", "")
                impact = entry.get("impact", "")

                if not name or not date_str:
                    continue

                dt = datetime.strptime(date_str[:10], "%Y-%m-%d").date()

                if country not in ("US", "CN", "DE", "FR", "JP", "GB", "EU"):
                    continue

                cat_map = {"US": "美国经济数据", "CN": "中国经济数据",
                           "DE": "欧洲经济数据", "FR": "欧洲经济数据",
                           "EU": "欧洲经济数据", "JP": "日本经济数据",
                           "GB": "欧洲经济数据"}
                cat = cat_map.get(country, "经济数据")

                desc_parts = []
                if previous:
                    desc_parts.append(f"前值:{previous}")
                if forecast:
                    desc_parts.append(f"预期:{forecast}")
                if actual:
                    desc_parts.append(f"实际:{actual}")
                    label = impact_label(actual, forecast, previous)
                    if label:
                        desc_parts.append(label)

                title = name
                if actual and forecast:
                    label = impact_label(actual, forecast, previous)
                    if label:
                        title = f"{label} {name}"

                url_link = f"https://www.forexfactory.com/calendar?day={dt.isoformat()}"

                events.append(make_event(
                    title, dt, cat,
                    " | ".join(desc_parts) if desc_parts else f"影响: {impact}",
                    url_link
                ))
            except Exception:
                continue

        log.info(f"ForexFactory: 抓取到 {len(events)} 条数据")

    except Exception as e:
        log.warning(f"ForexFactory 抓取失败: {e}")

    return events


# ── 缓存 ────────────────────────────────────────────

def _load_cache():
    try:
        if CACHE_FILE.exists():
            with open(CACHE_FILE, "rb") as f:
                return pickle.load(f)
    except Exception:
        pass
    return {}


def _save_cache(data):
    try:
        with open(CACHE_FILE, "wb") as f:
            pickle.dump(data, f)
    except Exception:
        pass


# ── 主流程 ──────────────────────────────────────────

def build_calendar():
    year = date.today().year
    cal = Calendar()
    all_events = []

    # 先加实时数据（actual/forecast/previous），优先级高
    all_events.extend(fetch_investing_data())

    # 再加预设事件（被实时数据覆盖的跳过）
    all_events.extend(china_political_meetings(year))
    all_events.extend(china_economic_data(year))
    all_events.extend(us_fomc_meetings(year))
    all_events.extend(us_economic_data(year))
    all_events.extend(ecb_boe_boj_meetings(year))
    all_events.extend(opec_and_crypto_events(year))

    # 去重：按 (日期, 类别, 名称关键词) 过滤重复
    cal = Calendar()
    seen = set()
    for e in all_events:
        # 用日期 + 类别 + 名称前20字符做去重key
        key = (e.begin.isoformat(), list(e.categories)[0] if e.categories else "", e.name[:30])
        if key in seen:
            continue
        seen.add(key)
        cal.events.add(e)

    with open(ICS_FILE, "w", encoding="utf-8") as f:
        f.write(cal.serialize())

    log.info(f"日历已生成: {ICS_FILE} ({len(cal.events)} 个事件)")

    # 统计
    stats = {}
    realtime_count = 0
    for e in cal.events:
        cat = list(e.categories)[0] if e.categories else "Other"
        stats[cat] = stats.get(cat, 0) + 1
        if "🔴" in e.name or "🟢" in e.name:
            realtime_count += 1
    log.info(f"事件分布: {json.dumps(stats, ensure_ascii=False, indent=2)}")
    log.info(f"其中 {realtime_count} 个事件带有实时利好/利空标注")

    # 生成 index.html
    index_html = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>财经日历订阅</title>
<style>
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{ font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif; background: #f5f5f5; color: #333; }}
  .container {{ max-width: 720px; margin: 0 auto; padding: 1.5rem 1rem; }}
  .card {{ background: #fff; border-radius: 12px; padding: 1.5rem; margin-bottom: 1rem; box-shadow: 0 1px 3px rgba(0,0,0,.08); }}
  h1 {{ font-size: 1.5rem; margin-bottom: .5rem; }}
  h2 {{ font-size: 1.1rem; margin: 1rem 0 .5rem; }}
  .url-box {{ background: #f0f7ff; border: 1px solid #b8d4f0; border-radius: 8px; padding: 1rem; margin: .8rem 0; word-break: break-all; }}
  .url-box code {{ font-size: .85rem; color: #0066cc; }}
  button {{ background: #0066cc; color: #fff; border: none; padding: 8px 20px; border-radius: 6px; font-size: .9rem; cursor: pointer; }}
  button:hover {{ background: #0052a3; }}
  ol {{ padding-left: 1.2rem; }}
  li {{ margin: .4rem 0; line-height: 1.6; }}
  .stats {{ display: flex; flex-wrap: wrap; gap: 8px; margin: .8rem 0; }}
  .tag {{ display: inline-block; padding: 3px 10px; border-radius: 20px; font-size: .8rem; color: #fff; }}
  .tag.red {{ background: #e53935; }}
  .tag.orange {{ background: #f57c00; }}
  .tag.blue {{ background: #1e88e5; }}
  .tag.purple {{ background: #7b1fa2; }}
  .tag.green {{ background: #388e3c; }}
  .tag.gold {{ background: #f9a825; color: #333; }}
  .tag.cyan {{ background: #00838f; }}
  .footer {{ text-align: center; color: #999; font-size: .75rem; margin-top: 1.5rem; }}
  .legend {{ display: flex; gap: 1rem; flex-wrap: wrap; margin: .5rem 0; font-size: .85rem; }}
  .legend span {{ display: flex; align-items: center; gap: 4px; }}
</style>
</head>
<body>
<div class="container">
  <div class="card">
    <h1>财经日历订阅</h1>
    <p style="color:#666;margin-bottom:.5rem;">覆盖中国/美国/欧洲/日本 — 经济数据 + 央行会议 + 重要政治事件</p>
    <div class="legend">
      <span>🟢 利好</span> <span>🔴 利空</span> <span>⚪ 中性</span>
      <span style="margin-left:8px;">数据发布后自动标注</span>
    </div>
    <div class="stats">
      {"".join(f'<span class="tag {["red","orange","blue","purple","green","gold","cyan"][i%7]}">{k}: {v}</span>' for i, (k, v) in enumerate(sorted(stats.items())))}
    </div>
    <p style="font-size:.85rem;color:#888;">共 {len(cal.events)} 个事件，含 {realtime_count} 条实时数据 · 每日自动更新</p>
  </div>

  <div class="card">
    <h2>订阅链接</h2>
    <div class="url-box">
      <code id="url"></code>
    </div>
    <button onclick="copy()">复制链接</button>
  </div>

  <div class="card">
    <h2>手机订阅方法</h2>
    <ol>
      <li><strong>iPhone</strong>: 设置 → 日历 → 账户 → 添加账户 → 其他 → 添加已订阅的日历 → 粘贴链接</li>
      <li><strong>Android原生</strong>: Google日历 → 设置 → 添加日历 → 通过网址 → 粘贴链接</li>
      <li><strong>华为/小米/OPPO</strong>: 日历App → 设置 → 订阅日历 → 添加 → 粘贴链接</li>
    </ol>
  </div>

  <div class="card">
    <h2>数据来源</h2>
    <p style="font-size:.85rem;line-height:1.8;">
      Investing.com 实时经济数据（含前值/预期/实际值）<br>
      美联储 FOMC 官方日历<br>
      欧央行/英央行/日央行 官方会议日历<br>
      中国国家统计局 数据发布时间表<br>
      OPEC 官方会议日历
    </p>
  </div>

  <p class="footer">每日 UTC 0:00 自动更新 · 最后更新: {datetime.utcnow().strftime("%Y-%m-%d %H:%M")} UTC</p>
</div>
<script>
document.getElementById('url').textContent = window.location.href.replace('index.html', 'calendar.ics');
function copy() {{
  navigator.clipboard.writeText(document.getElementById('url').textContent);
  alert('已复制！去手机日历粘贴即可');
}}
</script>
</body>
</html>"""
    (OUTPUT_DIR / "index.html").write_text(index_html, encoding="utf-8")


if __name__ == "__main__":
    build_calendar()