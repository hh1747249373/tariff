#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成「四运营商 × 每省一个」独立定时抓取工作流。

沿用现有抓取管线，只把整站 32 板块的大任务拆成 129 个单板块定时任务：
  - 中国移动 / 中国联通 / 中国电信 / 中国广电 × (全网 + 31 省) = 128
  - 中国广电额外「深圳」板块 = 1
每个任务有独立 cron（0~32 分钟错峰，UTC 每 2 小时一轮 = 北京 0/2/.../22
十二回节拍），单板块抓取约 1~5 分钟，互不等待。

架构（两次真实压测后定稿）：
  fetch job  —— 完全并行：抓单板块 → 构建产物 → 上传 artifact
  commit job —— job 级 concurrency 全局串行：下载 artifact →
                scripts/merge_prov_commit.py 增量合并提交
  129 路乐观 git push 在高并发下曾连续 16 次重试仍耗尽而失败，
  故提交必须排队；抓取仍保持分散并行，不损失速度。

用法:
  python3 scripts/gen_prov_workflows.py            # 生成到 .github/workflows/
  python3 scripts/gen_prov_workflows.py --check    # 只校验，不写文件
"""
import argparse
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WF_DIR = os.path.join(ROOT, ".github", "workflows")

# 与 pipelines/mobile/province_table.py 一致
PROVINCES = [
    ("beijing", "北京"), ("tianjin", "天津"), ("hebei", "河北"),
    ("shanxi", "山西"), ("neimenggu", "内蒙古"), ("liaoning", "辽宁"),
    ("jilin", "吉林"), ("heilongjiang", "黑龙江"), ("shanghai", "上海"),
    ("jiangsu", "江苏"), ("zhejiang", "浙江"), ("anhui", "安徽"),
    ("fujian", "福建"), ("jiangxi", "江西"), ("shandong", "山东"),
    ("henan", "河南"), ("hubei", "湖北"), ("hunan", "湖南"),
    ("guangdong", "广东"), ("guangxi", "广西"), ("hainan", "海南"),
    ("chongqing", "重庆"), ("sichuan", "四川"), ("guizhou", "贵州"),
    ("yunnan", "云南"), ("xizang", "西藏"), ("shaanxi", "陕西"),
    ("gansu", "甘肃"), ("qinghai", "青海"), ("ningxia", "宁夏"),
    ("xinjiang", "新疆"),
]
COMMON_SCOPES = [("quanguo", "全网")] + PROVINCES

SITES = [
    # (key, 中文运营商, 数据目录)
    ("mobile", "移动", "data"),
    ("unicom", "联通", "lt/data"),
    ("telecom", "电信", "dx/data"),
    ("gb", "广电", "gd/data"),
]
EXTRA = {"gb": [("shenzhen", "深圳")]}


def scope_list(site):
    return COMMON_SCOPES + EXTRA.get(site, [])


def wf_name(site, scope):
    return "prov-%s-%s.yml" % (site, scope)


HEAD = '''name: 分省抓取 · {op} {cname}（{scope}）
# 分散抓取：本板块一个独立定时任务，沿用现有 {op} 抓取管线，只抓 {scope}。
# 十二回节拍：UTC 每 2 小时第 {minute} 分钟 = 北京 0/2/.../22 整点后 {minute} 分钟，
# 落在 90 分钟节拍窗口内；129 个任务错峰启动，单板块抓取互不等待。
on:
  schedule:
    - cron: "{minute} */2 * * *"
  workflow_dispatch:
    inputs:
      force:
        description: "忽略十二回节拍窗口，强制立即抓取本板块"
        type: boolean
        default: false

permissions:
  contents: write

jobs:
  # ── 抓取：完全并行，各任务互不等待 ──
  fetch:
    runs-on: ubuntu-latest
    timeout-minutes: 35
    outputs:
      ready: ${{{{ steps.start.outputs.ready }}}}
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: '3.11'

      - name: 十二回节拍闸门
        id: gate
        run: |
          SINCE=$(( $(date -u +%s) % 7200 ))
          if [ "${{{{ github.event.inputs.force }}}}" = "true" ]; then
            echo "force=true：忽略节拍窗口，强制执行本板块抓取"
            exit 0
          fi
          if [ "$SINCE" -gt 5400 ]; then
            echo "skip=1" >> "$GITHUB_OUTPUT"
            echo "非十二回节拍窗口（距整点 $((SINCE/60)) 分钟），本轮跳过"
          else
            echo "节拍校验通过：距最近北京 0/2/4/6/8/10/12/14/16/18/20/22 整点 $((SINCE/60)) 分钟"
          fi

      - name: 记录抓取开始时间
        id: start
        if: steps.gate.outputs.skip != '1'
        run: |
          date -u +%s > /tmp/prov_start
          echo "ready=1" >> "$GITHUB_OUTPUT"
'''

SCRAPE = {
    "mobile": '''      - run: pip install pycryptodome
        if: steps.gate.outputs.skip != '1'

      - name: 抓取移动 {cname} 单板块快照
        if: steps.gate.outputs.skip != '1'
        env:
          SCRAPE_SECTIONS: "{scope}"
          FETCH_WORKERS: "5"
          PROVINCE_WORKERS: "1"
          FETCH_DEADLINE_SECONDS: "1200"
          FETCH_HTTP_TIMEOUT: "30"
          SECTION_INTERVAL: "1.0"
          SELF_NOTIFY: "0"
        run: |
          set -eo pipefail
          cd pipelines/mobile
          python3 -u main.py --once 2>&1 | tail -200

      - name: 本板块快照新鲜度门禁
        if: steps.gate.outputs.skip != '1'
        run: |
          set -e
          # 抓取脚本异常（缺依赖 / 源站抽风）不得被管道吞掉后拿旧快照静默提交
          ST=$(stat -c %Y pipelines/mobile/snapshots/{scope}.json)
          START=$(cat /tmp/prov_start)
          if [ "$ST" -lt "$START" ]; then
            echo "::error::本板块快照本轮未更新（$ST < $START），拒绝用旧快照构建提交"
            exit 1
          fi
          echo "本板块快照已更新（$(date -u -d @$ST +%FT%TZ)）"

      - name: 构建本板块产物（沿用 build_site.py）
        if: steps.gate.outputs.skip != '1'
        run: |
          set -e
          cd "$GITHUB_WORKSPACE"
          rm -rf snapshots _prev _site
          mkdir -p snapshots _prev
          cp -f data/*.json _prev/ 2>/dev/null || true
          cp -f pipelines/mobile/snapshots/{scope}.json snapshots/{scope}.json
          # 全网快照作为 QW 并入基线（北京视图 = 全网适用北京 + 北京专属），
          # 时间倒退保护会保留线上全网数据，不产生全网板块的伪变化。
          if [ -f pipelines/mobile/snapshots/quanguo.json ]; then
            cp -f pipelines/mobile/snapshots/quanguo.json snapshots/quanguo.json
          fi
          python3 scripts/build_site.py 2>&1 | tail -40
          # 本轮新快照随产物上传，供 commit job 写回仓库（否则下一轮
          # 时间倒退保护会一直保留旧数据）。
          cp -f pipelines/mobile/snapshots/{scope}.json _site/data/_snapshot.json
''',
    "unicom": '''      - name: 还原联通累积池
        if: steps.gate.outputs.skip != '1'
        continue-on-error: true
        uses: actions/cache/restore@v4
        with:
          path: lt/_pool.json.gz
          key: unicom-poolgz-${{{{ github.run_id }}}}
          restore-keys: |
            unicom-poolgz-

      - name: 解压累积池
        if: steps.gate.outputs.skip != '1'
        continue-on-error: true
        run: |
          if [ -f lt/_pool.json.gz ]; then
            mkdir -p lt/data
            gunzip -cf lt/_pool.json.gz > lt/data/_pool.json
            echo "已还原累积池 $(du -h lt/data/_pool.json | cut -f1)"
          fi

      - name: 抓取联通 {cname} 单板块
        if: steps.gate.outputs.skip != '1'
        env:
          UNICOM_SCOPE_WORKERS: "1"
          UNICOM_TOTAL_BUDGET: "1200"
        run: |
          set -eo pipefail
          cd "$GITHUB_WORKSPACE/pipelines"
          python3 -u unicom_pipeline.py --prev-dir ../lt/data --out-dir ../lt/data --scopes {scope} 2>&1

      - name: 保存联通累积池
        if: success() && steps.gate.outputs.skip != '1'
        continue-on-error: true
        run: |
          if [ -f lt/data/_pool.json ]; then
            gzip -9cf lt/data/_pool.json > lt/_pool.json.gz
          fi
      - name: 写入缓存
        if: success() && steps.gate.outputs.skip != '1'
        continue-on-error: true
        uses: actions/cache/save@v4
        with:
          path: lt/_pool.json.gz
          key: unicom-poolgz-${{{{ github.run_id }}}}
''',
    "telecom": '''      - run: pip install pycryptodome
        if: steps.gate.outputs.skip != '1'

      - name: 抓取电信 {cname} 单板块
        if: steps.gate.outputs.skip != '1'
        env:
          TELECOM_SCOPE_WORKERS: "1"
          TELECOM_TOTAL_BUDGET: "1200"
        run: |
          set -eo pipefail
          cd "$GITHUB_WORKSPACE/pipelines"
          python3 -u telecom_pipeline.py --prev-dir ../dx/data --out-dir ../dx/data --scopes {scope} 2>&1
''',
    "gb": '''      - name: 抓取广电 {cname} 单板块
        if: steps.gate.outputs.skip != '1'
        env:
          GB_SCOPE_WORKERS: "1"
          GB_TOTAL_BUDGET: "1200"
        run: |
          set -eo pipefail
          cd "$GITHUB_WORKSPACE/pipelines"
          python3 -u gb_pipeline.py --prev-dir ../gd/data --out-dir ../gd/data --scopes {scope} 2>&1
''',
}

TAIL = '''      - name: 上传本轮产物
        if: success() && steps.gate.outputs.skip != '1'
        uses: actions/upload-artifact@v4
        with:
          name: prov-{site}-{scope}
          path: {built}
          retention-days: 1
          if-no-files-found: error

  # ── 提交：job 级并发组全局串行，129 路 push 不再互相撞车 ──
  commit:
    needs: fetch
    if: needs.fetch.outputs.ready == '1'
    runs-on: ubuntu-latest
    timeout-minutes: 20
    concurrency:
      group: tariff-prov-commit
      cancel-in-progress: false
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: '3.11'
      - uses: actions/download-artifact@v4
        with:
          name: prov-{site}-{scope}
          path: /tmp/prov_built
      - name: 增量合并提交本板块
        run: |
          set -e
          cd "$GITHUB_WORKSPACE"
          python3 scripts/merge_prov_commit.py --site {site} --scope {scope} \\
            --built /tmp/prov_built

      - name: 派生省份包同步（有变更才派发）
        if: success()
        continue-on-error: true
        env:
          GH_TOKEN: ${{{{ secrets.GITHUB_TOKEN }}}}
        run: |
          # 129 个任务不能各派一次：已有运行/排队时直接跳过，由定时兜底覆盖。
          PENDING=$(curl -fsSL --max-time 20 \\
            -H "Authorization: Bearer $GH_TOKEN" \\
            -H "Accept: application/vnd.github+json" \\
            "https://api.github.com/repos/$GITHUB_REPOSITORY/actions/workflows/prov-pack-sync.yml/runs?per_page=5" \\
            | jq '[.workflow_runs[] | select(.status == "in_progress" or .status == "queued" or .status == "waiting")] | length' 2>/dev/null || echo 1)
          if [ "${{PENDING:-1}}" = "0" ]; then
            curl -fsS --max-time 20 -X POST \\
              -H "Authorization: Bearer $GH_TOKEN" \\
              -H "Accept: application/vnd.github+json" \\
              -H "Content-Type: application/json" \\
              -d '{{"ref":"main"}}' \\
              "https://api.github.com/repos/$GITHUB_REPOSITORY/actions/workflows/prov-pack-sync.yml/dispatches" >/dev/null \\
              && echo "已触发 Province Pack Sync" || echo "派生同步派发失败，由定时兜底"
          else
            echo "省份包同步已有 ${{PENDING}} 个运行，跳过本次派发"
          fi
'''


def render(site, op, data_dir, scope, cname, minute):
    built = "_site/data" if site == "mobile" else data_dir
    s = HEAD.format(op=op, cname=cname, scope=scope, minute=minute, site=site)
    s += SCRAPE[site].format(cname=cname, scope=scope)
    s += TAIL.format(site=site, scope=scope, built=built)
    return s


def expected():
    out = {}
    for site, op, data_dir in SITES:
        for minute, (scope, cname) in enumerate(scope_list(site)):
            out[wf_name(site, scope)] = render(site, op, data_dir, scope, cname, minute)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args()
    exp = expected()
    errors = []
    for fn, text in exp.items():
        p = os.path.join(WF_DIR, fn)
        cur = open(p, encoding="utf-8").read() if os.path.isfile(p) else None
        if cur == text:
            continue
        if args.check:
            errors.append(fn)
        else:
            with open(p, "w", encoding="utf-8") as f:
                f.write(text)
            print("生成", fn)
    if args.check:
        if errors:
            print("不一致 %d 个：%s" % (len(errors), ", ".join(errors[:8])))
            return 1
        print("分省工作流全部一致：%d 个" % len(exp))
        return 0
    print("共生成/更新 %d 个分省定时任务" % len(exp))
    return 0


if __name__ == "__main__":
    sys.exit(main())
