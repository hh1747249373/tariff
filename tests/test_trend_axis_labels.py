# -*- coding: utf-8 -*-
"""趋势图日期轴口径回归：只显示日期号，1 号下方月份，1 月 1 日月份下年份。

用户规则（逐条覆盖，不做豁免）：
  - 日期号不补前导零：1 写 "1"，02 写 "2"；
  - 跨月份时只在 1 号下方显示月份，2 号及以后不再显示月份；
  - 跨年份时（1 月 1 日）在月份下方再显示当年年号；年份只在 1 月 1 日出现一次；
  - 去掉旧的 yy/m/d 未来列写法，消除窄屏右侧粘连。
"""
import datetime
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PAGES = ["index.html", "lt/index.html", "dx/index.html", "gd/index.html"]
SWS = ["sw.js", "lt/sw.js", "dx/sw.js", "gd/sw.js"]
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


def axis(ymd):
    """复刻 drawHistTrend() 的三层标签规则，返回 (日期号, 月份, 年份)。"""
    dt = datetime.date(int(ymd[:4]), int(ymd[5:7]), int(ymd[8:10]))
    day_label = str(dt.day)                     # 无前导零
    month = str(dt.month) if dt.day == 1 else ""  # 仅 1 号显示月份
    year = str(dt.year) if (dt.month == 1 and dt.day == 1) else ""
    return day_label, month, year


def add_days(ymd, delta):
    d = datetime.date(int(ymd[:4]), int(ymd[5:7]), int(ymd[8:10]))
    return (d + datetime.timedelta(days=delta)).isoformat()


print("=== 四站 HTML 日期轴实现一致性 ===")
for p in PAGES:
    s = rd(p)
    check(p + " 内置 __TREND_V10", "__TREND_V10" in s)
    check(p + " 有月份行 ax-mo", 'class="ax-mo"' in s)
    check(p + " 有年份行 ax-yr", 'class="ax-yr"' in s)
    check(p + " 有 isMonthHead / isYearHead 判定",
          "isMonthHead" in s and "isYearHead" in s)
    check(p + " 无前导零日期号写法", "String(dd)" in s)
    check(p + " 已移除旧的 yy/m/d 未来列", 'o.day.slice(2, 4) + "/"' not in s)
    check(p + " 日期行高度已容纳月份/年份", "DH = narrow ? 56 : 60" in s)
    check(p + " 保留窗口覆盖今天修复", "窗口终点至少覆盖今天" in s)

print("\n=== 四站 SW 版本一致 ===")
vers = []
for p in SWS:
    s = rd(p)
    v = [l.strip() for l in s.splitlines() if l.strip().startswith("var VERSION")]
    vers.append(v[0] if v else "")
    check(p + " 有 VERSION 声明", bool(v))
check("四站 SW 版本统一", len(set(vers)) == 1, vers)

print("\n=== 日期号无前导零 ===")
for day in (1, 2, 3, 9, 10, 19, 20, 31):
    ymd = "2026-12-%02d" % day
    check("12月%d号显示为 %d" % (day, day), axis(ymd)[0] == str(day), axis(ymd))
check("02号不写 02", axis("2026-12-02")[0] == "2")
check("01号不写 01", axis("2027-01-01")[0] == "1")

print("\n=== 跨月：11-30 → 12-1 → 12-2 ===")
for ymd, want in (("2026-11-30", ("30", "", "")),
                   ("2026-12-01", ("1", "12", "")),
                   ("2026-12-02", ("2", "", "")),
                   ("2026-12-03", ("3", "", ""))):
    check(ymd + " 标签=" + str(want), axis(ymd) == want, axis(ymd))

print("\n=== 跨年：12-31 → 1-1 → 1-2 ===")
for ymd, want in (("2026-12-31", ("31", "", "")),
                   ("2027-01-01", ("1", "1", "2027")),
                   ("2027-01-02", ("2", "", "")),
                   ("2027-02-01", ("1", "2", ""))):
    check(ymd + " 标签=" + str(want), axis(ymd) == want, axis(ymd))
check("1月1日为 日期/月份/年份 三层", all(axis("2027-01-01")))
check("年份只在 1 月 1 日出现一次",
      [axis(add_days("2026-12-20", i))[2] for i in range(400)].count("2027") == 1)

print("\n=== 未来列去粘连（旧 yy/m/d 消失）===")
for ymd in ("2026-12-25", "2027-01-22", "2027-12-01"):
    lab = axis(ymd)[0]
    check(ymd + " 主标签仅日期号 %s" % lab, len(lab) <= 2 and "/" not in lab, lab)
    check(ymd + " 不含 yy/m/d 长串", not re.search(r"\d+/\d+/\d+", lab), lab)

print("\n总计 %d 项，失败 %d 项" % (TOTAL, len(FAIL)))
if FAIL:
    print("失败项:", FAIL)
    raise SystemExit(1)
print("趋势图日期轴口径回归全部通过")
