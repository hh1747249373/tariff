# -*- coding: utf-8 -*-
"""字段修改健康度自检的历史遗留判定回归（离线，读仓库已发布产物）。

2026-12-20 上午过渡期分片只留 modified_details、缺 before/after 与部分板块，
属已发布历史，不能凭空编造；自检应把这类降级为告警，只对最新一轮的
同类缺失判为当前链路异常（strict 失败），避免 CI 持续红灯。
"""
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, "scripts", "check_field_mod_health.py")
FAIL, TOTAL = [], 0


def check(name, cond, extra=""):
    global TOTAL
    TOTAL += 1
    print(("PASS " if cond else "FAIL ") + name + ((" :: " + str(extra)) if not cond else ""))
    if not cond:
        FAIL.append(name)


def run(*args):
    return subprocess.run([sys.executable, SCRIPT] + list(args),
                          capture_output=True, text=True, cwd=ROOT)


r = run("--window", "60", "--strict")
check("默认 strict 通过（最新轮次分片完整）", r.returncode == 0, r.stdout[-600:])
check("默认输出含四站汇总", all(x in r.stdout for x in ("移动站", "联通站", "电信站", "广电站")))
check("过渡期缺失降级为历史遗留告警", "历史遗留告警" in r.stdout and "历史遗留（2026-12-20" in r.stdout)
check("默认不误报当前链路异常", "发现 " not in r.stdout, r.stdout[-600:])

r2 = run("--window", "60", "--strict", "--strict-recent", "60")
check("严格全轮次模式能检出过渡期缺失", r2.returncode == 1 and "分片缺 modified_before" in r2.stdout)
check("严格模式不把过渡期当历史遗留", "历史遗留（2026-12-20 13:25:42）" not in r2.stdout)

src = open(SCRIPT, encoding="utf-8").read()
check("report() 按 strict_ts 分流", "def report(ts, msg):" in src and "strict_ts" in src)
check("缺分片走 report()", 'report(rec["ts"], "%s %s %s: 缺字段修改分片' in src)

print("\n%d 项检查，失败 %d 项" % (TOTAL, len(FAIL)))
if FAIL:
    print("失败项: " + ", ".join(FAIL))
    sys.exit(1)
print("字段修改健康度自检判定回归测试全部通过")
