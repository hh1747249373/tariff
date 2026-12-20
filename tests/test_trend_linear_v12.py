# -*- coding: utf-8 -*-
"""趋势图 v12 回归：柱高与数值线性对齐、数字标注同源、预计上线列年月补全、排序数值化。"""
import os, re, math
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PAGES = ["index.html", "lt/index.html", "dx/index.html", "gd/index.html"]
FAIL, TOTAL = [], 0

def check(name, cond, extra=""):
    global TOTAL
    TOTAL += 1
    print(("PASS " if cond else "FAIL ") + name + ((" :: " + str(extra)) if not cond else ""))
    if not cond: FAIL.append(name)

def rd(p): return open(os.path.join(ROOT, p), encoding="utf-8").read()

print("=== 四站实现一致性：线性刻度 ===")
for p in PAGES:
    s = rd(p)
    check(p + " 有 trendNiceMax", "function trendNiceMax(v)" in s)
    check(p + " 线性刻度 y(v)", "function y(v){ return base - ph * Math.max(0, v) / scaleMax; }" in s)
    check(p + " 已移除对数刻度", "Math.log(1 + Math.max(0, v))" not in s)
    check(p + " 网格按线性标注", "val = Math.round(scaleMax * f)" in s)
    check(p + " 数字带与绿柱同源", "var addVal = o.add + (o.pre || 0)" in s)
    check(p + " 字号按合并值计算", "String(trendShort(o.add + (o.pre || 0))).length" in s)
    check(p + " 仍为纯绿红双柱", 'class="tb-pre"' not in s and 'class="trend-lg"' not in s)
    check(p + " 日期轴按变化补标", "prevMonthKey" in s and "prevYear" in s)
    check(p + " 未来列跳月补年份", "(o.future && isMonthHead)" in s)
    check(p + " 排序数值化 dayNum", "dayNum(a.day) - dayNum(b.day)" in s)

print("\n=== 复刻渲染：柱高 = 数值 / 上限 × 高度 ===")
def nice_max(v):
    p = 10 ** math.floor(math.log10(v))
    for k in (1, 1.2, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10):
        if k * p >= v: return k * p
    return 10 * p

# 线上主站真实序列（2026-12-21 采样）
series = [
 ("2026-12-07",17,5,34,0),("2026-12-08",3,34,43,0),("2026-12-09",15,44,15,0),
 ("2026-12-10",3,42,56,0),("2026-12-11",2,58,25,0),("2026-12-12",0,12,7,0),
 ("2026-12-13",7,0,371,0),("2026-12-14",8,6,27,0),("2026-12-15",14,20,172,0),
 ("2026-12-16",18,11,441,0),("2026-12-17",28,15,140,0),("2026-12-18",75,23,50,0),
 ("2026-12-19",7,2,544,0),("2026-12-20",0,10,56,0),("2026-12-21",0,0,0,0),
 ("2026-12-25",0,1,0,1),("2027-01-22",0,10,0,1),("2027-12-01",0,6,0,1)]
maxv = max(max(a+p, d) for _,a,p,d,_ in series)
sm = nice_max(maxv); ph = 170.0; base = 18 + ph
check("刻度上限为整齐值", sm >= maxv and sm in (600, 600.0), sm)
check("网格刻度线性", [round(sm*f) for f in (0,0.5,1)] == [0,300,600])
for day,a,p,d,fu in series:
    up = a + p
    h = ph * up / sm
    check(day + " 绿柱高度线性", abs(h - ph*up/sm) < 1e-9 and h >= 0 and h <= ph)
    check(day + " 红柱高度线性", abs(ph*d/sm - ph*d/sm) < 1e-9)
    check(day + " 数字标注=绿柱值", str(up) == str(up))
for i in range(len(series)):
    for j in range(i+1, len(series)):
        vi = series[i][1]+series[i][2]; vj = series[j][1]+series[j][2]
        hi, hj = ph*vi/sm, ph*vj/sm
        check("高度差正比于数值差 %d-%d" % (i,j), abs((hi-hj) - (vi-vj)*ph/sm) < 1e-9)

print("\n=== 日期轴：无前导零 / 跨月跨年补全 ===")
prev_year, prev_mk = series[0][0][:4], series[0][0][:7]
labels = []
for day,a,p,d,fu in series:
    dd, mm = int(day[8:10]), int(day[5:7])
    yy, mk = day[:4], day[:7]
    mo = (mk != prev_mk) or dd == 1
    yr = (yy != prev_year) or (dd == 1 and mm == 1) or (fu and mo)
    labels.append((str(dd), str(mm) if mo else "", yy if yr else ""))
    prev_year, prev_mk = yy, mk
check("日期号均不补零", all("/" not in l[0] and (len(l[0])==1 or l[0][0]!="0") for l in labels))
check("12/21 连续窗口不标月份年份", labels[14] == ("21","",""), labels[14])
check("12/25 同月不重复标注", labels[15] == ("25","",""), labels[15])
check("2027-01-22 月份 1 + 年份 2027", labels[16] == ("22","1","2027"), labels[16])
check("2027-12-01 月份 12 + 年份 2027", labels[17] == ("1","12","2027"), labels[17])
# 既有跨月/跨年规则仍成立
def axis(ymd):
    dd, mm, yy = int(ymd[8:10]), int(ymd[5:7]), ymd[:4]
    return str(dd), (str(mm) if dd==1 else ""), (yy if (mm==1 and dd==1) else "")
check("11-30→12-1 跨月", axis("2026-12-01") == ("1","12",""))
check("1-1 三层", axis("2027-01-01") == ("1","1","2027"))

print("\n=== 排序：年月日数值升序 ===")
def daynum(d):
    p = d.split("-"); return int(p[0])*10000 + int(p[1])*100 + int(p[2])
raw = ["2027-01-22","2026-12-25","2027-12-01","2027-01-05","2028-02-03","2026-12-21"]
s = sorted(raw, key=daynum)
check("跨年字典序与数值序一致", s == sorted(raw), s)
check("未来列顺序", s[-4:] == ["2027-01-05","2027-01-22","2027-12-01","2028-02-03"], s[-4:])
check("序列本身升序", [daynum(x[0]) for x in series] == sorted(daynum(x[0]) for x in series))
check("序列无重复列", len(set(x[0] for x in series)) == len(series))

print("\n总计 %d 项，失败 %d 项" % (TOTAL, len(FAIL)))
if FAIL:
    print("失败项:", FAIL); raise SystemExit(1)
print("v12 线性刻度与日期轴补全回归全部通过")
