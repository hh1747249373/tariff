#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""分省分散抓取链路回归：工作流完整性 + 增量合并提交并行安全。"""
import glob
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import gen_prov_workflows as gen  # noqa: E402
import yaml  # noqa: E402

WF = os.path.join(ROOT, ".github", "workflows")
EXPECTED = gen.expected()


def sh(args, cwd=None):
    r = subprocess.run(args, cwd=cwd, text=True, capture_output=True)
    if r.returncode:
        raise AssertionError("命令失败 %s: %s" % (" ".join(args), (r.stderr or r.stdout)[-500:]))
    return r.stdout


class TestProvWorkflows(unittest.TestCase):
    def test_01_count(self):
        self.assertEqual(len(EXPECTED), 129)
        fs = {os.path.basename(p) for p in glob.glob(os.path.join(WF, "prov-*.yml"))}
        self.assertEqual(fs - {"prov-pack-sync.yml"}, set(EXPECTED))

    def test_02_generated_identical(self):
        for fn, text in EXPECTED.items():
            self.assertEqual(open(os.path.join(WF, fn), encoding="utf-8").read(),
                             text, fn)

    def test_03_scope_coverage(self):
        for site, _op, _d in gen.SITES:
            scopes = {s for s, _c in gen.scope_list(site)}
            got = {fn[len("prov-%s-" % site):-4] for fn in EXPECTED
                   if fn.startswith("prov-%s-" % site)}
            self.assertEqual(got, scopes, site)
            self.assertEqual(len(got), 33 if site == "gb" else 32)

    def test_04_cron_stagger(self):
        minutes = {}
        for fn, text in EXPECTED.items():
            d = yaml.safe_load(text)
            on = d.get("on", d.get(True))
            c = on["schedule"][0]["cron"]
            self.assertEqual(c.split()[1:], ["*/2", "*", "*", "*"], fn)
            minutes[fn] = int(c.split()[0])
            self.assertLessEqual(minutes[fn], 32)
            self.assertEqual(d["jobs"]["commit"]["concurrency"]["group"], "tariff-prov-commit")
            self.assertFalse(d["jobs"]["commit"]["concurrency"]["cancel-in-progress"])
            self.assertEqual(d["jobs"]["fetch"]["timeout-minutes"], 35)
            self.assertEqual(d["jobs"]["fetch"]["outputs"]["ready"],
                             "${{ steps.start.outputs.ready }}")
        self.assertEqual(set(minutes.values()), set(range(0, 33)))
        # 同一运营商内部分钟不重复（错峰）
        for site, _op, _d in gen.SITES:
            ms = [m for fn, m in minutes.items() if fn.startswith("prov-%s-" % site)]
            self.assertEqual(len(ms), len(set(ms)), site)
        # 十二回节拍窗口 token
        for fn, text in EXPECTED.items():
            for t in ("7200", "5400", "merge_prov_commit.py"):
                self.assertIn(t, text, (fn, t))

    def test_05_site_specific_scrape(self):
        self.assertIn("SCRAPE_SECTIONS: \"beijing\"", EXPECTED["prov-mobile-beijing.yml"])
        self.assertIn("--scopes beijing", EXPECTED["prov-unicom-beijing.yml"])
        self.assertIn("--scopes beijing", EXPECTED["prov-telecom-beijing.yml"])
        self.assertIn("--scopes beijing", EXPECTED["prov-gb-beijing.yml"])
        self.assertIn("--built /tmp/prov_built", EXPECTED["prov-mobile-beijing.yml"])
        self.assertIn("--built /tmp/prov_built", EXPECTED["prov-unicom-beijing.yml"])
        for fn in ("prov-mobile-beijing.yml", "prov-unicom-beijing.yml"):
            t = EXPECTED[fn]
            self.assertIn("actions/upload-artifact@v4", t)
            self.assertIn("actions/download-artifact@v4", t)
            self.assertIn("if: needs.fetch.outputs.ready == '1'", t)
        self.assertIn("unicom-poolgz-", EXPECTED["prov-unicom-beijing.yml"])
        self.assertIn("pip install pycryptodome", EXPECTED["prov-telecom-beijing.yml"])
        self.assertIn("pip install pycryptodome", EXPECTED["prov-mobile-beijing.yml"])
        self.assertIn("_site/data/_snapshot.json", EXPECTED["prov-mobile-beijing.yml"])
        self.assertIn("本板块快照新鲜度门禁", EXPECTED["prov-mobile-beijing.yml"])
        self.assertIn("set -eo pipefail", EXPECTED["prov-mobile-beijing.yml"])
        self.assertIn("set -eo pipefail", EXPECTED["prov-telecom-beijing.yml"])

    def test_07_legacy_full_build_stands_down(self):
        """四家整站工作流在分散链路正常时必须让位，避免整目录覆盖。"""
        for f, op in (("mobile-build.yml", "移动"), ("unicom-build.yml", "联通"),
                      ("telecom-build.yml", "电信"), ("gb-build.yml", "广电")):
            s = open(os.path.join(WF, f), encoding="utf-8").read()
            self.assertIn("分省分散抓取接管检测", s, f)
            self.assertIn('startswith("分省抓取 · %s")' % op, s, f)
        wd = open(os.path.join(WF, "build-watchdog.yml"), encoding="utf-8").read()
        self.assertIn('startswith("分省抓取")', wd)
        self.assertIn("45 minutes ago", wd)

    def test_08_merge_retry_budget(self):
        s = open(os.path.join(ROOT, "scripts", "merge_prov_commit.py"), encoding="utf-8").read()
        self.assertIn('"--retries", type=int, default=16', s)
        self.assertIn("random.uniform", s)

    def test_06_check_schedule(self):
        out = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "check_schedule.py"),
                              "--strict"], text=True, capture_output=True)
        self.assertEqual(out.returncode, 0, out.stdout[-800:])


