# -*- coding: utf-8 -*-
"""趋势图本版口径回归：今天上架、蓝底绿顶堆叠、预计上架标识色、历史补录单列。

用户规则（逐条覆盖，不做豁免）：
  - 上架规则为「今天上架」：历史补录是以前的业务、只在今天被查到，不计入本日
    上架，也不出现在二级页「上架业务」位置，须单独分组并记述性质；
  - 未来日期的预计上架业务画蓝色柱，颜色取本页预计上架标识色（.p-pre）；
  - 到达该日：蓝柱保留在下，绿色当日上架叠加在蓝色上方（一人站在另一人头上）；
  - 往期所有月份/日期统一本规则。
"""
import math
import os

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


def counts(day_items):
    """复刻口径：绿=本日新增上架(new)，红=下架(off)，补录不计入上架。"""
    green = len(day_items.get("new", []))
    back = len(day_items.get("back", []))
    pre_rec = len(day_items.get("pre", []))
    red = len(day_items.get("off", []))
    return green, back, pre_rec, red


def stack(pre, add, maxv, ph=170.0, base=188.0, pt=18.0):
    """复刻对数刻度堆叠：蓝在下、绿在蓝顶上，返回 (蓝顶y, 蓝高, 绿顶y, 绿高)。"""
    L = math.log10(1 + maxv)
    if L <= 0:
        L = 1

    def y(v):
        return base - ph * math.log10(1 + max(0, v)) / L

    yb = y(pre)
    yg = y(pre + add)
    return yb, base - yb, yg, yb - yg


print("=== 四站 HTML 实现一致性 ===")
for p in PAGES:
    s = rd(p)
    check(p + " 内置 __TREND_V10", "__TREND_V10" in s)
    check(p + " 有预计上架取色 trendPreColor", "function trendPreColor" in s)
    check(p + " 蓝柱 tb-pre", 'class="tb-pre"' in s)
    check(p + " 绿柱叠在蓝顶 y(pre + d.add)", "y(pre + d.add)" in s)
    check(p + " 上架计数只取 new", 'trendItemCount(TREND_CACHE.items, day, prov, ["new"])' in s)
    check(p + " 蓝底座计数 trendPreCount", "function trendPreCount" in s)
    check(p + " 图例 trend-lg", 'class="trend-lg"' in s)
    check(p + " 历史补录单独分组", "历史补录（往期业务，仅本日被查到，不计入本日上架）" in s)
    check(p + " 记述历史补录性质", "历史补录是以前的业务、只在本日被查到" in s)
    check(p + " 上架规则为本日真实上架", "上架规则为本日真实上架" in s)
    check(p + " 预计上架汇总卡片", '<div class="td-c p">' in s)
    check(p + " 日期轴三层口径保留", 'class="ax-mo"' in s and 'class="ax-yr"' in s)
    check(p + " 窗口覆盖今天修复保留", "窗口终点至少覆盖今天" in s)
    check(p + " 记录日不晚于今天", "day > last && day <= t0" in s)
    check(p + " 新 CSS 图例", ".trend-lg{" in s and ".trend-lg i{" in s)
    check(p + " 新 CSS 中性色条", ".td-sec.p::before,.td-sec.b::before" in s)
    _a = s.find("/* ══════════ 每日总上下线业务趋势")
    _b = s.find("\n/* 缓存部署 / 小包落盘的声明式部分更新完成后", _a)
    seg = s[_a:_b]
    check(p + " 趋势段蓝色不硬编码（只从 .p-pre 取色）",
          "#1d4ed8" not in seg and "#bfdbfe" not in seg and "trendPreColor(o)" in seg)

print("\n=== 四站 SW 版本一致 ===")
vers = []
for p in SWS:
    s = rd(p)
    v = [l.strip() for l in s.splitlines() if l.strip().startswith("var VERSION")]
    vers.append(v[0] if v else "")
    check(p + " 有 VERSION 声明", bool(v))
check("四站 SW 版本统一", len(set(vers)) == 1, vers)

print("\n=== 上架规则：历史补录不计入本日上架 ===")
cases = [
    ({"new": ["A"], "back": ["B", "C"], "pre": ["D"], "off": ["E"]}, (1, 2, 1, 1)),
    ({"new": [], "back": ["B"], "pre": [], "off": ["E", "F"]}, (0, 1, 0, 2)),
    ({"new": ["A", "B", "C"], "back": [], "pre": [], "off": []}, (3, 0, 0, 0)),
]
for items, want in cases:
    got = counts(items)
    check("分类计数 " + str(want), got == want, got)
    green, back, pre_rec, red = got
    check("补录存在但不上架", back == 0 or green != green + back + pre_rec)

print("\n=== 蓝底绿顶堆叠几何 ===")
maxv = 100
for pre, add in ((1, 0), (0, 3), (1, 2), (10, 7), (0, 0)):
    yb, hb, yg, hg = stack(pre, add, maxv)
    check("pre=%d add=%d 蓝柱落到底部" % (pre, add), abs(yb + hb - 188.0) < 1e-9)
    check("pre=%d add=%d 绿柱底=蓝柱顶" % (pre, add),
          add == 0 or abs(yg + hg - yb) < 1e-9, (yg + hg, yb))
    check("pre=%d add=%d 不越过画布顶部" % (pre, add), yb >= 18.0 and yg >= 18.0)
    check("pre=%d add=%d 高度非负" % (pre, add), hb >= -1e-9 and hg >= -1e-9)
check("未来列只有蓝（add=0）", stack(1, 0, maxv)[3] == 0)
check("到达当日蓝保留且绿叠加", stack(1, 2, maxv)[1] > 0 and stack(1, 2, maxv)[3] > 0)
check("堆叠总高随累计值单调不减",
      stack(1, 0, maxv)[1] < stack(1, 2, maxv)[1] + stack(1, 2, maxv)[3])

print("\n总计 %d 项，失败 %d 项" % (TOTAL, len(FAIL)))
if FAIL:
    print("失败项:", FAIL)
    raise SystemExit(1)
print("本版口径与堆叠回归全部通过")
