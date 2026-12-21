#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""分省产物汇聚提交器：串行消费所有 prov-* artifact 并增量合并入库。

为什么需要它：
  129 个分省定时任务各自并行 git push 时，并发写冲突会让乐观重试耗尽
  （实测 16 次全失败）；改用 job 级 concurrency 串行提交又受 GitHub
  「同一并发组最多 1 个 pending」限制，后到的任务会把先到的 pending
  提交 job 取消。故改为：抓取任务只上传产物 artifact（完全并行、零写冲突），
  由本脚本在单一运行里逐个下载、调用 scripts/merge_prov_commit.py 提交，
  成功后删除 artifact。整条链路写入仓库的只有这一个串行消费者。

用法（GitHub Actions）:
  python3 scripts/prov_commit_worker.py --budget 1500
"""
import argparse
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import time
import urllib.request
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
API = "https://api.github.com"
NAME_RE = re.compile(r"^prov-(mobile|unicom|telecom|gb)-([a-z]+)$")


class StripAuthOnRedirect(urllib.request.HTTPRedirectHandler):
    """/actions/artifacts/<id>/zip 会 302 到 Azure Blob 的 SAS 签名 URL。

    urllib 默认把 Authorization 头也带到新 host，Azure Blob 会报
    「401 Server failed to authenticate the request」，产物永远下不下来。
    重定向到其它 host 时必须剥离 Authorization，只靠 URL 里的签名鉴权。
    """

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new is not None:
            new.headers.pop("Authorization", None)
            new.unredirected_hdrs.pop("Authorization", None)
        return new


OPENER = urllib.request.build_opener(StripAuthOnRedirect())


def api(method, path, binary=False):
    repo = os.environ.get("GITHUB_REPOSITORY", "rdtscx/tariff")
    q = urllib.request.Request(API + "/repos/" + repo + path, method=method)
    q.add_header("Authorization", "Bearer " + os.environ.get("GH_TOKEN", os.environ.get("GITHUB_TOKEN", "")))
    q.add_header("Accept", "application/vnd.github+json")
    q.add_header("User-Agent", "tariff-prov-commit-worker")
    for i in range(4):
        try:
            with OPENER.open(q, timeout=120) as r:
                data = r.read()
                return data if binary else (json.loads(data.decode()) if data else {})
        except Exception as e:
            if i == 3:
                raise
            print("[warn] API %s %s 重试 %d: %s" % (method, path, i + 1, str(e)[:120]))
            time.sleep(3 + i * 2)


def pending():
    arts = api("GET", "/actions/artifacts?per_page=100").get("artifacts") or []
    out = []
    for a in arts:
        if a.get("expired"):
            continue
        if not NAME_RE.match(a.get("name") or ""):
            continue
        out.append({"id": a["id"], "name": a["name"]})
    # 老 → 新：同一板块可能残留上一节拍未消费的同名产物，
    # 必须让旧数据先入库，否则旧产物会后写入库把新数据覆盖回去。
    out.sort(key=lambda x: x["id"])
    return out


def extract(aid, dest):
    blob = api("GET", "/actions/artifacts/%d/zip" % aid, binary=True)
    shutil.rmtree(dest, ignore_errors=True)
    os.makedirs(dest, exist_ok=True)
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        cands = [n for n in z.namelist() if n.endswith("prov_art.tar.gz")]
        if not cands:
            raise RuntimeError("artifact 内缺 prov_art.tar.gz")
        with tarfile.open(fileobj=io.BytesIO(z.read(cands[0])), mode="r:gz") as t:
            t.extractall(dest)


def process(item):
    m = NAME_RE.match(item["name"])
    if not m:
        return False
    site, scope = m.group(1), m.group(2)
    dest = "/tmp/prov_built_%d" % item["id"]
    try:
        extract(item["id"], dest)
        cmd = [sys.executable, "scripts/merge_prov_commit.py",
               "--site", site, "--scope", scope, "--built", dest]
        # 抓取任务把本轮开始 epoch 随产物打包，供合并脚本精确挑选新增历史分片
        sf = os.path.join(dest, "_prov_start")
        if os.path.isfile(sf):
            cmd += ["--start-file", sf]
        r = subprocess.run(cmd, cwd=ROOT, text=True, capture_output=True)
        out = (r.stdout or "") + (r.stderr or "")
        print(out[-1500:])
        if r.returncode:
            print("[warn] %s 合并提交失败，artifact 保留供下轮重试" % item["name"])
            return False
        api("DELETE", "/actions/artifacts/%d" % item["id"])
        print("[汇聚完成] %s 已入库并清理 artifact" % item["name"])
        return True
    except Exception as e:
        print("[warn] %s 处理异常：%s" % (item["name"], str(e)[:300]))
        return False
    finally:
        shutil.rmtree(dest, ignore_errors=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--budget", type=int, default=1500, help="单次运行时间预算（秒）")
    ap.add_argument("--batch", type=int, default=60, help="单轮最多处理个数")
    args = ap.parse_args()
    deadline = time.time() + args.budget
    total, failed, rounds = 0, 0, 0
    fail_count = {}
    while time.time() < deadline:
        rounds += 1
        # 单个坏产物最多试 3 次，之后本轮跳过，绝不阻塞其余 128 个板块入库
        todo = [i for i in pending() if fail_count.get(i["id"], 0) < 3]
        if not todo:
            if rounds == 1:
                print("当前无待汇聚的分省产物")
            else:
                print("队列已清空")
            break
        print("=== 第 %d 轮：待汇聚 %d 个 ===" % (rounds, len(todo)))
        progress = False
        for item in todo[:args.batch]:
            if time.time() >= deadline:
                print("时间预算到点，剩余产物由下次运行继续")
                break
            if process(item):
                total += 1
                progress = True
            else:
                failed += 1
                fail_count[item["id"]] = fail_count.get(item["id"], 0) + 1
        if time.time() >= deadline:
            break
        if not progress:
            print("本轮无成功项，停止避免无效重试（产物保留供下次运行）")
            break
        # 抓取任务可能在处理期间继续上传，再扫一轮
        time.sleep(2)
    print("汇聚结束：成功 %d，失败 %d，剩余 %d" % (total, failed, len(pending())))
    # 只有本轮确有产物入库时才需要触发派生的省份包重新压缩
    go = os.environ.get("GITHUB_OUTPUT")
    if go:
        with open(go, "a", encoding="utf-8") as f:
            f.write("merged=%d\n" % total)
    # 一个都没入库却有失败项：必须让运行失败可见，不许用 success 掩盖缺陷
    if failed and not total:
        print("::error::本轮 %d 个产物全部处理失败，artifact 保留供下轮重试" % failed)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
