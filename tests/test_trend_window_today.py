# -*- coding: utf-8 -*-
"""趋势图「今天」窗口回归：数据滞后子站也必须把今天纳入 15 天窗口。

背景：旧 trendSeries() 把 15 天窗口终点钉在「最后记录日」，某站数据滞后
（如 gd 最后记录日 12-18、今天 12-20）时，今天这一列不在图里，浅黄「今天」
小三角随之消失，也无法直观看出数据滞后。修复为窗口终点至少抬到今天，并用
今天+14 天封顶，避免极远未来记录日把今天挤出窗口。
"""
import datetime
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PAGES = ["index.html", "lt/index.html", "dx/index.html", "gd/index.html"]
SWS = ["sw.js", "lt/sw.js", "dx/sw.js", "gd/sw.js"]
TREND_DAYS = 15
FAIL, TOTAL = [], 0


def check(name, cond, extra=""):
    global TOTAL
    TOTAL += 1
    print(("PASS " if cond else "FAIL ") + name
          + ((" :: " + str(extra)) if not cond else ""))
    if not cond:
        FAIL.append(name)


def rd(p):
    return open(os.path.join(ROOT, p), encoding="utf-8").read()


def add_days(ymd, delta):
    d = datetime.date(int(ymd[:4]), int(ymd[5:7]), int(ymd[8:10]))
    return (d + datetime.timedelta(days=delta)).isoformat()


def window(last, today):
    """复刻 trendSeries() 的窗口终点规则。"""
    end_cap = add_days(today, TREND_DAYS - 1)
    if not last or last < today:
        last = today
    if last > end_cap:
        last = end_cap
    return [add_days(last, -i) for i in range(TREND_DAYS - 1, -1, -1)]


print("=== 四站 HTML 内联趋势实现 ===")
for p in PAGES:
    s = rd(p)
    check(p + " 内置 __TREND_V10", "__TREND_V10" in s)
    check(p + " 无蓝色柱 tb-pre", 'class="tb-pre"' not in s)
    check(p + " 无三色图例 trend-lg", 'class="trend-lg"' not in s)
    check(p + " 含当日明细二级页 tdMask", 'id="tdMask"' in s)
    check(p + " 含点击热区 td-hit", "td-hit" in s)
    check(p + " 含窗口终点覆盖今天修复", "窗口终点至少覆盖今天" in s)
    check(p + " 浅黄今天三角 #fde68a", '#fde68a' in s)

print("\n=== 四站 SW 版本一致 ===")
vers = []
for p in SWS:
    s = rd(p)
    v = [l.strip() for l in s.splitlines() if l.strip().startswith("var VERSION")]
    vers.append(v[0] if v else "")
    check(p + " 有 VERSION 声明", bool(v))
check("四站 SW 版本统一", len(set(vers)) == 1, vers)

print("\n=== 数据滞后场景：窗口必须含今天 ===")
today = "2026-12-20"
for lag in (0, 1, 2, 5, 14, 30, 90):
    last = add_days(today, -lag) if lag else today
    w = window(last, today)
    check("滞后 %d 天：窗口 15 列" % lag, len(w) == TREND_DAYS, w)
    check("滞后 %d 天：窗口含今天" % lag, today in w, w)
    check("滞后 %d 天：终点不早于今天" % lag, w[-1] >= today, w)
    check("滞后 %d 天：终点不越过今天+14天" % lag,
          w[-1] <= add_days(today, TREND_DAYS - 1), w)
    check("滞后 %d 天：起点为终点-14天" % lag,
          w[0] == add_days(w[-1], -(TREND_DAYS - 1)), w)
# 极远未来记录日不得把今天挤出窗口
w = window(add_days(today, 400), today)
check("极远未来记录日：窗口仍含今天", today in w, w)
# 无任何记录时窗口仍覆盖今天
w = window("", today)
check("无记录：窗口仍含今天", today in w, w)

print("\n总计 %d 项，失败 %d 项" % (TOTAL, len(FAIL)))
if FAIL:
    print("失败项:", FAIL)
    raise SystemExit(1)
print("趋势图今天窗口回归全部通过")