class TestMergeCommit(unittest.TestCase):
    """在临时 git 仓库里模拟两个省份任务交错合并，验证互不覆盖。"""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="provsplit_")
        cls.remote = os.path.join(cls.tmp, "remote.git")
        cls.work = os.path.join(cls.tmp, "work")
        sh(["git", "init", "--bare", "-q", cls.remote])
        sh(["git", "init", "-q", cls.work])
        os.makedirs(os.path.join(cls.work, "scripts"), exist_ok=True)
        os.makedirs(os.path.join(cls.work, "lt", "data"), exist_ok=True)
        shutil.copy(os.path.join(ROOT, "scripts", "merge_prov_commit.py"),
                    os.path.join(cls.work, "scripts"))
        shutil.copy(os.path.join(ROOT, "scripts", "build_update_pack.py"),
                    os.path.join(cls.work, "scripts"))
        os.makedirs(os.path.join(cls.work, "pipelines"), exist_ok=True)
        shutil.copy(os.path.join(ROOT, "pipelines", "site_compact.py"),
                    os.path.join(cls.work, "pipelines"))
        d = os.path.join(cls.work, "lt", "data")
        sect = [{"section": s, "name": s, "total": 10, "onsale": 10, "updated": "2026-01-01 00:00:00"}
                for s in ("quanguo", "beijing", "shanghai")]
        json.dump({"sections": sect, "default": "beijing", "quanguo_total": 10,
                   "prov_total": 20, "prov_stats": {}, "updated": "2026-01-01 00:00:00",
                   "timestamp": "2026-01-01 00:00:00"},
                  open(os.path.join(d, "latest.json"), "w"))
        json.dump([{"ts": "2026-01-01 00:00:00", "beijing": {"added": 1, "removed": 0, "modified": 0}}],
                  open(os.path.join(d, "history.json"), "w"))
        for s in ("quanguo", "beijing", "shanghai"):
            json.dump({"timestamp": "2026-01-01 00:00:00",
                       "items": [{"title": s + str(i), "id": i} for i in range(10)]},
                      open(os.path.join(d, s + ".json"), "w"))
        json.dump({"beijing": {}, "shanghai": {}}, open(os.path.join(d, "_miss.json"), "w"))
        sh(["git", "config", "user.name", "t"], cwd=cls.work)
        sh(["git", "config", "user.email", "t@t"], cwd=cls.work)
        sh(["git", "add", "-A"], cwd=cls.work)
        sh(["git", "commit", "-qm", "base"], cwd=cls.work)
        sh(["git", "branch", "-M", "main"], cwd=cls.work)
        sh(["git", "remote", "add", "origin", cls.remote], cwd=cls.work)
        sh(["git", "push", "-q", "-u", "origin", "main"], cwd=cls.work)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def built(self, scope, n, extra_hist=True):
        """构造「本轮抓取产物」目录：模拟管线就地更新 lt/data 后拷出的副本。"""
        p = os.path.join(self.tmp, "built_" + scope)
        shutil.rmtree(p, ignore_errors=True)
        os.makedirs(os.path.join(p, "hist"), exist_ok=True)
        d = os.path.join(self.work, "lt", "data")
        shutil.copy(os.path.join(d, "latest.json"), p)
        shutil.copy(os.path.join(d, "history.json"), p)
        shutil.copy(os.path.join(d, "_miss.json"), p)
        json.dump({"timestamp": "2026-12-22 00:00:00",
                   "items": [{"title": scope + str(i), "id": i} for i in range(n)]},
                  open(os.path.join(p, scope + ".json"), "w"))
        latest = json.load(open(os.path.join(p, "latest.json")))
        for s in latest["sections"]:
            if s["section"] == scope:
                s["total"] = n
                s["onsale"] = n
                s["updated"] = "2026-12-22 00:00:00"
        latest.setdefault("prov_stats", {})[scope] = {"total": n, "onsale": n, "dist": {}}
        json.dump(latest, open(os.path.join(p, "latest.json"), "w"))
        hist = json.load(open(os.path.join(p, "history.json")))
        if extra_hist:
            hist.append({"ts": "2026-12-22 00:00:%02d" % n,
                         scope: {"added": n, "removed": 0, "modified": 0}})
            json.dump(hist, open(os.path.join(p, "history.json"), "w"))
            json.dump({"detail": 1}, open(os.path.join(p, "hist", "2026-12-22-00-00-%02d.json" % n), "w"))
        miss = json.load(open(os.path.join(p, "_miss.json")))
        miss[scope] = {"id:x": 2}
        json.dump(miss, open(os.path.join(p, "_miss.json"), "w"))
        return p

    def merge(self, scope, built):
        out = subprocess.run([sys.executable, "scripts/merge_prov_commit.py",
                              "--site", "unicom", "--scope", scope,
                              "--built", built, "--retries", "3"],
                             cwd=self.work, text=True, capture_output=True)
        return out

    def test_11_first_merge(self):
        b = self.built("beijing", 11)
        r = self.merge("beijing", b)
        self.assertEqual(r.returncode, 0, (r.stdout, r.stderr))
        d = os.path.join(self.work, "lt", "data")
        self.assertEqual(len(json.load(open(os.path.join(d, "beijing.json")))["items"]), 11)
        latest = json.load(open(os.path.join(d, "latest.json")))
        self.assertEqual(len(latest["sections"]), 3)
        self.assertEqual(next(s for s in latest["sections"] if s["section"] == "beijing")["total"], 11)
        self.assertEqual(latest["prov_stats"]["beijing"]["total"], 11)
        hist = json.load(open(os.path.join(d, "history.json")))
        self.assertEqual(len(hist), 2)
        self.assertEqual(json.load(open(os.path.join(d, "_miss.json")))["beijing"], {"id:x": 2})

    def test_12_second_scope_keeps_first(self):
        """另一省任务在旧基线之上合并：不能抹掉第一省的数据与历史。"""
        b = self.built("shanghai", 12)
        r = self.merge("shanghai", b)
        self.assertEqual(r.returncode, 0, (r.stdout, r.stderr))
        d = os.path.join(self.work, "lt", "data")
        self.assertEqual(len(json.load(open(os.path.join(d, "beijing.json")))["items"]), 11)
        self.assertEqual(len(json.load(open(os.path.join(d, "shanghai.json")))["items"]), 12)
        latest = json.load(open(os.path.join(d, "latest.json")))
        self.assertEqual(len(latest["sections"]), 3)
        totals = {s["section"]: s["total"] for s in latest["sections"]}
        self.assertEqual(totals, {"quanguo": 10, "beijing": 11, "shanghai": 12})
        hist = json.load(open(os.path.join(d, "history.json")))
        self.assertEqual(len(hist), 3)
        self.assertEqual(set(os.listdir(os.path.join(d, "hist"))),
                         {"2026-12-22-00-00-11.json", "2026-12-22-00-00-12.json"})
        miss = json.load(open(os.path.join(d, "_miss.json")))
        self.assertEqual(miss["beijing"], {"id:x": 2})
        self.assertEqual(miss["shanghai"], {"id:x": 2})

    def test_13_no_empty_overwrite(self):
        b = self.built("beijing", 0)
        r = self.merge("beijing", b)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("为空或格式异常", r.stdout + r.stderr)

    def test_14_remote_contains_both(self):
        """远端 main 上两省的产物同时存在（提交确实推送成功）。"""
        r = sh(["git", "show", "origin/main:lt/data/latest.json"], cwd=self.work)
        latest = json.loads(r)
        self.assertEqual({s["section"]: s["total"] for s in latest["sections"]},
                         {"quanguo": 10, "beijing": 11, "shanghai": 12})


class TestPipelineParams(unittest.TestCase):
    def test_21_mobile_scrape_sections(self):
        p = os.path.join(ROOT, "pipelines", "mobile")
        out = subprocess.run([sys.executable, "-c", "import config;print(','.join(config.SECTIONS))"],
                             cwd=p, text=True, capture_output=True,
                             env=dict(os.environ, SCRAPE_SECTIONS="hunan"))
        self.assertEqual(out.stdout.strip().splitlines()[-1], "hunan")

    def test_22_telecom_scopes_arg(self):
        out = subprocess.run([sys.executable, "telecom_pipeline.py", "--help"],
                             cwd=os.path.join(ROOT, "pipelines"), text=True, capture_output=True)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("--scopes", out.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
