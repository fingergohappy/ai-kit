#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""sdd.py 的测试 (只依赖标准库): python3 -m unittest test_sdd.py

团队模式的部分用临时目录里的 git 仓库 (一个 bare 远端 + 两份克隆) 跑真实子命令.
"""
import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
SDD = os.path.join(HERE, "sdd.py")
spec = importlib.util.spec_from_file_location("sdd", SDD)
sdd = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sdd)

ENV = dict(os.environ, GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_NOSYSTEM="1", SDD_NO_FETCH="0",
           GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid",
           GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.invalid")

REQ = """---
id: REQ-001
status: implemented
created: 2026-10-01
summary: >-
  出金
---

# REQ-001: 出金

- **FR-1**: 客户可以发起出金.
  续行也算这一条.
- **FR-2**: 出金前校验余额.

| 编号 | 条件 | 结果 |
|---|---|---|
| BR-1 | 余额不足 | 拒绝 |
| BR-1 | 其余 | 放行 |

- **AC-1** (FR-1): 发起后状态为处理中.
- **AC-2** (FR-2, BR-1): 余额不足时提示.

## 变更记录

| 日期 | CR | 摘要 |
|---|---|---|
| 2026-10-01 | - | 初稿 |
"""


def run(cwd, *args, check=False):
    r = subprocess.run([sys.executable, SDD, "--root", "."] + list(args), cwd=cwd, env=ENV,
                       capture_output=True, text=True)
    if check and r.returncode != 0:
        raise AssertionError("sdd.py %s 失败 (%d):\n%s%s" % (" ".join(args), r.returncode, r.stdout, r.stderr))
    return r


def git(cwd, *args):
    subprocess.run(["git", "-C", cwd] + list(args), env=ENV, check=True, capture_output=True, text=True)


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


class Parsing(unittest.TestCase):
    def test_legacy_and_named_filenames(self):
        m = sdd.ID_RE.match("CR-080-payer-catalog.md")
        self.assertEqual((m.group(2), m.group(3), m.group(4)), (None, "080", "payer-catalog"))
        m = sdd.ID_RE.match("CR-alice-001-payout-limit.md")
        self.assertEqual((m.group(2), m.group(3), m.group(4)), ("alice", "001", "payout-limit"))

    def test_item_refs_accept_names(self):
        self.assertEqual(sdd.ITEM_REF_RE.findall("见 AC-12, FR-bob-3 与 BR-alice-10"),
                         ["AC-12", "FR-bob-3", "BR-alice-10"])

    def test_item_block_bullet_with_continuation(self):
        self.assertEqual(sdd.item_block(REQ, "FR-1"), "- **FR-1**: 客户可以发起出金. 续行也算这一条.")

    def test_item_block_rule_table_rows_are_one_item(self):
        self.assertEqual(sdd.item_block(REQ, "BR-1"), "| BR-1 | 余额不足 | 拒绝 | / | BR-1 | 其余 | 放行 |")
        self.assertEqual([i for i, _ in sdd.item_defs(REQ)], ["FR-1", "FR-2", "AC-1", "AC-2"])

    def test_change_log_mentions_are_not_definitions(self):
        self.assertIsNone(sdd.item_block(REQ + "\n- **FR-9**: 只在变更记录里\n", "FR-9"))

    def test_set_fm_list_inserts_after_affects_and_replaces(self):
        t = "---\nid: CR-1\naffects:\n  - REQ-001 (AC-1)\nsummary: >-\n  x\n---\nbody\n"
        t2 = sdd.set_fm_list(t, "baseline", ["REQ-001 AC-1 aaaa"])
        self.assertIn("  - REQ-001 (AC-1)\nbaseline:\n  - REQ-001 AC-1 aaaa\nsummary", t2)
        t3 = sdd.set_fm_list(t2, "baseline", ["REQ-001 AC-1 bbbb"])
        self.assertEqual(t3.count("baseline:"), 1)
        self.assertIn("bbbb", t3)
        self.assertNotIn("aaaa", t3)


class Team(unittest.TestCase):
    def setUp(self):
        self.w = tempfile.mkdtemp()
        self.remote = os.path.join(self.w, "remote.git")
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", self.remote], env=ENV, check=True)
        self.alice = self.clone("alice")
        write(os.path.join(self.alice, "req", "REQ-001-payout.md"), REQ)
        write(os.path.join(self.alice, "sdd.json"),
              '{"mode": "team", "authors": ["alice", "bob"], "release_owner": "alice", "since": "2026-12-05"}')
        run(self.alice, "init", check=True)
        with open(os.path.join(self.alice, ".gitignore"), "a") as f:
            f.write("release/\n")
        self.commit_push(self.alice, "init")
        self.bob = self.clone("bob")
        run(self.bob, "init", check=True)
        git(self.alice, "config", "sdd.author", "alice")
        git(self.bob, "config", "sdd.author", "bob")

    def tearDown(self):
        shutil.rmtree(self.w)

    def clone(self, who):
        d = os.path.join(self.w, who)
        subprocess.run(["git", "clone", "-q", self.remote, d], env=ENV, check=True, capture_output=True)
        return d

    def commit_push(self, d, msg, branch="main"):
        git(d, "add", "-A")
        git(d, "commit", "-qm", msg)
        if branch == "main":
            subprocess.run(["git", "-C", d, "pull", "-q", "--rebase", "origin", "main"], env=ENV, capture_output=True)
        git(d, "push", "-q", "origin", "HEAD:" + branch)

    def new_cr(self, d, slug):
        out = run(d, "new-cr", slug, check=True).stdout
        return [l.split("/cr/")[1][:-len("-" + slug + ".md")] for l in out.splitlines() if "/cr/" in l][0]

    def set_affects(self, d, cid, affects):
        p = [os.path.join(d, "cr", f) for f in os.listdir(os.path.join(d, "cr")) if f.startswith(cid + "-")][0]
        write(p, read(p).replace("  - REQ-NNN (FR-x, BR-y, AC-z)", "  - " + affects))
        return p

    def test_author_required(self):
        git(self.bob, "config", "--unset", "sdd.author")
        r = run(self.bob, "new-cr", "x")
        self.assertEqual(r.returncode, 2)
        self.assertIn("sdd.author", r.stderr)

    def test_author_must_be_on_roster(self):
        git(self.bob, "config", "sdd.author", "smith")
        self.assertIn("不在", run(self.bob, "new-cr", "x").stderr)

    def test_each_author_has_own_sequence(self):
        self.assertEqual(self.new_cr(self.alice, "a"), "CR-alice-001")
        self.assertEqual(self.new_cr(self.alice, "b"), "CR-alice-002")
        self.assertEqual(self.new_cr(self.bob, "c"), "CR-bob-001")

    def test_sequence_sees_own_remote_branches(self):
        # 同一个人在另一台机器 / 分支上已经用了 001, 这边不能再发 001
        other = self.clone("alice2")
        git(other, "config", "sdd.author", "alice")
        run(other, "init", check=True)
        self.new_cr(other, "elsewhere")
        self.commit_push(other, "x", branch="alice/elsewhere")
        self.assertEqual(self.new_cr(self.alice, "here"), "CR-alice-002")

    def test_parallel_sessions_get_distinct_ids(self):
        with ThreadPoolExecutor(6) as ex:
            ids = list(ex.map(lambda i: self.new_cr(self.alice, "p%d" % i), range(6)))
        self.assertEqual(len(set(ids)), 6, ids)

    def test_next_item_per_author_and_counts_in_flight_crs(self):
        self.assertEqual(run(self.alice, "next-item", "REQ-001", "AC", "--count", "2", check=True).stdout.split(),
                         ["AC-alice-1", "AC-alice-2"])
        cid = self.new_cr(self.alice, "a")
        self.set_affects(self.alice, cid, "REQ-001 (AC-1, AC-alice-1)")
        # 在途 CR 的变更表已经写了 AC-alice-1, 下一个就是 2
        self.assertEqual(run(self.alice, "next-item", "REQ-001", "AC", check=True).stdout.split(), ["AC-alice-2"])
        self.assertEqual(run(self.bob, "next-item", "REQ-001", "AC", check=True).stdout.split(), ["AC-bob-1"])

    def test_pin_check_and_overlap(self):
        sid = self.new_cr(self.bob, "memo")
        self.set_affects(self.bob, sid, "REQ-001 (AC-1)")
        run(self.bob, "pin", sid, check=True)
        self.commit_push(self.bob, "bob cr", branch="bob/memo")
        fid = self.new_cr(self.alice, "limit")
        self.set_affects(self.alice, fid, "REQ-001 (AC-1, AC-alice-1)")
        out = run(self.alice, "pin", fid, check=True).stdout
        self.assertIn("REQ-001 AC-1 ", out)
        self.assertIn("新增条目不记", out)
        self.assertIn("%s (origin/bob/memo): REQ-001 AC-1" % sid, out)
        self.assertEqual(run(self.alice, "check", fid, "--strict").returncode, 0)
        # bob 落实, 改了 AC-1
        p = os.path.join(self.bob, "req", "REQ-001-payout.md")
        write(p, read(p).replace("发起后状态为处理中.", "发起后状态为处理中, 显示附言.").replace(
            "| 2026-10-01 | - | 初稿 |", "| 2026-10-01 | - | 初稿 |\n| 2099-01-01 | %s | 改 AC-1 |" % sid))
        self.commit_push(self.bob, "bob 落实")
        git(self.alice, "pull", "-q", "--rebase", "origin", "main")
        r = run(self.alice, "check", fid, "--strict")
        self.assertEqual(r.returncode, 1)
        self.assertIn("REQ-001 AC-1 原文变了", r.stdout)
        self.assertIn("%s (2099-01-01)" % sid, r.stdout)
        self.assertIn("1 条在立 CR 之后被改过", run(self.alice, "status", fid).stdout)
        # 自己落实造成的变化不算漂移
        self.assertEqual(run(self.bob, "check", sid, "--strict").returncode, 0)
        # 照新原文改完 CR 再 pin, 就过了
        run(self.alice, "pin", fid, check=True)
        self.assertEqual(run(self.alice, "check", fid, "--strict").returncode, 0)

    def test_release_inbox_flow(self):
        sid = self.new_cr(self.bob, "memo")
        out = run(self.bob, "new-spec", sid, check=True).stdout
        self.assertIn("release-inbox/", out)
        inbox = os.path.join(self.bob, "release-inbox", sid + "-memo.md")
        with open(inbox, "a") as f:
            f.write("- 迁移 1\n")
        self.commit_push(self.bob, "bob spec")
        git(self.alice, "pull", "-q", "--rebase", "origin", "main")
        # 非负责人不能并入
        self.assertIn("只有上线负责人", run(self.bob, "release-import", sid).stderr)
        # 没定批次: 拒绝
        self.assertIn("还没定上线批次", run(self.alice, "release-import", sid).stderr)
        crp = [os.path.join(self.alice, "cr", f) for f in os.listdir(os.path.join(self.alice, "cr")) if f.startswith(sid)][0]
        write(crp, read(crp).replace("release:  ", "release: sprint1  ", 1))
        self.assertEqual(sdd.parse_cr(crp)["release"], "sprint1")
        self.assertIn("未并入", run(self.alice, "release-inbox").stdout)
        os.makedirs(os.path.join(self.alice, "release", "sprint1"), exist_ok=True)
        self.assertEqual(run(self.alice, "new-runbook", "test", "sprint1").returncode, 2)
        run(self.alice, "release-import", sid, check=True)
        dest = os.path.join(self.alice, "release", "sprint1", sid + "-memo.md")
        self.assertIn("- 迁移 1", read(dest))
        with open(dest, "a") as f:
            f.write("本机加的生产取值\n")
        # bob 再改
        git(self.alice, "add", "-A"); git(self.alice, "commit", "-qm", "batch"); git(self.alice, "push", "-q", "origin", "HEAD:main")
        git(self.bob, "pull", "-q", "--rebase", "origin", "main")
        with open(inbox, "a") as f:
            f.write("- 回填 1\n")
        self.commit_push(self.bob, "bob 补")
        git(self.alice, "pull", "-q", "--rebase", "origin", "main")
        self.assertIn("并入后又改了", run(self.alice, "release-inbox", "sprint1").stdout)
        r = run(self.alice, "release-import", sid)
        self.assertEqual(r.returncode, 1)
        self.assertIn("+- 回填 1", r.stdout)
        self.assertIn("本机加的生产取值", read(dest))     # 不覆盖
        self.assertNotIn("- 回填 1", read(dest))
        run(self.alice, "release-import", sid, "--merged", check=True)
        self.assertIn("已并入", run(self.alice, "release-inbox").stdout)
        self.assertEqual(run(self.alice, "new-runbook", "test", "sprint1").returncode, 0)
        run(self.alice, "release-inbox", "--clean", "sprint1", check=True)
        self.assertFalse(os.path.exists(os.path.join(self.alice, "release-inbox", sid + "-memo.md")))

    def test_owner_writes_release_dir_directly(self):
        fid = self.new_cr(self.alice, "own")
        r = run(self.alice, "new-spec", fid)
        self.assertIn("还没定上线批次", r.stderr)   # 负责人照旧按批次建在本机 release/

    def test_validate_duplicates_and_legacy_after_since(self):
        fid = self.new_cr(self.alice, "a")
        src = [os.path.join(self.alice, "cr", f) for f in os.listdir(os.path.join(self.alice, "cr")) if f.startswith(fid)][0]
        shutil.copy(src, os.path.join(self.alice, "cr", fid + "-dup.md"))
        legacy = os.path.join(self.alice, "cr", "CR-002-old-style.md")
        import re
        write(legacy, re.sub(r"(?m)^created: .*$", "created: 2099-01-02", read(src).replace("id: " + fid, "id: CR-002")))
        r = run(self.alice, "validate")
        self.assertEqual(r.returncode, 1)
        self.assertIn("%s 有 2 个文件同号" % fid, r.stdout)
        self.assertIn("CR-002-old-style.md: 创建于", r.stdout)
        self.assertNotIn("INDEX.md 与实际不一致", r.stdout)

    def test_validate_duplicate_item_definition(self):
        p = os.path.join(self.alice, "req", "REQ-001-payout.md")
        write(p, read(p).replace("- **AC-2**", "- **AC-1** (FR-1): 重号.\n- **AC-2**"))
        self.assertIn("AC-1 定义了 2 次", run(self.alice, "validate").stdout)

    def test_lessons_next_id(self):
        write(os.path.join(self.alice, "lessons.md"), "| L-1 | A | x | | | | 1 |\n| L-alice-2 | A | y | | | | 1 |\n")
        self.assertEqual(run(self.alice, "lessons", "--next-id", check=True).stdout.strip(), "L-alice-3")
        self.assertEqual(run(self.bob, "lessons", "--next-id", check=True).stdout.strip(), "L-bob-1")


class Personal(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        write(os.path.join(self.d, "req", "REQ-001-payout.md"), REQ)
        run(self.d, "init", check=True)

    def tearDown(self):
        shutil.rmtree(self.d)

    def test_personal_mode_keeps_numeric_ids(self):
        run(self.d, "new-cr", "a", check=True)
        run(self.d, "new-cr", "b", check=True)
        self.assertEqual(sorted(os.listdir(os.path.join(self.d, "cr"))), ["CR-001-a.md", "CR-002-b.md"])
        self.assertEqual(run(self.d, "next-item", "REQ-001", "AC", check=True).stdout.strip(), "AC-3")
        self.assertIn("个人模式", run(self.d, "whoami", check=True).stdout)


if __name__ == "__main__":
    unittest.main()
