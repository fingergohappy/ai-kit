#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""sdd.py - REQ / CR / spec / review 工作流的确定性部分.

只依赖 Python 3 标准库, Claude Code / Codex / pi 下都能直接跑.
文档根默认 docs/sdd (从当前目录向上查找), 可用 --root 或环境变量 SDD_ROOT 覆盖.

子命令:
  init                    建目录 (含 release/runbook/) + INDEX + 把 _secret/ 加进 .gitignore (约定只在 skill 里, 不放 README);
                          docs/sdd 自己是 git 仓库时再装 pre-commit hook 跑 secret-scan --staged
  secret-scan [--staged]  拿 _secret/ 里 (及 _secret/sources 列出的本机文件) 的密钥真值逐字比对
                          跟踪的文件; --staged 只扫暂存区新增的行并加跑 gitleaks. 命中退出 1, 不回显值
  status [CR-NNN] [--write]  全局状态; 给 CR 时输出 8 关的进度表 (每关带文件证据) 与下一步;
                          --write 另把这份表写进工作目录的 PROGRESS.md
  next-id REQ|CR          下一个可用编号
  new-req <slug> [标题]    从模板建 REQ
  new-cr <slug> [标题] [--new]   从模板建 CR (--new: 新增业务的立项 CR; 不带则是变更 CR).
                          同时把草稿目录 draft/<slug> 移成工作目录 work/CR-NNN-<slug>
  new-draft <slug|CR-NNN> <topic>   建草稿文件
  new-spec <CR-NNN>       从模板建实施 spec, 并建上线产物 release/<批次>/CR-NNN-<slug>.md.
                          批次取 CR frontmatter 的 `release:`; 没填就拒绝 (先问用户放哪一批)
  new-seed <CR-NNN> [名字]  从模板建要人手跑的 SQL, 放 release/<批次>/CR-NNN-<slug>.seed[-<名字>].sql.
                          只装 "跑完即弃" 的那类; 参考数据与环境配置的归宿在项目仓库里.
                          批次规则同 new-spec
  new-review <CR-NNN> docs|spec|impl   从模板建 review
  new-runbook <环境> <批次>  建上线手册目录 release/runbook/<环境>/<批次>/{runbook.md, log.md, sql/, scripts/}
                          (/runbook 用; 已有的文件不动), 并列出 release/<批次>/ 下的上线文件
  validate                一致性检查 (退出码: 有 error 时 1). 含上线批次: 有 release 文件却没填
                          `release:`, 或文件不在 release/<批次>/ 下 (含旧的顶层位置), 报警告
  index                   重新生成 INDEX.md
  lessons [--init] [--next-id]   错题本 docs/sdd/lessons.md: 摘要 / 建文件 / 下一个 L 编号
  团队模式 (docs/sdd/sdd.json 里 mode=team; 名字取 git config sdd.author):
  whoami                  当前模式、我的名字、名册、上线负责人
  next-item <REQ> FR|BR|AC|OQ [--count N]   REQ 里下一个可用条目号 (团队模式带名字: AC-bob-4)
  pin <CR>                把 CR 挂的条目当前原文的指纹写进 CR 头部 baseline, 并列出挂同样条目的在途 CR
  check <CR> [--strict]   重算指纹与 baseline 比; 立 CR 之后被改过的条目逐条报出并指出是谁改的
  overlaps <CR>           还没 fixed、挂了同样条目的其它 CR (本机 + 远端分支)
  release-inbox [批次] [--clean 批次]   成员提交的上线文件 (release-inbox/) 的并入状态 / 清理
  release-import <CR> [--merged]        上线负责人把收件箱里这个 CR 的文件并入本机 release/<批次>/
  prune <CR-NNN> [--dry-run] [--keep draft|spec|reviews]
                          删除 CR 工作目录里的草稿 spec.md *.sql reviews/ (--keep 逐项保留);
                          上线产物在 release/ 下, 不归 prune 管
                          CR fixed, 各 review fixed 且头部 "提炼" 已填, 才删;
                          手工 SQL 在 release/ 下, 不归 prune 管 (它要活到真跑过)
"""
import argparse
import datetime as _dt
import glob
import os
import re
import shutil
import subprocess
import sys
import unicodedata

HERE = os.path.dirname(os.path.abspath(__file__))
TEMPLATES = os.path.normpath(os.path.join(HERE, "..", "assets", "templates"))

REQ_STATUS = ("draft", "implemented", "superseded", "retired")
CR_STATUS = ("to fix", "fixing", "fixed", "rejected")
REVIEW_STATUS = ("to fix", "fixing", "fixed")
STAGES = ("docs", "spec", "impl")
STAGE_FILE = {"docs": "01-docs.md", "spec": "02-spec.md", "impl": "03-impl.md"}
STAGE_PREFIX = {"docs": "D", "spec": "S", "impl": "I"}
SLUG_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
# 团队模式 (docs/sdd/sdd.json) 下新建的编号带作者名: CR-alice-001, AC-bob-3, L-alice-1.
# 名字只有小写字母, 后面紧跟数字, 所以与老格式 (CR-080-<slug>) 和 slug 都能无歧义地分开.
NAME = r"[a-z]{2,12}"
NAME_RE = re.compile(r"^%s$" % NAME)
ID_RE = re.compile(r"^(REQ|CR)-(?:(%s)-)?(\d{3,})-([a-z0-9-]+)\.md$" % NAME)
DOC_ID = r"(?:%s-)?\d{3,}" % NAME          # REQ / CR 编号去掉前缀后的部分
ITEM_NUM = r"(?:%s-)?\d+" % NAME           # 条目 / L 编号去掉前缀后的部分
ITEM_KINDS = ("FR", "BR", "AC", "OQ")
# 指向草稿 / 工作目录的相对链接: 草稿会并入工作目录, 工作目录提炼后整个删掉,
# 断链是预期内的, 只警告不报错
TRANSIENT_LINK_RE = re.compile(r"(?:^|/)(?:draft|work)/")


# ---------- 基础 ----------

def die(msg, code=2):
    sys.stderr.write("错误: %s\n" % msg)
    sys.exit(code)


def today():
    return _dt.date.today().isoformat()


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def write(path, text):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def git_head(root):
    try:
        out = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=root,
                             capture_output=True, text=True, timeout=5)
        return out.stdout.strip() or "(无 git)"
    except Exception:
        return "(无 git)"


def find_root(explicit):
    if explicit:
        return os.path.abspath(explicit)
    env = os.environ.get("SDD_ROOT")
    if env:
        return os.path.abspath(env)
    cur = os.getcwd()
    while True:
        cand = os.path.join(cur, "docs", "sdd")
        if os.path.isdir(os.path.join(cand, "req")) and os.path.isdir(os.path.join(cand, "cr")):
            return cand
        parent = os.path.dirname(cur)
        if parent == cur:
            return None
        cur = parent


def need_root(args):
    root = find_root(args.root)
    if not root:
        die("找不到 docs/sdd (需含 req/ 与 cr/). 先运行 `sdd.py init`, 或用 --root 指定.")
    return root


# ---------- 团队模式 ----------
# docs/sdd/sdd.json 存在且 mode=team 才是团队模式; 没有这个文件一切照个人模式 (老行为).
#   {"mode": "team", "authors": ["alice", "bob"], "release_owner": "alice", "since": "2026-12-05"}
# 个人的名字取 `git config sdd.author`, 不从 user.name 推 (一个人常有多个提交身份).

TEAM_FILE = "sdd.json"
LOCK_DIR = ".sdd.lock"
INBOX = "release-inbox"


def load_team(root, need_author=False):
    """团队配置 dict (含 author / is_owner); 个人模式返回 None.

    need_author: 要分配编号的命令传 True -- 没配名字或名字不在名册就拒绝, 免得分出一个
    别人也可能用的号.
    """
    path = os.path.join(root, TEAM_FILE)
    if not os.path.isfile(path):
        return None
    import json
    try:
        cfg = json.loads(read(path))
    except ValueError as e:
        die("%s 不是合法 JSON: %s" % (path, e))
    if cfg.get("mode") != "team":
        return None
    authors = [a for a in cfg.get("authors") or [] if isinstance(a, str)]
    bad = [a for a in authors if not NAME_RE.match(a)]
    if bad:
        die("%s: authors 里的名字只能是 2-12 个小写字母: %s" % (path, ", ".join(bad)))
    try:
        author = subprocess.run(["git", "-C", root, "config", "--get", "sdd.author"],
                                capture_output=True, text=True, timeout=5).stdout.strip()
    except Exception:
        author = ""
    team = {"authors": authors, "release_owner": cfg.get("release_owner") or "",
            "since": str(cfg.get("since") or ""), "author": author, "path": path}
    team["is_owner"] = bool(author) and author == team["release_owner"]
    if need_author:
        if not author:
            die("团队模式 (%s) 要先配自己的名字: git config --global sdd.author <名字>\n"
                "  名字必须在名册里: %s" % (path, ", ".join(authors) or "(名册为空)"))
        if author not in authors:
            die("sdd.author=%s 不在 %s 的名册 (%s) 里. 新成员先把名字加进名册 (走 PR), 或改正手误"
                % (author, path, ", ".join(authors) or "空"))
    return team


def _git_out(root, *args, timeout=10):
    """git 输出; 失败 (不是仓库 / 没有远端 / 超时) 返回 None, 调用方当作没有."""
    try:
        r = subprocess.run(["git", "-C", root] + list(args), capture_output=True, text=True, timeout=timeout)
    except Exception:
        return None
    return r.stdout if r.returncode == 0 else None


_FETCHED = set()


def remote_refs(root):
    """所有远端分支 (别人推上来的 PR 分支都在这里). 每个进程先试一次 fetch, 离线就用上次的结果."""
    if root not in _FETCHED:
        _FETCHED.add(root)
        if os.environ.get("SDD_NO_FETCH") != "1" and (_git_out(root, "remote") or "").strip():
            _git_out(root, "fetch", "--quiet", "--all", "--prune", timeout=20)
    out = _git_out(root, "for-each-ref", "--format=%(refname)", "refs/remotes") or ""
    return [r for r in out.split() if not r.endswith("/HEAD")]


def _sdd_prefix(root):
    """docs/sdd 在所在 git 仓库里的路径前缀 ("" = 它自己就是仓库根)."""
    out = _git_out(root, "rev-parse", "--show-prefix")
    return (out or "").strip()


def remote_files(root, sub):
    """[(ref, 相对 sdd 根的路径)]: 各远端分支上 sdd/<sub>/ 下的文件."""
    prefix = _sdd_prefix(root)
    found = []
    for ref in remote_refs(root):
        out = _git_out(root, "ls-tree", "-r", "--name-only", ref, "--", prefix + sub + "/")
        for line in (out or "").splitlines():
            found.append((ref, line[len(prefix):] if prefix and line.startswith(prefix) else line))
    return found


def remote_text(root, ref, rel):
    return _git_out(root, "show", "%s:%s%s" % (ref, _sdd_prefix(root), rel))


class id_lock(object):
    """分配编号的本机互斥: docs/sdd 是各 worktree 共用的软链接, 两个会话同时 new-cr 会拿到同一个号.
    mkdir 是原子的; 超过 60 秒的锁当作上次崩溃留下的, 清掉."""

    def __init__(self, root):
        self.path = os.path.join(root, LOCK_DIR)

    def __enter__(self):
        import time
        for _ in range(200):
            try:
                os.mkdir(self.path)
                return self
            except FileExistsError:
                try:
                    if time.time() - os.path.getmtime(self.path) > 60:
                        os.rmdir(self.path)
                        continue
                except OSError:
                    pass
                time.sleep(0.05)
        die("%s 被占用超过 10 秒 (另一个会话正在分配编号?); 确认没有别的 sdd.py 在跑后删掉它" % self.path)

    def __exit__(self, *exc):
        try:
            os.rmdir(self.path)
        except OSError:
            pass


COMMENT_RE = re.compile(r"<!--.*?-->", re.S)


FRONTMATTER_RE = re.compile(r"\A---[ \t]*\r?\n(.*?)\r?\n---[ \t]*\r?\n?", re.S)
FM_KEY_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_-]*):(.*)$")


def _strip_comment(v):
    """剥行尾注释. 引号内的 # 不算; 必须在判断值的类型之前做 -- 否则 `>- # 说明` 不等于 `>-`,
    `[L-1] # ... [L-3] ...` 的右括号也会找错."""
    v = v.strip()
    if v.startswith("#"):     # 整行只有注释 (如 `affects:   # 说明`)
        return ""
    if v[:1] in ('"', "'"):
        end = v.find(v[0], 1)
        if end > 0:
            tail = v[end + 1:]
            return v[:end + 1] if "#" in tail else v
    i = v.find(" #")
    return v[:i].rstrip() if i >= 0 else v


def _scalar(raw):
    """标量: 引号 / 布尔 / null / 裸串 (中文, 空格, 括号原样保留)."""
    v = _strip_comment(raw)
    if v[:1] in ('"', "'"):
        end = v.find(v[0], 1)
        if end > 0:
            return v[1:end]
    low = v.lower()
    if low in ("true", "yes"):
        return True
    if low in ("false", "no"):
        return False
    if low in ("null", "~"):
        return None
    return v


def parse_frontmatter(text, where=""):
    """解析文档头部的 YAML frontmatter, 只认这几种写法 (够用且能自己解析, 不依赖 PyYAML):

        key: 标量            key: [a, b]          key:            key: >-
                                                    - a             一段折叠成
                                                    - b             一行的文字

    嵌套映射不支持 -- 用不到, 遇到直接报错, 免得静默解析成别的东西.
    返回 (dict, 正文); 没有 frontmatter 返回 (None, 原文).
    """
    m = FRONTMATTER_RE.match(text)
    if not m:
        return None, text
    body, lines, data, i = text[m.end():], m.group(1).split("\n"), {}, 0
    while i < len(lines):
        line = lines[i].rstrip(); i += 1
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        km = FM_KEY_RE.match(line)
        if not km:
            die("%s frontmatter 无法解析的行: %r\n  只支持 key: 标量 / key: [a, b] / key: 后跟 \"- 项\" / key: >- 块标量" % (where, line))
        key, rest = km.group(1), _strip_comment(km.group(2))
        if rest in (">", ">-", "|", "|-"):
            buf = []
            while i < len(lines) and (not lines[i].strip() or lines[i][:1] in (" ", "\t")):
                buf.append(lines[i].strip()); i += 1
            sep = " " if rest[0] == ">" else "\n"
            data[key] = sep.join(x for x in buf if x)
        elif rest == "":
            items = []
            while i < len(lines) and lines[i].lstrip().startswith("- "):
                items.append(_scalar(lines[i].lstrip()[2:])); i += 1
            data[key] = items
        elif rest.startswith("["):
            inner = rest[1:rest.rfind("]")] if "]" in rest else rest[1:]
            data[key] = [_scalar(x) for x in inner.split(",") if x.strip()]
        else:
            data[key] = _scalar(rest)
    return data, body


# 旧写法 (正文顶部的 | 字段 | 值 | 表) -> frontmatter 的键. 迁移期降级用, 会出警告.
LEGACY_FIELDS = (("编号", "id"), ("状态", "status"), ("创建日期", "created"), ("最后更新", "updated"),
                 ("提出日期", "created"), ("关联需求", "related"), ("影响需求", "affects"),
                 ("立项需求", "affects"), ("摘要", "summary"), ("变更", "cr"), ("基点", "base"),
                 ("阶段", "stage"), ("结论", "verdict"), ("审查者", "reviewer"), ("日期", "date"),
                 ("提炼", "distilled"), ("关联", "key"), ("性质", "kind"), ("主题", "topic"))


def table_field(text, name):
    m = re.search(r"^\|\s*%s\s*\|\s*(.*?)\s*\|\s*$" % re.escape(name), text, re.M)
    return COMMENT_RE.sub("", m.group(1)).strip() if m else None


def doc_meta(text, where=""):
    """(元数据 dict, 是否旧表格写法). 优先 frontmatter, 没有则回退旧表格."""
    d, _ = parse_frontmatter(text, where)
    if d is not None:
        return d, False
    d = {}
    for zh, en in LEGACY_FIELDS:
        v = table_field(text, zh)
        if v and not d.get(en):
            d[en] = v
    return d, True


FM_RISKY_RE = re.compile(r"[:]\s")


def fm_lint(text, where):
    """检查 frontmatter 里的裸标量会不会被标准 YAML 解析器读成别的东西.

    我们自己的解析器很宽容, 但 pi / Obsidian / GitHub 用的是标准解析器: 裸标量里出现 ": "
    会被当成嵌套映射 (\"Nested mappings are not allowed\"), 以 [ { & * ! | > % @ ` 开头会被
    当成流式集合或指令. 这类值必须加引号或写成 >- 块标量. 返回警告列表.
    """
    m = FRONTMATTER_RE.match(text)
    if not m:
        return []
    out, lines, i = [], m.group(1).split("\n"), 0
    while i < len(lines):
        line = lines[i]; i += 1
        st = line.strip()
        if not st or st.startswith("#"):
            continue
        km = FM_KEY_RE.match(line)
        if km and km.group(2).strip() in (">", ">-", "|", "|-"):
            while i < len(lines) and (not lines[i].strip() or lines[i][:1] in (" ", "\t")):
                i += 1                      # 块标量内部随便写, 跳过
            continue
        val = km.group(2).strip() if km else (st[2:].strip() if st.startswith("- ") else "")
        key = km.group(1) if km else "列表项"
        if not val or val[:1] in ('"', "'") or val.startswith("["):
            continue
        if FM_RISKY_RE.search(val):
            out.append("%s: frontmatter `%s` 的值含 \": \", 标准 YAML 会读成嵌套映射 -- 加引号或用 >-: %s" % (where, key, val[:60]))
        elif val[0] in "[]{}&*!|>%@`":
            out.append("%s: frontmatter `%s` 的值以 %r 开头, 标准 YAML 会当语法 -- 加引号: %s" % (where, key, val[0], val[:60]))
    return out


def as_list(v):
    """frontmatter 里是列表就原样; 旧写法是一整串 (内含 \"(FR-8, AC-8)\" 这类逗号), 不切开."""
    if v is None or v == "" or v is False:
        return []
    return list(v) if isinstance(v, list) else [v]


def h1(text):
    """一级标题, 去掉 "REQ-001: " 这类编号前缀."""
    m = re.search(r"^#\s+(.+?)\s*$", text, re.M)
    if not m:
        return ""
    return re.sub(r"^(?:REQ|CR)-%s\s*[:：]\s*" % ITEM_NUM, "", m.group(1).strip())


def list_docs(root, kind):
    d = os.path.join(root, "req" if kind == "REQ" else "cr")
    out = []
    if not os.path.isdir(d):
        return out
    for fn in sorted(os.listdir(d)):
        m = ID_RE.match(fn)
        if m and m.group(1) == kind:
            author = m.group(2) or ""
            out.append({"id": "%s-%s%s" % (m.group(1), author + "-" if author else "", m.group(3)),
                        "num": int(m.group(3)), "author": author,
                        "slug": m.group(4), "path": os.path.join(d, fn), "file": fn})
    return out


def id_sort_key(item_id):
    """FR-12 / AC-bob-3 / L-alice-2 / CR-alice-001 排序用: 老格式在前按数字, 带名字的按 (名字, 数字)."""
    parts = item_id.split("-")
    num = int(parts[-1]) if parts[-1].isdigit() else 0
    author = parts[1] if len(parts) > 2 else ""
    return (author, num)


def next_id(root, kind, team=None):
    """下一个可用编号. 个人模式: 本机最大号 + 1. 团队模式: 本人序列 (本机 + 远端分支) 最大号 + 1."""
    if not team:
        nums = [d["num"] for d in list_docs(root, kind) if not d["author"]]
        return "%s-%03d" % (kind, (max(nums) + 1) if nums else 1)
    me = team["author"]
    nums = [d["num"] for d in list_docs(root, kind) if d["author"] == me]
    sub = "req" if kind == "REQ" else "cr"
    for _, rel in remote_files(root, sub):
        m = ID_RE.match(os.path.basename(rel))
        if m and m.group(1) == kind and m.group(2) == me:
            nums.append(int(m.group(3)))
    return "%s-%s-%03d" % (kind, me, (max(nums) + 1) if nums else 1)


def cr_dir(root, cr_id):
    """work/CR-NNN-<slug>/ ; 不存在返回 None."""
    nc = os.path.join(root, "work")
    if not os.path.isdir(nc):
        return None
    for fn in os.listdir(nc):
        if fn.startswith(cr_id + "-") and os.path.isdir(os.path.join(nc, fn)):
            return os.path.join(nc, fn)
    return None


def find_cr(root, cr_id):
    for d in list_docs(root, "CR"):
        if d["id"] == cr_id:
            return d
    return None


def fill(template_name, mapping):
    path = os.path.join(TEMPLATES, template_name)
    if not os.path.isfile(path):
        die("模板缺失: %s" % path)
    text = read(path)
    for k, v in mapping.items():
        text = text.replace("{{%s}}" % k, v)
    return text


# ---------- 解析 REQ / CR / review / spec ----------

FR_RE = re.compile(r"\*\*(FR-%s)\*\*" % ITEM_NUM)
BR_RE = re.compile(r"\b(BR-%s)\b" % ITEM_NUM)
AC_RE = re.compile(r"\*\*(AC-%s)\*\*\s*\(([^)]*)\)" % ITEM_NUM)
ITEM_REF_RE = re.compile(r"\b((?:FR|BR|AC)-%s)\b" % ITEM_NUM)
REQ_REF_RE = re.compile(r"\b(REQ-%s)\b" % DOC_ID)
CR_REF_RE = re.compile(r"\b(CR-%s)\b" % DOC_ID)


def parse_req(path):
    t = read(path)
    frs = set(FR_RE.findall(t))
    brs = set(BR_RE.findall(t))
    acs = {}
    for ac, src in AC_RE.findall(t):
        acs[ac] = set(ITEM_REF_RE.findall(src))
    log = t[t.rfind("## 变更记录"):] if "## 变更记录" in t else ""
    m, legacy = doc_meta(t, path)
    return {"text": t, "status": m.get("status"), "id": m.get("id"), "created": str(m.get("created") or ""),
            "title": h1(t), "summary": m.get("summary") or "", "related": as_list(m.get("related")),
            "legacy": legacy, "frs": frs, "brs": brs, "acs": acs, "log": log}


def parse_cr(path):
    return parse_cr_text(read(path), path)


def parse_cr_text(t, where=""):
    m, legacy = doc_meta(t, where)
    affects = {}
    # 每项形如 "REQ-006 (FR-8, AC-8)"; 立项 CR 写 "REQ-009 (全文)" 则条目集为空.
    # 编号后允许跟 markdown 链接尾 "](...)" (旧表格写法), 再跟条目括号.
    for entry in as_list(m.get("affects")):
        for mm in re.finditer(r"(REQ-%s)(?:\]\([^)]*\))?\s*(?:\(([^)]*)\))?" % DOC_ID, str(entry)):
            affects.setdefault(mm.group(1), set()).update(ITEM_REF_RE.findall(mm.group(2) or ""))
    batch = m.get("release")
    # `release:` 留空时解析器给的是空列表; 没填与留空一样算未定
    batch = str(batch).strip() if batch not in (None, False, "", []) and not isinstance(batch, list) else ""
    return {"text": t, "status": m.get("status"), "id": m.get("id"), "kind": m.get("kind") or "change",
            "title": h1(t), "summary": m.get("summary") or "", "affects": affects, "legacy": legacy,
            "release": batch, "created": str(m.get("created") or ""),
            "baseline": [str(x) for x in as_list(m.get("baseline"))]}


FINDING_ROW_RE = re.compile(r"^\|\s*([DSI]-\d+)\s*\|(.*)$", re.M)


def parse_review(path):
    t = read(path)
    rows = []
    for m in FINDING_ROW_RE.finditer(t):
        cells = [c.strip() for c in m.group(2).strip().strip("|").split("|")]
        rows.append({"id": m.group(1), "cells": cells})
    m, legacy = doc_meta(t, path)
    return {"text": t, "status": m.get("status"), "verdict": m.get("verdict"),
            "stage": m.get("stage"), "rows": rows, "distill": m.get("distilled"), "legacy": legacy}


def distilled(value):
    """distilled: [L-1, L-3] 或 "无可提炼: 理由" 算已提炼; false / 空 / "待提炼" 算未提炼."""
    if isinstance(value, bool):
        return value
    if isinstance(value, list):
        return len(value) > 0
    v = (value or "").strip()
    return bool(v) and not v.startswith("待提炼")


def lesson_ids(value):
    if isinstance(value, list):
        return [x.strip() for x in value if isinstance(x, str) and re.fullmatch(r"L-%s" % ITEM_NUM, x.strip())]
    return re.findall(r"\bL-%s\b" % ITEM_NUM, value if isinstance(value, str) else "")


LESSON_ROW_RE = re.compile(r"^\|\s*(L-%s)\s*\|" % ITEM_NUM, re.M)


def lessons_path(root):
    return os.path.join(root, "lessons.md")


def lesson_ids_in_file(root):
    p = lessons_path(root)
    return set(LESSON_ROW_RE.findall(read(p))) if os.path.isfile(p) else set()


def review_findings_open(rv):
    """处置列为空 / 待修 的发现. 列序: 级别 | 车道 | 位置 | 发现 | 最小修复 | 处置 | 复核"""
    open_ = []
    for r in rv["rows"]:
        disp = r["cells"][5] if len(r["cells"]) > 5 else ""
        if not disp or disp in ("待修", "-"):
            open_.append(r["id"])
    return open_


def spec_steps(path):
    """§4 表: 返回 (总步数, 待办步数). 找不到表则 (0, 0)."""
    t = read(path)
    sec = re.search(r"^## 4\..*?(?=^## |\Z)", t, re.M | re.S)
    if not sec:
        return 0, 0
    total = pending = 0
    for line in sec.group(0).splitlines():
        if re.match(r"^\|\s*\d+[a-z]?\s*\|", line):
            total += 1
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if not cells or "待办" in cells[-1] or cells[-1] == "":
                pending += 1
    return total, pending



# ---------- 条目原文与指纹 ----------
# 一个 CR 挂的条目在它立好之后被别人改了 (两个 CR 改同一条 AC), git 不一定报冲突, 落实时就把
# 别人的改动覆盖了. 所以立 CR 时给每条受影响的条目记原文指纹 (CR 头部 `baseline`), 之后
# status / validate / 落实前重算比对. 指纹是脚本算的, 不靠人眼比 "现行" 那一列.

ITEM_DEF_RE = re.compile(r"^\s*(?:[-*]\s+)?\*\*((?:FR|BR|AC|OQ)-%s)\*\*|^\|\s*(?:\*\*)?((?:FR|BR|AC|OQ)-%s)(?:\*\*)?\s*\|"
                         % (ITEM_NUM, ITEM_NUM))
NEW_ITEM_RE = re.compile(r"\b((?:FR|BR|AC|OQ)-%s)\s*\(新增" % ITEM_NUM)


def req_body(text):
    """变更记录之前的正文: 条目只在这里定义, 变更记录里提到的不算."""
    return text.split("## 变更记录", 1)[0]


def item_defs(text):
    """正文里以列表项定义的条目 [(条目号, 行号)], 按出现顺序; 同号出现两次就是重号.

    表格行不算定义: 规则表里一条 BR 常占连续几行 (每行一个条件), 状态机表的 BR 行与下面
    的列表描述也是同一条 -- 它们是这条的原文 (进指纹), 不是重号.
    """
    out = []
    for i, line in enumerate(req_body(text).splitlines(), 1):
        m = ITEM_DEF_RE.match(line)
        if m and m.group(1):
            out.append((m.group(1), i))
    return out


def item_block(text, item):
    """一条条目的原文 (空白归一); 找不到返回 None.

    列表项: 从 `**AC-89**` 那行起, 连同缩进的续行; 表格里的 (BR 常见): 每一行带这个编号的行.
    一条 BR 同时有表格行和列表描述时都算进来, 改了哪一处指纹都会变.
    """
    lines = req_body(text).splitlines()
    parts = []
    for i, line in enumerate(lines):
        m = ITEM_DEF_RE.match(line)
        if not m or (m.group(1) or m.group(2)) != item:
            continue
        block = [line]
        if m.group(1):
            for nxt in lines[i + 1:]:
                if not nxt.strip() or not nxt[:1].isspace() or ITEM_DEF_RE.match(nxt):
                    break
                block.append(nxt)
        parts.append(" ".join(" ".join(block).split()))
    return " / ".join(parts) if parts else None


def fingerprint(block):
    import hashlib
    return hashlib.sha1(block.encode("utf-8")).hexdigest()[:8]


def find_req(root, rid):
    for d in list_docs(root, "REQ"):
        if d["id"] == rid:
            return d
    return None


def set_fm_list(text, key, items):
    """在 frontmatter 里写 (或替换) `key:` 列表块; 新键放在 affects 块之后."""
    m = FRONTMATTER_RE.match(text)
    if not m:
        die("没有 frontmatter, 写不了 %s" % key)
    lines = m.group(1).split("\n")
    out, i, insert_at = [], 0, None
    while i < len(lines):
        line = lines[i]
        km = FM_KEY_RE.match(line)
        if km and km.group(1) == key:
            i += 1
            while i < len(lines) and lines[i].lstrip().startswith("- "):
                i += 1
            continue
        out.append(line)
        i += 1
        if km and km.group(1) == "affects":
            while i < len(lines) and lines[i].lstrip().startswith("- "):
                out.append(lines[i]); i += 1
            insert_at = len(out)
    new = ["%s:" % key] + ["  - %s" % x for x in items]
    if insert_at is None:
        insert_at = len(out)
    out[insert_at:insert_at] = new
    head = text[:m.start(1)]
    return head + "\n".join(out) + text[m.end(1):]


def cr_items(root, info):
    """CR 挂的 (REQ, 条目) 对, 拆成 (已有的, 新增的). 新增 = 变更表标了 "(新增" 或 REQ 里还没有."""
    existing, new = [], []
    marked = set(NEW_ITEM_RE.findall(info["text"]))
    for rid, items in sorted(info["affects"].items()):
        req = find_req(root, rid)
        text = read(req["path"]) if req else ""
        for it in sorted(items, key=id_sort_key):
            if it in marked or item_block(text, it) is None:
                new.append((rid, it))
            else:
                existing.append((rid, it))
    return existing, new


def parse_baseline(info):
    """[(REQ, 条目, 指纹)]; 写错的行跳过."""
    out = []
    for line in info["baseline"]:
        parts = line.split()
        if len(parts) == 3:
            out.append(tuple(parts))
    return out


def who_changed(root, req_path, item, since, exclude=None):
    """谁改了这条: REQ 变更记录里 since 之后提到它的 CR; 找不到退回 git log.
    返回 (说明, 是否只有 exclude 这个 CR 自己)."""
    text = read(req_path)
    log = text[text.rfind("## 变更记录"):] if "## 变更记录" in text else ""
    hits = []
    for line in log.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) >= 3 and re.match(r"\d{4}-\d{2}-\d{2}", cells[0]) and (not since or cells[0] >= since) \
                and re.search(r"\b%s\b" % re.escape(item), line):
            hits.append((cells[1], cells[0]))
    if hits:
        only_self = bool(exclude) and all(c == exclude for c, _ in hits)
        return ", ".join("%s (%s)" % h for h in hits), only_self
    out = _git_out(os.path.dirname(req_path), "log", "-1", "--format=%h %an %ad", "--date=short", "--",
                   os.path.basename(req_path))
    return (("git: " + out.strip()) if out and out.strip() else "(查不到, 看 REQ 的 git 历史)"), False


def baseline_drift(root, info):
    """[(REQ, 条目, 记的指纹, 现在的指纹或 None, 现状说明)]."""
    out = []
    for rid, it, fp in parse_baseline(info):
        req = find_req(root, rid)
        if not req:
            out.append((rid, it, fp, None, "%s 不存在了" % rid))
            continue
        block = item_block(read(req["path"]), it)
        if block is None:
            out.append((rid, it, fp, None, "REQ 里没有这条了"))
            continue
        now = fingerprint(block)
        if now != fp:
            note = "已标删除" if "已删除" in block else "原文变了"
            out.append((rid, it, fp, now, note))
    return out


def all_crs_with_remote(root):
    """[(编号, 来源, parse 结果)]: 本机 cr/ 加各远端分支上的 cr/*.md, 同号本机优先."""
    seen, out = set(), []
    for d in list_docs(root, "CR"):
        seen.add(d["id"])
        out.append((d["id"], "本机", parse_cr(d["path"])))
    for ref, rel in remote_files(root, "cr"):
        m = ID_RE.match(os.path.basename(rel))
        if not m:
            continue
        cid = "CR-%s%s" % (m.group(2) + "-" if m.group(2) else "", m.group(3))
        if cid in seen:
            continue
        text = remote_text(root, ref, rel)
        if text is None:
            continue
        seen.add(cid)
        out.append((cid, ref.replace("refs/remotes/", ""), parse_cr_text(text, ref + ":" + rel)))
    return out


def overlaps(root, cr_id, info):
    """还没 fixed / rejected、和本 CR 挂了同一批条目的其它 CR: [(编号, 来源, [REQ 条目...])]."""
    mine = {(r, it) for r, its in info["affects"].items() for it in its}
    out = []
    for cid, src, other in all_crs_with_remote(root):
        if cid == cr_id or other["status"] in ("fixed", "rejected"):
            continue
        both = sorted(mine & {(r, it) for r, its in other["affects"].items() for it in its})
        if both:
            out.append((cid, src, ["%s %s" % x for x in both]))
    return out


# ---------- 子命令 ----------

SECRET_DIR = "_secret"


def ensure_ignored(base, entry):
    path = os.path.join(base, ".gitignore")
    text = open(path, encoding="utf-8").read() if os.path.exists(path) else ""
    if entry.strip("/") in [l.strip().strip("/") for l in text.splitlines()]:
        return
    with open(path, "a", encoding="utf-8") as f:
        if text and not text.endswith("\n"):
            f.write("\n")
        f.write(entry + "\n")
    print("已把 %s 加进 %s" % (entry, path))


def ensure_secret_ignored(base):
    """_secret/ 放上线用的密钥值, 永不入库; init 负责让 docs/sdd/.gitignore 排除它."""
    path = os.path.join(base, ".gitignore")
    text = open(path, encoding="utf-8").read() if os.path.exists(path) else ""
    if any(l.strip() in (SECRET_DIR, SECRET_DIR + "/", "/" + SECRET_DIR + "/") for l in text.splitlines()):
        return
    with open(path, "a", encoding="utf-8") as f:
        if text and not text.endswith("\n"):
            f.write("\n")
        f.write(SECRET_DIR + "/\n")
    print("已把 %s/ 加进 %s" % (SECRET_DIR, path))


# ---------- 密钥真值比对 ----------
# gitleaks 按格式认密钥, 认不出 UUID 形状的 key (Fireblocks 的 API key 就是 API user 的
# UUID). 这里拿 _secret/ 里的真值 (外加 _secret/sources 列出的本机文件或目录) 逐字比对,
# 输出只写文件, 行号和变量名, 不回显值 -- 回显一次就等于又泄漏一次.

SECRET_SOURCES_FILE = "sources"
# 按用途认: 变量名得像凭据, 且不是指向凭据的文件名 / 引用 / 指纹 / 标识.
_SECRET_NAME = re.compile(r"KEY|SECRET|TOKEN|PASSWORD|PASSWD|PRIVATE|CREDENTIAL|DSN|DATABASE_URL", re.I)
_NOT_SECRET_NAME = re.compile(r"(_FILE|_PATH|_REF|_FINGERPRINT|_ID|_URL)$", re.I)
# dotenv 语义: 值在引号里, 或者不带引号时到空白 / 行尾注释为止.
_ASSIGNMENT = re.compile(r"""^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s#]*))""")
_JSON_PAIR = re.compile(r'"([A-Za-z_][A-Za-z0-9_]*)"\s*:\s*"([^"]*)"')
_URL_PASSWORD = re.compile(r"^[a-z][a-z0-9+.-]*://[^:/@\s]+:([^@\s]+)@", re.I)
_PUBLIC_SUFFIXES = (".pub", ".csr", ".crt", ".cer")  # 公钥 / CSR / 证书不是机密
_MIN_SECRET_LEN = 12
HOOK_MARKER = "# sdd secret-scan (sdd.py init)"


def _read_small_text(path):
    try:
        if os.path.getsize(path) > 20 * 1024 * 1024:
            return None
        with open(path, "rb") as f:
            return f.read().decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return None  # zip 之类的二进制不是比对对象


def _secret_value(name, value):
    value = value.strip()
    m = _URL_PASSWORD.match(value)
    if m:
        return m.group(1) if len(m.group(1)) >= _MIN_SECRET_LEN else None
    if not _SECRET_NAME.search(name) or _NOT_SECRET_NAME.search(name):
        return None
    if len(value) < _MIN_SECRET_LEN or value.startswith("/") or re.fullmatch(r"https?://\S+", value):
        return None
    return value


def _secret_source_files(root):
    sdir = os.path.join(root, SECRET_DIR)
    entries = [sdir]
    listing = os.path.join(sdir, SECRET_SOURCES_FILE)
    for line in (_read_small_text(listing) or "").splitlines():
        line = line.split("#", 1)[0].strip()
        if line:
            entries.append(os.path.expanduser(line))
    files = []
    for e in entries:
        if os.path.isfile(e):
            files.append(e)
        elif os.path.isdir(e):
            for dp, _, fns in os.walk(e):
                files += [os.path.join(dp, fn) for fn in sorted(fns)]
    return [f for f in files if os.path.abspath(f) != os.path.abspath(listing)
            and not f.lower().endswith(_PUBLIC_SUFFIXES)]


def load_secret_needles(root):
    """{真值: 标签}; 标签是变量名加来源文件, 用来报告, 不含值."""
    needles = {}
    home = os.path.expanduser("~")
    for path in _secret_source_files(root):
        text = _read_small_text(path)
        if text is None:
            continue
        where = os.path.relpath(path, root) if os.path.abspath(path).startswith(os.path.abspath(root) + os.sep) \
            else path.replace(home, "~", 1)
        found = []
        if "PRIVATE KEY-----" in text:
            body = [l.strip() for l in text.splitlines() if l.strip() and not l.startswith("-----")]
            found += [("私钥第 %d 行" % (i + 1), l) for i, l in enumerate(body) if len(l) >= 40]
        else:
            for line in text.splitlines():
                m = _ASSIGNMENT.match(line)
                pairs = [(m.group(1), next(g for g in m.groups()[1:] if g is not None))] if m else []
                pairs += _JSON_PAIR.findall(line)
                found += [(n, _secret_value(n, v)) for n, v in pairs]
            lines = [l.strip() for l in text.splitlines() if l.strip()]
            if not found and len(lines) == 1 and len(lines[0]) >= 16 and " " not in lines[0]:
                found.append(("整个文件", lines[0]))  # 单行的 token 文件, 如 JWT
        for name, value in found:
            if value and value not in needles:
                needles[value] = "%s (%s)" % (name, where)
    return needles


def _git(root, *args):
    return subprocess.run(["git", "-C", root] + list(args), check=True, capture_output=True, text=True).stdout


def _tracked_texts(root):
    for rel in _git(root, "ls-files", "-z").split("\0"):
        path = os.path.join(root, rel)
        if rel and os.path.isfile(path) and not os.path.islink(path):
            text = _read_small_text(path)
            if text is not None:
                yield rel, 1, text


def _staged_texts(root):
    """暂存区里新增的行, 按 hunk 聚成一段, 带上起始行号."""
    rel, start, buf = None, 1, []
    for line in _git(root, "diff", "--cached", "-U0", "--no-color", "--no-ext-diff", "--relative").splitlines():
        if line.startswith("+++ ") or line.startswith("@@"):
            if rel and buf:
                yield rel, start, "\n".join(buf)
            buf = []
            if line.startswith("+++ "):
                rel = line[6:] if line.startswith("+++ b/") else None
            else:
                m = re.search(r"\+(\d+)", line)
                start = int(m.group(1)) if m else 1
        elif line.startswith("+") and rel:
            buf.append(line[1:])
    if rel and buf:
        yield rel, start, "\n".join(buf)


def _gitleaks_staged(root):
    """暂存区再过一遍 gitleaks (有就跑): 格式明显的密钥它认得, 真值比对认不出没见过的值."""
    exe = shutil.which("gitleaks")
    if not exe:
        print("secret-scan: 本机没有 gitleaks, 只做真值比对")
        return True
    cmd = [exe, "git", "--staged", "--no-banner", "--redact", "--verbose", "--exit-code", "3"]
    cfg = os.path.join(root, ".gitleaks.toml")
    if os.path.exists(cfg):
        cmd += ["--config", cfg]
    r = subprocess.run(cmd + [root], capture_output=True, text=True)
    if r.returncode == 3:
        print(r.stdout + r.stderr)
        return False
    if r.returncode != 0:
        print("secret-scan: gitleaks 没跑起来 (退出码 %d), 只做真值比对:\n%s" % (r.returncode, (r.stderr or r.stdout).strip()[-400:]))
    return True


def cmd_secret_scan(args):
    sys.exit(_secret_scan(args))


def _secret_scan(args):
    root = need_root(args)
    try:
        _git(root, "rev-parse", "--git-dir")
    except (subprocess.CalledProcessError, FileNotFoundError):
        die("%s 不在 git 仓库里, 没有要扫的东西." % root)
    gitleaks_ok = _gitleaks_staged(root) if args.staged else True
    needles = load_secret_needles(root)
    scope = "暂存区新增的行" if args.staged else "跟踪的文件"
    if not needles:
        print("secret-scan: %s/ 里没有密钥真值, 跳过真值比对" % SECRET_DIR)
        return 0 if gitleaks_ok else 1
    hits = set()
    for rel, start, text in (_staged_texts(root) if args.staged else _tracked_texts(root)):
        for value, label in needles.items():
            pos = text.find(value)
            while pos != -1:
                hits.add("%s:%d: %s" % (rel, start + text.count("\n", 0, pos), label))
                pos = text.find(value, pos + 1)
    if hits:
        print("secret-scan: 在%s里找到 %d 处密钥真值:" % (scope, len(hits)))
        for h in sorted(hits):
            print("  " + h)
        print("值只留在 %s/, 文档里写变量名和 \"值见 %s/...\"." % (SECRET_DIR, SECRET_DIR))
        return 1
    print("secret-scan: 比对了 %d 个真值, %s里没有" % (len(needles), scope))
    return 0 if gitleaks_ok else 1


def ensure_secret_hook(base):
    """docs/sdd 自己是一个 git 仓库时, 装 pre-commit hook 跑 secret-scan --staged."""
    try:
        top = _git(base, "rev-parse", "--show-toplevel").strip()
        hooks = _git(base, "rev-parse", "--git-path", "hooks").strip()
    except (subprocess.CalledProcessError, FileNotFoundError):
        return
    if os.path.realpath(top) != os.path.realpath(base):
        print("提示: %s 在项目仓库 %s 里, 不自动装 hook; 把 `sdd.py secret-scan --staged` 接进项目自己的 pre-commit" % (base, top))
        return
    hooks = hooks if os.path.isabs(hooks) else os.path.join(top, hooks)
    path = os.path.join(hooks, "pre-commit")
    if os.path.exists(path) and HOOK_MARKER not in (_read_small_text(path) or ""):
        print("提示: %s 已有别的 pre-commit, 没有覆盖; 自己把 `sdd.py secret-scan --staged` 加进去" % path)
        return
    os.makedirs(hooks, exist_ok=True)
    script = os.path.abspath(__file__)
    body = ("#!/bin/sh\n%s\n# sdd.py 不在这个路径了就重跑一次 sdd.py init.\n"
            "exec python3 '%s' --root \"$(git rev-parse --show-toplevel)\" secret-scan --staged\n" % (HOOK_MARKER, script))
    if (_read_small_text(path) or "") != body:
        with open(path, "w", encoding="utf-8") as f:
            f.write(body)
        os.chmod(path, 0o755)
        print("已装 pre-commit hook: %s" % path)


def cmd_init(args):
    base = os.path.abspath(args.root or os.path.join(os.getcwd(), "docs", "sdd"))
    for sub in ("req", "cr", "draft", "work", "release", os.path.join("release", "runbook")):
        os.makedirs(os.path.join(base, sub), exist_ok=True)
    ensure_secret_ignored(base)
    ensure_ignored(base, LOCK_DIR + "/")
    if load_team(base):
        # 团队模式: INDEX 是纯生成物, 入库只会让每个 PR 都冲突; 成员的上线文件进收件箱
        ensure_ignored(base, "INDEX.md")
        os.makedirs(os.path.join(base, INBOX), exist_ok=True)
        keep = os.path.join(base, INBOX, ".gitkeep")
        if not os.path.exists(keep):
            write(keep, "")
    ensure_secret_hook(base)
    write_index(base)
    print("完成. 目录:", base)


def cmd_next_id(args):
    root = need_root(args)
    print(next_id(root, args.kind, load_team(root, need_author=True)))


def check_slug(slug):
    if not SLUG_RE.match(slug):
        die("slug 必须是小写字母数字加短横线, 如 openfx-direct-payout, 得到: %r" % slug)


def cmd_new_req(args):
    root = need_root(args)
    check_slug(args.slug)
    for d in list_docs(root, "REQ"):
        if d["slug"] == args.slug:
            die("同 slug 的 REQ 已存在: %s. 改行为请走 /create-cr, 只是订正请直接改它." % d["file"])
    team = load_team(root, need_author=True)
    with id_lock(root):
        rid = next_id(root, "REQ", team)
        path = os.path.join(root, "req", "%s-%s.md" % (rid, args.slug))
        write(path, fill("req.md", {"ID": rid, "SLUG": args.slug, "DATE": today(),
                                     "TITLE": args.title or args.slug}))
    draft_dir = os.path.join(root, "draft", args.slug)
    os.makedirs(draft_dir, exist_ok=True)
    print("已建 REQ:", path)
    print("侦察记录放:", draft_dir)
    write_index(root)


def cmd_new_cr(args):
    root = need_root(args)
    check_slug(args.slug)
    team = load_team(root, need_author=True)
    tmpl = "cr-new.md" if args.new else "cr.md"
    with id_lock(root):
        cid = next_id(root, "CR", team)
        path = os.path.join(root, "cr", "%s-%s.md" % (cid, args.slug))
        write(path, fill(tmpl, {"ID": cid, "SLUG": args.slug, "DATE": today(),
                                 "TITLE": args.title or args.slug}))
    target = os.path.join(root, "work", "%s-%s" % (cid, args.slug))
    old = os.path.join(root, "draft", args.slug)
    if os.path.isdir(old):
        if os.path.exists(target):
            # 合并: 把旧目录内容搬过去
            for fn in os.listdir(old):
                shutil.move(os.path.join(old, fn), os.path.join(target, fn))
            os.rmdir(old)
        else:
            os.rename(old, target)
        print("草稿已升格为工作目录:", target)
    os.makedirs(os.path.join(target, "reviews"), exist_ok=True)
    print("已建 CR (%s):" % ("新增业务立项" if args.new else "变更"), path)
    print("工作目录:", target)
    write_index(root)


def cmd_new_draft(args):
    root = need_root(args)
    key = args.key
    if CR_REF_RE.fullmatch(key):
        d = cr_dir(root, key)
        if not d:
            die("找不到 %s 的工作目录 (work/%s-*)" % (key, key))
    else:
        check_slug(key)
        d = None
        wk = os.path.join(root, "work")
        if os.path.isdir(wk):
            # 这个 slug 已经立了 CR: 草稿直接进工作目录, 不再落 draft/
            for fn in os.listdir(wk):
                if re.match(r"^CR-%s-%s$" % (DOC_ID, re.escape(key)), fn):
                    d = os.path.join(wk, fn)
        d = d or os.path.join(root, "draft", key)
    topic = re.sub(r"[^a-z0-9-]+", "-", args.topic.lower()).strip("-") or "draft"
    path = os.path.join(d, "%s-%s.md" % (today(), topic))
    if os.path.exists(path):
        die("已存在: %s" % path)
    write(path, fill("draft.md", {"DATE": today(), "TOPIC": args.topic, "KEY": key}))
    print("已建草稿:", path)


# 项目自己的 PR 模板. 只列确定的路径 -- CLAUDE.md / AGENTS.md 里用自然语言指的那种,
# 脚本认不出来, 由 skill 让 agent 去看 (见 implement-cr 段 B).
PR_TEMPLATE_PATHS = (
    os.path.join(".github", "pull_request_template.md"),
    os.path.join(".github", "PULL_REQUEST_TEMPLATE.md"),
    os.path.join("docs", "pull_request_template.md"),
    "pull_request_template.md",
)
PR_TEMPLATE_GLOBS = (
    os.path.join(".github", "PULL_REQUEST_TEMPLATE", "*.md"),
    os.path.join("docs", "**", "pr-template*.md"),
    os.path.join("docs", "**", "pull-request*.md"),
)
# 没有模板的仓库用这个兜底: 就是 ship-pr 那张 ops 表的六行
FALLBACK_RELEASE = """## 上线事实

<!-- 本仓库没有 PR 模板, 这是通用清单. 项目有自己的模板时, 这份文件就是那个模板的副本. -->

- **环境变量**: 名字, 有没有默认值, 不设会怎样, 生产值
- **迁移**: 版本号, 做了什么, 锁不锁表, 上一版 binary 能不能跑新 schema, down 能不能真回滚
- **回填 / 手工 SQL**: 什么时候跑, 幂等吗, 跑第二遍会怎样
- **新依赖 / 外部服务**: 要开通什么, 哪些凭据, 哪些网络访问
- **开关**: 部署时开还是关, 谁来翻, 怎么回退
- **顺序**: 上面几项之间的先后

## 验证

<!-- 跑过的命令与它最后一行输出. 没跑的写 "未跑: <原因>". -->
"""


def find_pr_template(repo_root):
    """项目自己的 PR 模板路径; 没有返回 None."""
    for rel_path in PR_TEMPLATE_PATHS:
        cand = os.path.join(repo_root, rel_path)
        if os.path.isfile(cand):
            return cand
    for pat in PR_TEMPLATE_GLOBS:
        hits = sorted(glob.glob(os.path.join(repo_root, pat), recursive=True))
        if hits:
            return hits[0]
    return None


# ---------- 上线批次 ----------

# release/ 下不是批次的子目录: runbook/ 是逐环境的上线手册与记录 (/runbook), step-by-step/ 是它的旧名
RELEASE_RESERVED = ("runbook", "step-by-step")
BATCH_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


def bad_batch(batch):
    """批次名不能当目录名用时返回原因, 能用返回 None."""
    if not BATCH_RE.match(batch):
        return "批次名只能是字母数字与 . _ - (例 sprint7, v1.5.0), 得到 %r" % batch
    if batch in RELEASE_RESERVED:
        return "%r 是 release/ 下的保留目录, 不能当批次名" % batch
    return None


def need_batch(root, cr, doing):
    """上线文件要建在 release/<批次>/ 下; CR 没填 `release:` 就拒绝, 不落到顶层.

    批次由人定 (PR 开到哪个分支), 脚本猜不了: 落到顶层的文件发布时会被漏掉 -- 读发布清单的人
    只看那一批的目录.
    """
    batch = parse_cr(cr["path"])["release"]
    if not batch:
        die("%s 还没定上线批次, 不%s.\n"
            "  先问用户这个 CR 放哪一批: PR 开到 testing (或项目默认集成分支) 建议当前批次, 开到 sprintN\n"
            "  分支建议那一批. 定了写进 %s 的 frontmatter `release: <批次>` (例 release: sprint7) 再跑.\n"
            "  一个 CR 只属于一个批次; 要拆就拆成两个 CR."
            % (cr["id"], doing, os.path.relpath(cr["path"], root)))
    why = bad_batch(batch)
    if why:
        die("%s: frontmatter `release`: %s" % (cr["id"], why))
    return batch


def release_batches(root):
    """release/ 下的批次目录名, 排序."""
    d = os.path.join(root, "release")
    if not os.path.isdir(d):
        return []
    return sorted(fn for fn in os.listdir(d) if os.path.isdir(os.path.join(d, fn))
                  and fn not in RELEASE_RESERVED and not fn.startswith("."))


def release_files(root, cr_id):
    """这个 CR 在 release/ 下的全部文件: [(批次, 相对 sdd 根的路径)]; 批次 "" 是旧的顶层位置 (只读兼容).

    认文件名前缀 `CR-NNN-` 或 `CR-NNN.` -- 核查 SQL 常写成 CR-066.go-live-checks.sql.
    """
    d = os.path.join(root, "release")
    out = []
    for batch in [""] + release_batches(root):
        bd = os.path.join(d, batch)
        if not os.path.isdir(bd):
            continue
        for fn in sorted(os.listdir(bd)):
            if fn.startswith((cr_id + "-", cr_id + ".")) and os.path.isfile(os.path.join(bd, fn)):
                out.append((batch, os.path.relpath(os.path.join(bd, fn), root)))
    return out


def release_path(root, cr, batch):
    """上线产物住 docs/sdd/release/<批次>/, 不住 CR 的工作目录.

    工作目录在提炼之后整个删掉, 而上线事实要活到上线做完 -- 十六项发布核查、迁移的
    上一版兼容判断、跑过的命令与输出, 这些在 PR 合并之后仍然是唯一一份记录. 放在
    work/ 下就只能靠 prune 的 --keep 记得留它, 记不住就跟着草稿一起没了.
    按批次分目录: 发布时读的是那一批的目录, 落在别处的文件会被漏掉.
    """
    return os.path.join(root, "release", batch, "%s-%s.md" % (cr["id"], cr["slug"]))


def write_release(root, cr, batch, dest=None):
    """release: 项目有 PR 模板就整份复制过来 -- 骨架即模板, 实施时只往里填事实.

    不覆盖已有的: 那里面是一路攒下来的事实. 别处 (旧的顶层位置 / 别的批次) 已有同名文件时
    也不新建, 返回那一份让调用方提示迁移 -- 两份并存必漂移.
    """
    cr_id = cr["id"]
    path = dest or release_path(root, cr, batch)
    if os.path.exists(path):
        return path, "existing"
    fn = os.path.basename(path)
    for b, relp in ([] if dest else release_files(root, cr_id)):
        if os.path.basename(relp) == fn:
            return os.path.join(root, relp), "elsewhere"
    os.makedirs(os.path.dirname(path), exist_ok=True)
    repo_root = os.path.dirname(os.path.dirname(root))
    tmpl = find_pr_template(repo_root)
    if not tmpl:
        write(path, "<!-- %s 的上线事实, 实施当中逐条用中文记, 开 PR 时翻成英文贴进正文. -->\n\n%s"
                    % (cr_id, FALLBACK_RELEASE))
        return path, None
    rel_tmpl = os.path.relpath(tmpl, repo_root)
    head = ("<!-- %s 的上线事实. 复制自 %s (%s): 照它的节用中文填, 开 PR 时翻成英文整份贴进正文.\n"
            "     节标题 / 表头 / 检查项题头保留模板原文, 命令输出与标识符逐字不动; PR 正文是英文, 这里是中文的事实来源.\n"
            "     贴之前把 HTML 注释和没替换的占位符删干净 -- 模板自己也这么要求.\n"
            "     模板可能已经更新, 开 PR 前对一眼源文件. -->\n\n"
            % (cr_id, rel_tmpl, today()))
    write(path, head + read(tmpl))
    return path, rel_tmpl


def cmd_new_spec(args):
    root = need_root(args)
    cr = find_cr(root, args.cr)
    if not cr:
        die("没有这个 CR: %s" % args.cr)
    team = load_team(root)
    to_inbox = bool(team) and not team["is_owner"]
    # 团队模式下不是上线负责人: 上线文件进入库的收件箱, 不要求先定批次 (批次由负责人定)
    batch = None if to_inbox else need_batch(root, cr, "建 spec 与上线产物")
    d = cr_dir(root, args.cr)
    if not d:
        d = os.path.join(root, "work", "%s-%s" % (cr["id"], cr["slug"]))
        os.makedirs(os.path.join(d, "reviews"), exist_ok=True)
    path = os.path.join(d, "spec.md")
    if os.path.exists(path) and not args.force:
        die("spec 已存在: %s (加 --force 覆盖)" % path)
    write(path, fill("spec.md", {"CR": cr["id"], "SLUG": cr["slug"], "DATE": today(),
                                  "BASE": git_head(os.path.dirname(os.path.dirname(root))),
                                  "TITLE": h1(read(cr["path"])) or cr["slug"]}))
    print("已建 spec:", path)
    dest = os.path.join(root, INBOX, "%s-%s.md" % (cr["id"], cr["slug"])) if to_inbox else None
    rpath, src = write_release(root, cr, batch, dest)
    if to_inbox:
        print("团队模式: 上线文件建在收件箱 %s/ (入库, 只写变量名不写生产值), 由上线负责人 %s 并入"
              % (INBOX, team["release_owner"] or "(未配置)"))
    if src == "existing":
        print("release 已存在, 未动:", rpath)
    elif src == "elsewhere":
        print("release 已在别处, 未新建: %s\n  应在 release/%s/ 下 (CR 的 release 字段), 请挪过去并同步引用"
              % (os.path.relpath(rpath, root), batch))
    elif src:
        print("已建 release (上线事实): %s  <- 整份复制自 %s" % (rpath, src))
    else:
        print("已建 release (上线事实): %s  (本仓库没有 PR 模板, 用了通用清单)" % rpath)


def cmd_new_seed(args):
    root = need_root(args)
    cr = find_cr(root, args.cr)
    if not cr:
        die("没有这个 CR: %s" % args.cr)
    name = re.sub(r"[^a-z0-9-]+", "-", (args.name or "").lower()).strip("-")
    if args.name and not name:
        die("名字 %r 里没有可用的 ascii 字母或数字, 文件名会退回默认的那一个. "
            "换一个拉丁字母的短名 (backfill, fix-status), 中文写进文件头的说明" % args.name)
    team = load_team(root)
    to_inbox = bool(team) and not team["is_owner"]
    if to_inbox:
        batch = INBOX
        path = os.path.join(root, INBOX, "%s-%s.seed%s.sql" % (cr["id"], cr["slug"], "-" + name if name else ""))
    else:
        batch = need_batch(root, cr, "建手工 SQL")
        path = seed_path(root, cr, batch, name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if os.path.exists(path):
        die("已存在: %s" % path)
    write(path, fill("seed.sql", {"CR": cr["id"], "NAME": args.name or "回填 / 修复"}))
    print("已建手工 SQL:", path)
    if to_inbox:
        print("  团队模式: 放在收件箱 %s/ 下, 由上线负责人并入他本机的 release/<批次>/" % INBOX)
    print("  与上线产物并排放在 %s/ 下: 跑它的人和读发布说明的是同一个人, 而 work/ 在" % (batch if to_inbox else "release/" + batch))
    print("  提炼之后整个删掉 -- 这段 SQL 要活到它真的在每个环境跑过为止.")
    print("  这里只放跑完即弃的那类. 参考数据进迁移, 环境配置进项目的 seed 脚本 (归宿四类见 conventions).")


def cmd_new_review(args):
    root = need_root(args)
    cr = find_cr(root, args.cr)
    if not cr:
        die("没有这个 CR: %s" % args.cr)
    d = cr_dir(root, args.cr)
    if not d:
        die("找不到 %s 的工作目录, 先 new-spec 或 new-draft 建一个" % args.cr)
    path = os.path.join(d, "reviews", STAGE_FILE[args.stage])
    if os.path.exists(path) and not args.force:
        die("review 已存在: %s (加 --force 覆盖; 复审请在原文件追加复核列)" % path)
    write(path, fill("review.md", {"CR": cr["id"], "STAGE": args.stage, "DATE": today(),
                                    "PREFIX": STAGE_PREFIX[args.stage],
                                    "BASE": git_head(os.path.dirname(os.path.dirname(root))),
                                    "REVIEWER": args.reviewer or "(填审查者 / 模型)"}))
    print("已建 review:", path)


def cmd_new_runbook(args):
    root = need_root(args)
    if not BATCH_RE.match(args.env):
        die("环境名只能是字母数字与 . _ - (用项目里的名字, 例 ibnk-test, sandbox, prod), 得到 %r" % args.env)
    why = bad_batch(args.batch)
    if why:
        die(why)
    src = os.path.join(root, "release", args.batch)
    if not os.path.isdir(src):
        die("release/%s/ 不存在, 没有可写进手册的上线文件 -- 批次名对吗? 已有批次: %s"
            % (args.batch, ", ".join(release_batches(root)) or "(无)"))
    if load_team(root) and not args.ignore_inbox:
        pend = pending_inbox(root, args.batch)
        if pend:
            die("收件箱里这一批还有没并完的上线文件, 并完再写手册 (免得漏掉成员后补的迁移 / SQL):\n  "
                + "\n  ".join("%s  %s" % (st, fn) for fn, st in pend)
                + "\n  逐个 sdd.py release-import <CR>; 确认不要的加 --ignore-inbox")
    d = os.path.join(root, "release", "runbook", args.env, args.batch)
    for sub in ("sql", "scripts"):
        os.makedirs(os.path.join(d, sub), exist_ok=True)
    for name in ("runbook.md", "log.md"):
        path = os.path.join(d, name)
        if os.path.exists(path):
            print("已存在, 未动:", os.path.relpath(path, root))
        else:
            write(path, fill(name, {"ENV": args.env, "BATCH": args.batch, "DATE": today()}))
            print("已建:", os.path.relpath(path, root))
    files = sorted(fn for fn in os.listdir(src) if os.path.isfile(os.path.join(src, fn)))
    print("release/%s/ 下 %d 个上线文件 (手册的来源, 逐份读):" % (args.batch, len(files)))
    for fn in files:
        print("  ", fn)


# ---------- 团队模式的子命令 ----------

def cmd_whoami(args):
    root = need_root(args)
    team = load_team(root)
    if not team:
        print("个人模式 (没有 %s). 编号照旧: 本机最大号 + 1." % os.path.join(root, TEAM_FILE))
        return
    print("团队模式: %s" % team["path"])
    print("  我: %s%s" % (team["author"] or "(没配: git config --global sdd.author <名字>)",
                         "" if not team["author"] or team["author"] in team["authors"] else "  (不在名册里!)"))
    print("  名册: %s" % ", ".join(team["authors"]))
    print("  上线负责人: %s%s" % (team["release_owner"] or "(没配)", "  (就是我)" if team["is_owner"] else ""))
    print("  切换日期: %s" % (team["since"] or "(没配)"))


def _req_or_die(root, rid):
    req = find_req(root, rid)
    if not req:
        die("没有这个 REQ: %s" % rid)
    return req


def cmd_next_item(args):
    """REQ 里下一个可用的条目号. 看本机 REQ, 远端分支上的同一份 REQ, 以及挂这份 REQ 的在途 CR
    (本机加远端分支) -- 在途 CR 的变更表里已经写了新增号, 只是还没落实进 REQ."""
    root = need_root(args)
    team = load_team(root, need_author=True)
    req = _req_or_die(root, args.req)
    kind = args.kind
    who = team["author"] if team else ""
    pat = re.compile(r"\b%s-%s(\d+)\b" % (kind, re.escape(who) + "-" if who else ""))
    texts = [read(req["path"])]
    for ref, rel in remote_files(root, "req"):
        if os.path.basename(rel) == req["file"]:
            texts.append(remote_text(root, ref, rel) or "")
    for cid, src, info in all_crs_with_remote(root):
        if args.req in info["affects"]:
            texts.append(info["text"])
    nums = [int(n) for t in texts for n in pat.findall(t)]
    start = (max(nums) + 1) if nums else 1
    print(" ".join("%s-%s%d" % (kind, who + "-" if who else "", n) for n in range(start, start + args.count)))


def cmd_pin(args):
    root = need_root(args)
    cr = find_cr(root, args.cr)
    if not cr:
        die("没有这个 CR: %s" % args.cr)
    info = parse_cr(cr["path"])
    existing, new = cr_items(root, info)
    rows = []
    for rid, it in existing:
        rows.append("%s %s %s" % (rid, it, fingerprint(item_block(read(find_req(root, rid)["path"]), it))))
    write(cr["path"], set_fm_list(read(cr["path"]), "baseline", rows))
    print("%s: 记下 %d 条条目的原文指纹 (头部 baseline)" % (cr["id"], len(rows)))
    for r in rows:
        print("  ", r)
    if new:
        print("  新增条目不记 (还没有原文): %s" % ", ".join("%s %s" % x for x in new))
    ov = overlaps(root, cr["id"], info)
    if ov:
        print("注意: 这些在途 CR 也挂了同样的条目, 先和对方对齐:")
        for cid, src, items in ov:
            print("  %s (%s): %s" % (cid, src, ", ".join(items)))


def drift_lines(root, info):
    out = []
    for rid, it, old, now, note in baseline_drift(root, info):
        req = find_req(root, rid)
        who, only_self = who_changed(root, req["path"], it, info["created"], info.get("id")) if req else ("", False)
        if only_self:
            continue  # 本 CR 自己落实时改的, 不是别人的改动
        out.append("%s %s %s (指纹 %s -> %s); 改动来自: %s" % (rid, it, note, old, now or "-", who))
    return out


def cmd_check(args):
    root = need_root(args)
    cr = find_cr(root, args.cr)
    if not cr:
        die("没有这个 CR: %s" % args.cr)
    info = parse_cr(cr["path"])
    if not parse_baseline(info):
        print("%s 没有 baseline (头部没记原文指纹), 无从比对. 先跑: sdd.py pin %s" % (cr["id"], cr["id"]))
        sys.exit(1 if args.strict else 0)
    lines = drift_lines(root, info)
    if not lines:
        print("%s: %d 条受影响条目的原文与立 CR 时一致" % (cr["id"], len(parse_baseline(info))))
        return
    print("%s: %d 条条目在立 CR 之后被改过:" % (cr["id"], len(lines)))
    for l in lines:
        print("  " + l)
    print("按 REQ 的新原文核对本 CR 变更表的 \"现行\" / \"变更后\", 改完再 sdd.py pin %s." % cr["id"])
    print("改动若改变了本 CR 的结论, 先回到用户.")
    if args.strict:
        sys.exit(1)


def cmd_overlaps(args):
    root = need_root(args)
    cr = find_cr(root, args.cr)
    if not cr:
        die("没有这个 CR: %s" % args.cr)
    ov = overlaps(root, cr["id"], parse_cr(cr["path"]))
    if not ov:
        print("%s: 没有别的在途 CR 挂同样的条目" % cr["id"])
        return
    for cid, src, items in ov:
        print("%s (%s): %s" % (cid, src, ", ".join(items)))


# ---------- 上线文档收件箱 ----------
# 团队模式下, 上线负责人 (release_owner) 的 release/ 只在他本机; 其他成员的上线事实与手工 SQL
# 写进入库的 release-inbox/ (不分批次), 由负责人 release-import 并入本机 release/<批次>/.
# 并入的记录 (原样副本) 只存在负责人本机的 release/<批次>/.imported/ 里, 收件箱文件不动.

IMPORTED = ".imported"


def inbox_files(root):
    """[(文件名, CR dict 或 None)]."""
    d = os.path.join(root, INBOX)
    if not os.path.isdir(d):
        return []
    crs = list_docs(root, "CR")
    out = []
    for fn in sorted(os.listdir(d)):
        if fn.startswith(".") or not os.path.isfile(os.path.join(d, fn)):
            continue
        owner = next((c for c in crs if fn.startswith((c["id"] + "-", c["id"] + "."))), None)
        out.append((fn, owner))
    return out


def inbox_state(root, fn, batch):
    """未并入 / 已并入 / 并入后又改了."""
    if not batch:
        return "未并入"
    pristine = os.path.join(root, "release", batch, IMPORTED, fn)
    if not os.path.isfile(pristine):
        return "未并入"
    return "已并入" if read(pristine) == read(os.path.join(root, INBOX, fn)) else "并入后又改了"


def pending_inbox(root, batch):
    """这一批里还没并完的收件箱文件: [(文件名, 状态)]."""
    out = []
    for fn, cr in inbox_files(root):
        if cr and parse_cr(cr["path"])["release"] == batch:
            st = inbox_state(root, fn, batch)
            if st != "已并入":
                out.append((fn, st))
    return out


def cmd_release_inbox(args):
    root = need_root(args)
    files = inbox_files(root)
    if args.clean:
        removed = 0
        for fn, cr in files:
            if cr and parse_cr(cr["path"])["release"] == args.clean and inbox_state(root, fn, args.clean) == "已并入":
                os.remove(os.path.join(root, INBOX, fn))
                print("已删:", os.path.join(INBOX, fn))
                removed += 1
        print("清掉 %d 份 (%s 已并入且没再改过的); 删除随下次提交推上去, 历史在 git 里" % (removed, args.clean))
        return
    if not files:
        print("%s/ 是空的" % INBOX)
        return
    for fn, cr in files:
        batch = parse_cr(cr["path"])["release"] if cr else ""
        if args.batch and batch != args.batch:
            continue
        st = inbox_state(root, fn, batch) if cr else "找不到对应的 CR"
        print("  %-12s %-10s %s" % (st, batch or "(批次未定)", fn))


def _diff(a, b, name_a, name_b):
    import difflib
    return "".join(difflib.unified_diff(a.splitlines(True), b.splitlines(True), name_a, name_b))


def cmd_release_import(args):
    root = need_root(args)
    team = load_team(root, need_author=True)
    if not team:
        die("个人模式没有收件箱")
    if not team["is_owner"]:
        die("只有上线负责人 (%s) 并入; 你是 %s" % (team["release_owner"] or "未配置", team["author"]))
    cr = find_cr(root, args.cr)
    if not cr:
        die("没有这个 CR: %s" % args.cr)
    mine = [fn for fn, c in inbox_files(root) if c and c["id"] == cr["id"]]
    if not mine:
        die("%s/ 里没有 %s 的文件" % (INBOX, cr["id"]))
    batch = need_batch(root, cr, "并入上线文件")
    bdir = os.path.join(root, "release", batch)
    need_merge = []
    for fn in mine:
        src_text = read(os.path.join(root, INBOX, fn))
        dest = os.path.join(bdir, fn)
        pristine = os.path.join(bdir, IMPORTED, fn)
        if not os.path.exists(dest):
            mark = "-- " if fn.endswith(".sql") else "<!-- "
            tail = "" if fn.endswith(".sql") else " -->"
            write(dest, "%s并入自 %s/%s (%s, 指纹 %s); 之后对方再改, 用 release-import 看差异%s\n%s"
                  % (mark, INBOX, fn, today(), fingerprint(src_text), tail, src_text))
            write(pristine, src_text)
            print("已并入: %s -> release/%s/%s" % (fn, batch, fn))
            continue
        old = read(pristine) if os.path.isfile(pristine) else ""
        if old == src_text:
            print("已是最新: %s" % fn)
            continue
        if args.merged:
            write(pristine, src_text)
            print("已记为合完: %s (原样副本更新到收件箱当前版本)" % fn)
            continue
        need_merge.append(fn)
        print("== %s: 收件箱在上次并入之后又改了%s. 差异 (上次并入 -> 现在):"
              % (fn, "" if old else " (本机这份不是并入来的, 对比的是空)"))
        print(_diff(old, src_text, "上次并入/" + fn, INBOX + "/" + fn))
    if need_merge:
        print("本机 release/%s/ 下的这几份没有覆盖 (里面可能已有生产取值与执行记录). 把上面的差异合进去后跑:" % batch)
        print("  sdd.py release-import %s --merged" % cr["id"])
        sys.exit(1)


# ---------- status ----------

# 手工 SQL: 工作目录下的 *.sql. "跑过了" 认的是文件头 `env=` 后面真写了东西 --
# 与落点填 hash 同一条道理, 自述不算, 环境 + 行数才算证据.
SEED_DONE_RE = re.compile(r"env=\S")


def seed_path(root, cr, batch, name=""):
    """手工 SQL 与上线产物并排: release/<批次>/CR-NNN-<slug>.seed[-<名字>].sql."""
    stem = "%s-%s.seed" % (cr["id"], cr["slug"])
    return os.path.join(root, "release", batch, "%s%s.sql" % (stem, "-" + name if name else ""))


def seed_files(root, cr):
    """[(相对 sdd 根的路径, 是否已执行)], 按批次再按名字排序. 旧的顶层位置也读 (只读兼容)."""
    prefix = "%s-%s.seed" % (cr["id"], cr["slug"])
    out = []
    for _, relp in release_files(root, cr["id"]):
        fn = os.path.basename(relp)
        if fn.startswith(prefix) and fn.endswith(".sql"):
            out.append((relp, bool(SEED_DONE_RE.search(read(os.path.join(root, relp))))))
    return out


def cr_state(root, cr):
    """收集一个 CR 的全部状态, 供 status / index 用."""
    info = parse_cr(cr["path"])
    d = cr_dir(root, cr["id"])
    st = {"cr": cr, "status": info["status"], "dir": d, "spec": None, "reviews": {},
          "parallel": None, "reviewers": [], "seeds": []}
    st["seeds"] = seed_files(root, cr)
    st["release_files"] = release_files(root, cr["id"])
    if d:
        pf = os.path.join(d, ".parallel")
        if os.path.isfile(pf):
            st["parallel"] = read(pf).strip().lower() == "yes"
        rf = os.path.join(d, ".reviewers")
        if os.path.isfile(rf):
            # review 阵容, 一行一个 <工具>:<模型>:<思考等级>; # 之后是注释
            st["reviewers"] = [ln.split("#", 1)[0].strip() for ln in read(rf).splitlines()
                               if ln.split("#", 1)[0].strip()]
        sp = os.path.join(d, "spec.md")
        if os.path.isfile(sp):
            st["spec"] = spec_steps(sp)
        for stage in STAGES:
            rp = os.path.join(d, "reviews", STAGE_FILE[stage])
            if os.path.isfile(rp):
                rv = parse_review(rp)
                st["reviews"][stage] = {"status": rv["status"], "verdict": rv["verdict"],
                                        "open": review_findings_open(rv), "path": rp,
                                        "distilled": distilled(rv["distill"])}
    return st


def next_step(st):
    """返回 (动作, 说明). 这是 OpenSpec `status`/`instructions` 的对应物: 由状态推下一步."""
    cid = st["cr"]["id"]
    if st["status"] == "fixed":
        rv = st["reviews"]
        if rv and any(not r["distilled"] for r in rv.values()):
            return "/review-cr %s distill" % cid, "CR 已 fixed; %d 份 review 待提炼进错题本后删除" % sum(1 for r in rv.values() if not r["distilled"])
        if rv:
            return "sdd.py prune %s --dry-run" % cid, "review 都已提炼; 先看清单, 与用户确认哪些删再执行"
        return "完成", "CR 已 fixed, 工作目录已清理. 如需再改行为, 另立 CR."
    if st["status"] == "rejected":
        return "完成", "CR 已 rejected."
    rv = st["reviews"]
    # 任一 review 有未处置发现 -> 先处理
    for stage in STAGES:
        r = rv.get(stage)
        if r and r["status"] in ("to fix", "fixing"):
            if r["open"]:
                return "/implement-cr %s" % cid, "处理 %s review 的 %d 条未处置发现 (%s)" % (
                    stage, len(r["open"]), ", ".join(r["open"][:6]))
            return "/review-cr %s %s" % (cid, stage), "%s review 的发现都已处置, 待复核后置 fixed" % stage
    if "docs" not in rv:
        return "/review-cr %s docs" % cid, "CR 与 REQ delta 还没审过"
    if st["spec"] is None:
        return "/spec %s" % cid, "写实施 spec (先侦察, 每条结论带 file:line)"
    if "spec" not in rv:
        return "/review-cr %s spec" % cid, "实施 spec 还没审过"
    total, pending = st["spec"]
    if total == 0:
        return "/spec %s" % cid, "spec §4 分步表为空或格式不对 (需要 `| 步 | 内容 | 合并即生效? | 落点 |`)"
    if pending:
        return "/implement-cr %s" % cid, "实施: %d/%d 步待办 (整段做完提交一次, 落点列各行填同一个 hash)" % (pending, total)
    if "impl" not in rv:
        return "/review-cr %s impl" % cid, "全部步骤已落地, 实现还没审过"
    return "/implement-cr %s" % cid, "落实: 更新 REQ 正文与变更记录, CR 置 fixed, 重生成 INDEX"


def _dw(s):
    """终端显示宽度: CJK 占 2 列. 关卡名中英混排, 不算宽度对不齐."""
    return sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in s)


def _pad(s, n):
    return s + " " * max(0, n - _dw(s))


def _gate_review(rv, stage):
    """一个 review 关: (过没过, 证据). 证据从文件读, 不是自述."""
    r = rv.get(stage)
    if not r:
        return False, ""
    f = STAGE_FILE[stage]
    if r["status"] == "fixed":
        return True, "%s [fixed]" % f
    if r["open"]:
        return False, "%s [%s] %d 条未处置 (%s)" % (
            f, r["status"], len(r["open"]), ", ".join(r["open"][:4]))
    return False, "%s [%s] 发现已处置, 待复核" % (f, r["status"])


def checklist(st):
    """把 next_step 的状态机摊平成关卡表: [(序号, 名, 态, 证据)], 态为 done/cur/todo.

    每关的证据都是从文件里读出来的 (文件在不在, frontmatter 的 status, 表格里填没填
    提交 hash), 没有一项靠 agent 自述 -- 与 "落点填提交 hash 不填勾" 同一条约定.
    当前关 = 第一个没过的关, 所以它与 next_step 的判断必然一致.
    """
    rv = st["reviews"]
    rows = [("立项", True, "%s [%s]" % (st["cr"]["id"], st["status"]), "")]

    rows.append(("docs审",) + _gate_review(rv, "docs") + ("审 CR 与 REQ delta",))

    if st["spec"] is None:
        rows.append(("spec", False, "", "写实施 spec (先侦察, 结论带 file:line)"))
    elif st["spec"][0] == 0:
        rows.append(("spec", False, "spec.md §4 分步表为空或格式不对", ""))
    else:
        rows.append(("spec", True, "spec.md %d 步" % st["spec"][0], ""))

    rows.append(("spec审",) + _gate_review(rv, "spec") + ("审实施计划",))

    if st["spec"] is None or st["spec"][0] == 0:
        rows.append(("实施", False, "", "TDD 分步实施, 整段一个提交"))
    else:
        total, pending = st["spec"]
        rows.append(("实施", pending == 0, "%d/%d 步已提交%s" % (
            total - pending, total, ", %d 步待办" % pending if pending else ""), ""))

    rows.append(("impl审",) + _gate_review(rv, "impl") + ("审代码",))

    fixed = st["status"] == "fixed"
    # 只报 CR 自己的状态: REQ 有没有真的置 implemented 由 validate 查 (它读得到 REQ),
    # 这里说 "REQ 已置 implemented" 就成了没验证过的自述.
    rows.append(("落实", fixed, "CR [fixed]" if fixed else "", "REQ→implemented, CR→fixed"))

    undistilled = [s for s in STAGES if s in rv and not rv[s]["distilled"]]
    if not fixed:
        rows.append(("提炼", False, "", "提炼进 lessons.md, 清工作目录"))
    elif undistilled:
        rows.append(("提炼", False, "%d 份 review 待提炼进 lessons.md" % len(undistilled), ""))
    else:
        rows.append(("提炼", True, "已提炼, 工作目录可清 (prune)" if rv else "无 review 文件", ""))

    out, seen_cur = [], False
    for i, (name, ok, ev, hint) in enumerate(rows, 1):
        if ok:
            state = "done"
        elif not seen_cur:
            state, seen_cur = "cur", True
        else:
            state = "todo"
        # 有证据就报证据, 没有才说这关要干什么 -- 与它排在当前关前后无关.
        # 跳步跑出来的 CR (docs 审没过就实施完了) 全靠这条: 那几关虽然标 todo,
        # review 文件却已经在了, 用 hint 盖掉真实状态等于把跳步藏起来.
        out.append((i, name, state, ev or hint))
    return out


MARK = {"done": "✓", "cur": "→", "todo": "·"}


def fmt_checklist(st):
    """关卡表渲染成几行. rejected 的 CR 链条已中断, 调用方不该走到这里."""
    rows = checklist(st)
    done = sum(1 for _, _, s, _ in rows if s == "done")
    out = ["  进度: %d/%d" % (done, len(rows))]
    for i, name, state, ev in rows:
        # todo 项多缩进两格: 还没轮到它, 视觉上退到后面
        indent = "      " if state == "todo" else "    "
        out.append(("%s%s %d %s %s" % (indent, MARK[state], i, _pad(name, 7), ev)).rstrip())
    return out


def fmt_reviews(st):
    parts = []
    for stage in STAGES:
        r = st["reviews"].get(stage)
        if not r:
            parts.append("%s:-" % stage)
        else:
            parts.append("%s:%s%s" % (stage, r["status"], "(%d开)" % len(r["open"]) if r["open"] else ""))
    return " ".join(parts)


PROGRESS_FILE = "PROGRESS.md"
# 实施文档: 跟 spec 一起留 / 一起删 (--keep spec), 不算草稿
SPEC_FILES = ("spec.md",)


def render_cr_status(root, cr, st=None):
    """单个 CR 的状态文本. 打印的与 --write 落盘的是同一份, 不会各说一套."""
    st = st or cr_state(root, cr)
    info = parse_cr(cr["path"])
    out = ["%s %s  [%s]%s" % (cr["id"], info["title"], st["status"],
                              "  (立项 CR)" if info["kind"] == "charter" else ""),
           "  影响需求: " + (", ".join("%s(%s)" % (k, ",".join(sorted(v)) or "全文")
                                       for k, v in info["affects"].items()) or "(空!)"),
           "  工作目录: " + (st["dir"] or "(无)")]
    if st["parallel"] is not None:
        out.append("  review 策略: " + (
            "并行 (按车道派窗口, 阵容: %s)" % (", ".join(st["reviewers"]) or "crew 默认工具各用缺省")
            if st["parallel"] else "串行 (自审)"))
    if info["release"] or st["release_files"]:
        out.append("  上线批次: " + (info["release"] or "(未定, 先问用户放哪一批, 写进 CR 的 release 字段)"))
        stray = [p for b, p in st["release_files"] if b != info["release"]]
        if stray:
            out.append("    不在 release/%s/ 下 (请迁移): %s" % (info["release"] or "<批次>", ", ".join(stray)))
    if parse_baseline(info):
        drift = drift_lines(root, info)
        out.append("  条目原文: " + ("与立 CR 时一致 (%d 条)" % len(parse_baseline(info)) if not drift
                                     else "%d 条在立 CR 之后被改过 (sdd.py check %s; 落实前必须处理)" % (len(drift), cr["id"])))
        out += ["    " + l for l in drift]
    elif load_team(root) and info["affects"] and st["status"] not in ("fixed", "rejected"):
        out.append("  条目原文: 没有 baseline, 跑 sdd.py pin %s" % cr["id"])
    if st["seeds"]:
        # 上线要人手跑的那几段 SQL. 没跑完的是欠着的活, 得让翻 PROGRESS.md 的人一眼看见
        out.append("  手工 SQL: " + ", ".join(
            "%s (%s)" % (fn, "已执行" if done else "未执行") for fn, done in st["seeds"]))
    if st["status"] == "rejected":
        # 链条已中断, 摊平的关卡表会误导 (后面几关永远不会走)
        out.append("  spec: " + ("无" if st["spec"] is None else "%d 步, %d 待办" % st["spec"]))
        out.append("  reviews: " + fmt_reviews(st))
    else:
        out += fmt_checklist(st)
    act, why = next_step(st)
    out += ["  下一步: %s" % act, "    -- %s" % why]
    return "\n".join(out)


def write_progress(root, cr, st=None):
    """把进度表落进 CR 工作目录, 供人随时翻 (不必问 agent, 也不必自己跑脚本).

    生成物, 不是勾: 每次由 cr_state 重算覆写. prune 会清掉.
    """
    st = st or cr_state(root, cr)
    if not st["dir"]:
        return None
    path = os.path.join(st["dir"], PROGRESS_FILE)
    write(path, "# %s 进度\n\n由 `sdd.py status %s --write` 生成, 不要手工编辑 -- 每一关的状态都\n"
                "是脚本从文件读出来的 (review 的 frontmatter, spec §4 填了 hash 的步数), 手改只会骗自己.\n"
                "\n```\n%s\n```\n" % (cr["id"], cr["id"], render_cr_status(root, cr, st)))
    return path


def cmd_status(args):
    root = need_root(args)
    if args.cr:
        cr = find_cr(root, args.cr)
        if not cr:
            die("没有这个 CR: %s" % args.cr)
        st = cr_state(root, cr)
        print(render_cr_status(root, cr, st))
        if args.write:
            path = write_progress(root, cr, st)
            print("  已写: %s" % (os.path.relpath(path, root) if path else "(无工作目录, 未写)"))
        return
    reqs = list_docs(root, "REQ")
    crs = list_docs(root, "CR")
    print("REQ (%d):" % len(reqs))
    for d in reqs:
        p = parse_req(d["path"])
        print("  %s  %-14s %s" % (d["id"], "[%s]" % p["status"], p["title"]))
    print("CR (%d):" % len(crs))
    for d in crs:
        st = cr_state(root, d)
        act, _ = next_step(st)
        info = parse_cr(d["path"])
        print("  %s  %-10s %-9s %-40s reviews: %s  下一步: %s" % (
            d["id"], "[%s]" % st["status"], "(立项)" if info["kind"] == "charter" else "",
            info["title"][:40], fmt_reviews(st), act))


# ---------- validate ----------

def cmd_validate(args):
    root = need_root(args)
    errors, warns = [], []
    team = load_team(root)

    def rel(p):
        return os.path.relpath(p, root)

    # 同号文件: 下面按编号收进字典, 不先查就会静默只剩一个
    for kind in ("REQ", "CR"):
        by_id = {}
        for d in list_docs(root, kind):
            by_id.setdefault(d["id"], []).append(d["file"])
        for did, files in sorted(by_id.items()):
            if len(files) > 1:
                errors.append("%s 有 %d 个文件同号: %s -- 留一个, 其余改号 (连同正文自引用)" % (did, len(files), ", ".join(files)))
    reqs = {d["id"]: (d, parse_req(d["path"])) for d in list_docs(root, "REQ")}
    crs = {d["id"]: (d, parse_cr(d["path"])) for d in list_docs(root, "CR")}

    # REQ 内条目重号
    for rid, (d, p) in reqs.items():
        seen = {}
        for it, line in item_defs(p["text"]):
            seen.setdefault(it, []).append(line)
        for it, lines in sorted(seen.items(), key=lambda kv: id_sort_key(kv[0])):
            if len(lines) > 1:
                errors.append("%s: %s 定义了 %d 次 (第 %s 行) -- 后加的那条改用下一个空号" % (
                    rel(d["path"]), it, len(lines), ", ".join(map(str, lines))))
    # 错题本同号
    lp = lessons_path(root)
    if os.path.isfile(lp):
        cnt = {}
        for lid in LESSON_ROW_RE.findall(read(lp)):
            cnt[lid] = cnt.get(lid, 0) + 1
        for lid, n in sorted(cnt.items()):
            if n > 1:
                errors.append("lessons.md: %s 出现 %d 行" % (lid, n))

    if team:
        names = set(team["authors"])
        since = team["since"]
        for kind, docs in (("REQ", reqs), ("CR", crs)):
            for did, (d, p) in docs.items():
                created = str(p.get("created") or doc_meta(read(d["path"]), d["path"])[0].get("created") or "")
                if d["author"] and d["author"] not in names:
                    errors.append("%s: 编号里的名字 %s 不在名册 (%s)" % (rel(d["path"]), d["author"], team["path"]))
                if not d["author"] and since and created >= since:
                    errors.append("%s: 创建于 %s (团队模式自 %s 起), 却是不带名字的老格式编号" % (rel(d["path"]), created, since))
        for rid, (d, p) in reqs.items():
            for it, line in item_defs(p["text"]):
                parts = it.split("-")
                if len(parts) == 3 and parts[1] not in names:
                    errors.append("%s:%d: 条目 %s 的名字不在名册" % (rel(d["path"]), line, it))
        for cid, (d, p) in crs.items():
            if p["status"] in ("fixed", "rejected"):
                continue
            if p["affects"] and not p["baseline"] and (not since or (p["created"] or "") >= since):
                warns.append("%s: 没有 baseline (受影响条目的原文指纹); 跑 sdd.py pin %s" % (rel(d["path"]), cid))
            for line in drift_lines(root, p):
                warns.append("%s: 条目在立 CR 之后被改过: %s" % (rel(d["path"]), line))
        if team["is_owner"]:
            for fn, cr in inbox_files(root):
                if not cr:
                    warns.append("%s/%s: 找不到对应的 CR" % (INBOX, fn))
                    continue
                batch = parse_cr(cr["path"])["release"]
                st = inbox_state(root, fn, batch)
                if st != "已并入":
                    warns.append("%s/%s: %s%s -- sdd.py release-import %s" % (
                        INBOX, fn, st, "" if batch else " (批次未定)", cr["id"]))

    # 头字段与状态
    for rid, (d, p) in reqs.items():
        if p["id"] != rid:
            errors.append("%s: 头部编号 %r 与文件名不符" % (rel(d["path"]), p["id"]))
        if p["status"] not in REQ_STATUS:
            errors.append("%s: 状态 %r 不在 %s" % (rel(d["path"]), p["status"], REQ_STATUS))
        if p.get("legacy"):
            warns.append("%s: 头部还是旧的 | 字段 | 值 | 表, 应改成 frontmatter (--- 之间的 YAML)" % rel(d["path"]))
        if not p["summary"]:
            warns.append("%s: 头部缺 summary (INDEX 需要)" % rel(d["path"]))
        elif "一句话" in p["summary"]:
            warns.append("%s: summary 还是模板占位文字" % rel(d["path"]))
        # 每条 FR 至少一条 AC
        covered = set()
        for ac, src in p["acs"].items():
            covered |= src
            for s in src:
                if s.startswith("FR-") and s not in p["frs"]:
                    errors.append("%s: %s 引用了不存在的 %s" % (rel(d["path"]), ac, s))
                if s.startswith("BR-") and s not in p["brs"]:
                    errors.append("%s: %s 引用了不存在的 %s" % (rel(d["path"]), ac, s))
        for fr in sorted(p["frs"], key=id_sort_key):
            if fr not in covered and "已删除" not in p["text"].split("**%s**" % fr, 1)[-1][:80]:
                warns.append("%s: %s 没有任何 AC 标注它为来源" % (rel(d["path"]), fr))
        body = p["text"].split("## 变更记录", 1)[0]  # 变更记录里叙述 "移除了标注" 不算活标注
        if p["status"] == "implemented" and re.search(r"\(未实现[,，]\s*见 CR-\d+\)", body):
            errors.append("%s: implemented 但正文仍有 '(未实现, 见 CR-x)' 标注" % rel(d["path"]))
        if p["status"] == "implemented":
            oq = re.search(r"^## 10\. 开放问题\s*\n(.*?)(?=^## |\Z)", p["text"], re.M | re.S)
            if oq and re.search(r"^\s*[-*]\s+\S", oq.group(1), re.M):
                warns.append("%s: implemented 但第 10 节开放问题非空" % rel(d["path"]))

    for cid, (d, p) in crs.items():
        if p["id"] != cid:
            errors.append("%s: 头部编号 %r 与文件名不符" % (rel(d["path"]), p["id"]))
        if p["status"] not in CR_STATUS:
            errors.append("%s: 状态 %r 不在 %s" % (rel(d["path"]), p["status"], CR_STATUS))
        if p.get("legacy"):
            warns.append("%s: 头部还是旧的 | 字段 | 值 | 表, 应改成 frontmatter (--- 之间的 YAML)" % rel(d["path"]))
        if not p["summary"]:
            warns.append("%s: 头部缺 summary" % rel(d["path"]))
        elif "一句话" in p["summary"]:
            warns.append("%s: summary 还是模板占位文字" % rel(d["path"]))
        if p.get("kind") not in ("change", "charter"):
            warns.append("%s: kind 应是 change (变更) 或 charter (立项), 得到 %r" % (rel(d["path"]), p.get("kind")))
        if not p["affects"]:
            errors.append("%s: affects 为空 -- CR 必须挂在具体 REQ 上" % rel(d["path"]))
        for rid, items in p["affects"].items():
            if rid not in reqs:
                errors.append("%s: 影响需求引用了不存在的 %s" % (rel(d["path"]), rid))
                continue
            rq = reqs[rid][1]
            for it in items:
                pool = rq["frs"] if it.startswith("FR-") else rq["brs"] if it.startswith("BR-") else set(rq["acs"])
                if it not in pool and p["status"] != "fixed":
                    # 未落实前, 新增条目还不在 REQ 里, 只提示
                    if not re.search(r"%s\s*\(新增" % re.escape(it), p["text"]):
                        warns.append("%s: 引用 %s %s, REQ 里没有 (若是新增条目, 变更内容表里标 '(新增')" % (rel(d["path"]), rid, it))
                elif it not in pool and p["status"] == "fixed":
                    errors.append("%s: 已 fixed 但 %s %s 在 REQ 里不存在" % (rel(d["path"]), rid, it))
            if p["status"] == "fixed":
                if cid not in rq["log"]:
                    errors.append("%s: 已 fixed 但 %s 变更记录没有指回本 CR 的行" % (rel(d["path"]), rid))
                if rq["status"] not in ("implemented", "superseded", "retired"):
                    errors.append("%s: 已 fixed 但 %s 状态是 %s" % (rel(d["path"]), rid, rq["status"]))
        # 上线批次: 文件该在 release/<批次>/ 下, 批次由 frontmatter 的 release 字段定
        rfiles = release_files(root, cid)
        if p["release"] and bad_batch(p["release"]):
            warns.append("%s: frontmatter `release`: %s" % (rel(d["path"]), bad_batch(p["release"])))
        elif rfiles and not p["release"]:
            warns.append("%s: 有 release 文件 (%s) 却没有 release 字段 -- 补 `release: <批次>`, 文件挪进 release/<批次>/"
                         % (rel(d["path"]), ", ".join(f for _, f in rfiles[:3]) + (" 等 %d 个" % len(rfiles) if len(rfiles) > 3 else "")))
        elif p["release"]:
            stray = [f for b, f in rfiles if b != p["release"]]
            if stray:
                warns.append("%s: release 字段是 %s, 但这些文件不在 release/%s/ 下 (旧的顶层位置或别的批次): %s"
                             % (rel(d["path"]), p["release"], p["release"], ", ".join(stray)))
        # reviews
        st = cr_state(root, d)
        for stage, r in st["reviews"].items():
            if parse_review(r["path"]).get("legacy"):
                warns.append("%s: 头部还是旧的 | 字段 | 值 | 表, 应改成 frontmatter" % rel(r["path"]))
            if r["status"] not in REVIEW_STATUS:
                errors.append("%s: 状态 %r 不在 %s" % (rel(r["path"]), r["status"], REVIEW_STATUS))
            if r["status"] == "fixed" and r["open"]:
                errors.append("%s: 状态 fixed 但仍有未处置发现: %s" % (rel(r["path"]), ", ".join(r["open"])))
            if r["verdict"] and r["verdict"].upper().startswith("BLOCK") and r["status"] == "fixed":
                warns.append("%s: 结论仍是 BLOCK 但状态 fixed -- 复审后请把结论改掉" % rel(r["path"]))
        known = lesson_ids_in_file(root)
        for stage, r in st["reviews"].items():
            rv = parse_review(r["path"])
            for lid in lesson_ids(rv["distill"]):
                if lid not in known:
                    errors.append("%s: 提炼引用了 lessons.md 里不存在的 %s" % (rel(r["path"]), lid))
        if p["status"] == "fixed" and st["reviews"] and any(not r["distilled"] for r in st["reviews"].values()):
            warns.append("%s: 已 fixed, review 待提炼后删除 (/review-cr %s distill)" % (rel(d["path"]), cid))
        if p["status"] == "fixed":
            for stage in STAGES:
                if stage not in st["reviews"]:
                    warns.append("%s: 已 fixed 但没有 %s review (提炼后已删除, 或当时跳过了)" % (rel(d["path"]), stage))
                elif st["reviews"][stage]["status"] != "fixed":
                    errors.append("%s: 已 fixed 但 %s review 状态是 %s" % (rel(d["path"]), stage, st["reviews"][stage]["status"]))

    # 相对链接可解析
    for kind in ("REQ", "CR"):
        for d in list_docs(root, kind):
            t = read(d["path"])
            for m in re.finditer(r"\]\(([^)#\s]+\.md)(?:#[^)]*)?\)", t):
                target = os.path.normpath(os.path.join(os.path.dirname(d["path"]), m.group(1)))
                if not os.path.exists(target):
                    (warns if TRANSIENT_LINK_RE.search(m.group(1)) else errors).append(
                        "%s: 链接不可解析: %s" % (rel(d["path"]), m.group(1)))

    # INDEX 是否过期
    idx = os.path.join(root, "INDEX.md")
    # 团队模式下 INDEX 不入库, 本机随命令重生成, pull 之后过期是常态, 不报
    if not team and os.path.exists(idx) and read(idx) != render_index(root):
        warns.append("INDEX.md 与实际不一致, 运行 `sdd.py index` 重生成")

    for kind in ("REQ", "CR"):
        for d in list_docs(root, kind):
            warns.extend(fm_lint(read(d["path"]), rel(d["path"])))
    for cid in [d["id"] for d in list_docs(root, "CR")]:
        cd = cr_dir(root, cid)
        if not cd:
            continue
        for sub in ("spec.md", "reviews/01-docs.md", "reviews/02-spec.md", "reviews/03-impl.md"):
            fp = os.path.join(cd, sub)
            if os.path.isfile(fp):
                warns.extend(fm_lint(read(fp), rel(fp)))
    for w in warns:
        print("警告:", w)
    for e in errors:
        print("错误:", e)
    print("检查完成: %d 错误, %d 警告" % (len(errors), len(warns)))
    sys.exit(1 if errors else 0)


# ---------- index ----------

def by_created(root, docs, parse):
    """团队模式下不同人的序列之间没有先后, 按创建日期再按编号排; 个人模式照文件名."""
    if not load_team(root):
        return docs
    return sorted(docs, key=lambda d: (str(parse(d["path"]).get("created") or ""), d["id"]))


def render_index(root):
    lines = ["# 索引", "",
             "由 `sdd.py index` 生成, 不要手工编辑. 约定见 sdd skill 的 `references/conventions.md` (项目里不放副本).", "",
             "## 需求 (REQ)", "", "| 编号 | 标题 | 状态 | 摘要 |", "|---|---|---|---|"]
    for d in by_created(root, list_docs(root, "REQ"), parse_req):
        p = parse_req(d["path"])
        lines.append("| [%s](req/%s) | %s | %s | %s |" % (d["id"], d["file"], p["title"], p["status"], p["summary"]))
    lines += ["", "## 变更 (CR)", "", "| 编号 | 标题 | 影响需求 | 状态 | reviews (本机) | 摘要 |", "|---|---|---|---|---|---|"]
    for d in by_created(root, list_docs(root, "CR"), parse_cr):
        p = parse_cr(d["path"])
        st = cr_state(root, d)
        lines.append("| [%s](cr/%s) | %s | %s | %s | %s | %s |" % (
            d["id"], d["file"], p["title"],
            ", ".join(p["affects"]) or "-", p["status"], fmt_reviews(st), p["summary"]))
    return "\n".join(lines) + "\n"


def write_index(root):
    path = os.path.join(root, "INDEX.md")
    write(path, render_index(root))
    print("INDEX 已更新:", path)


def cmd_index(args):
    write_index(need_root(args))


# ---------- lessons / prune ----------

def cmd_lessons(args):
    root = need_root(args)
    p = lessons_path(root)
    if args.init:
        if os.path.exists(p):
            print("已存在:", p)
        else:
            write(p, fill("lessons.md", {"DATE": today()}))
            print("已建:", p)
        return
    ids = sorted(lesson_ids_in_file(root), key=id_sort_key)
    if args.next_id:
        team = load_team(root, need_author=True)
        if team:
            me = team["author"]
            texts = [read(p)] if os.path.isfile(p) else []
            for ref in remote_refs(root):
                texts.append(remote_text(root, ref, "lessons.md") or "")
            nums = [int(n) for t in texts for n in re.findall(r"^\|\s*L-%s-(\d+)\s*\|" % me, t, re.M)]
            print("L-%s-%d" % (me, (max(nums) + 1) if nums else 1))
        else:
            legacy = [int(x.split("-")[1]) for x in ids if x.count("-") == 1]
            print("L-%d" % ((max(legacy) + 1) if legacy else 1))
        return
    if not os.path.isfile(p):
        print("没有错题本 (%s). 建一个: sdd.py lessons --init" % p)
        return
    print("错题本: %s, %d 条" % (p, len(ids)))
    for line in read(p).splitlines():
        if LESSON_ROW_RE.match(line):
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            # 编号 | 车道 | 模式 | 识别信号 | 规则 | 来源 | 次数
            print("  %-5s %-8s x%-2s %s" % (cells[0], cells[1][:8], cells[6] if len(cells) > 6 else "?", cells[2][:70]))


def cmd_prune(args):
    root = need_root(args)
    cr = find_cr(root, args.cr)
    if not cr:
        die("没有这个 CR: %s" % args.cr)
    st = cr_state(root, cr)
    if st["status"] != "fixed":
        die("%s 状态是 %s, 只有 fixed 的 CR 才能删工作目录" % (cr["id"], st["status"]))
    d = st["dir"]
    if not d or not os.path.isdir(d):
        die("%s 没有工作目录, 无可删" % cr["id"])
    rdir = os.path.join(d, "reviews")
    problems = []
    if not os.path.isdir(rdir):
        # 没有 reviews/: 上次 --keep 留下东西后的二次清理, 或这个 CR 跳过了 review.
        # CR 已 fixed 本身蕴含三次 review 走完 (见 conventions "状态"), 这里只提示不拦.
        print("提示: %s 已无 reviews/ (清理过, 或跳过了 review), 只清理剩下的文件" % cr["id"])
    for stage, r in st["reviews"].items():
        if r["status"] != "fixed":
            problems.append("%s review 状态 %s" % (stage, r["status"]))
        if not r["distilled"]:
            problems.append("%s review 头部 '提炼' 未填 (已提炼 (L-x) / 无可提炼: 理由)" % stage)
    known = lesson_ids_in_file(root)
    for stage, r in st["reviews"].items():
        for lid in lesson_ids(parse_review(r["path"])["distill"]):
            if lid not in known:
                problems.append("%s review 引用的 %s 不在 lessons.md" % (stage, lid))
    if os.path.isdir(rdir) and not st["reviews"]:
        problems.append("reviews/ 里没有 0N-<stage>.md (只有原件?), 请先按规范提炼")
    if problems:
        die("不能删:\n  - " + "\n  - ".join(problems))
    # 默认三样全删; --keep 逐项保留 (删除不可逆, 没提交过的改动 git 也恢复不了).
    keep = set(args.keep or ())
    targets = []
    if "draft" not in keep:
        for fn in sorted(os.listdir(d)):
            if fn.endswith(".md") and fn not in SPEC_FILES + (PROGRESS_FILE,):
                targets.append((os.path.join(d, fn), False))
    if "spec" not in keep:
        for fn in SPEC_FILES:
            if os.path.isfile(os.path.join(d, fn)):
                targets.append((os.path.join(d, fn), False))
    if "reviews" not in keep and os.path.isdir(rdir):
        targets.append((rdir, True))
    for fn in (".parallel", ".reviewers"):  # review 策略与阵容, CR 清理了就是孤儿
        pf = os.path.join(d, fn)
        if os.path.isfile(pf):
            targets.append((pf, False))
    gp = os.path.join(d, PROGRESS_FILE)
    if os.path.isfile(gp):
        targets.append((gp, False))  # 进度表是生成物, 随时可再生
    if not targets:
        die("没有可删的 (--keep 留下了全部, 或工作目录已空)")
    files = []
    for path, isdir in targets:
        files += ([os.path.join(dp, f) for dp, _, fs in os.walk(path) for f in fs]
                  if isdir else [path])
    print("%s: 将删除 %d 个文件%s (%s)" % (
        cr["id"], len(files), " (保留 %s)" % ", ".join(sorted(keep)) if keep else "",
        "dry-run" if args.dry_run else "执行"))
    for f in sorted(files):
        print("  ", os.path.relpath(f, root))
    if args.dry_run:
        return
    for path, isdir in targets:
        shutil.rmtree(path) if isdir else os.remove(path)
    if not os.listdir(d):
        os.rmdir(d)
        print("已删除", os.path.relpath(d, root),
              "; 教训在 lessons.md (来源列可反查本 CR), 结论在 CR 与 REQ")
    else:
        print("已删除 %d 个文件; %s 仍保留在 %s" % (
            len(files), ", ".join(sorted(keep)), os.path.relpath(d, root)))
    write_index(root)


# ---------- main ----------

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", help="docs/sdd 目录 (默认向上查找; 或环境变量 SDD_ROOT)")
    # --root 也允许写在子命令后面 (sdd.py init --root X); SUPPRESS 使其不覆盖顶层已解析的值
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--root", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
    sub = ap.add_subparsers(dest="cmd", required=True)
    _add = sub.add_parser
    sub.add_parser = lambda name, **kw: _add(name, parents=[common], **kw)
    sub.add_parser("init").set_defaults(fn=cmd_init)
    s = sub.add_parser("secret-scan"); s.add_argument("--staged", action="store_true", help="只扫暂存区新增的行 (pre-commit 用)")
    s.set_defaults(fn=cmd_secret_scan)
    s = sub.add_parser("status"); s.add_argument("cr", nargs="?")
    s.add_argument("--write", action="store_true",
                   help="把这个 CR 的进度表写进工作目录的 PROGRESS.md (人随时翻, 不必问 agent)")
    s.set_defaults(fn=cmd_status)
    s = sub.add_parser("next-id"); s.add_argument("kind", choices=("REQ", "CR")); s.set_defaults(fn=cmd_next_id)
    s = sub.add_parser("new-req"); s.add_argument("slug"); s.add_argument("title", nargs="?"); s.set_defaults(fn=cmd_new_req)
    s = sub.add_parser("new-cr"); s.add_argument("slug"); s.add_argument("title", nargs="?")
    s.add_argument("--new", action="store_true", help="新增业务的立项 CR (默认是变更 CR)"); s.set_defaults(fn=cmd_new_cr)
    s = sub.add_parser("new-draft"); s.add_argument("key", help="slug 或 CR-NNN"); s.add_argument("topic"); s.set_defaults(fn=cmd_new_draft)
    s = sub.add_parser("new-spec"); s.add_argument("cr"); s.add_argument("--force", action="store_true"); s.set_defaults(fn=cmd_new_spec)
    s = sub.add_parser("new-seed"); s.add_argument("cr"); s.add_argument("name", nargs="?")
    s.set_defaults(fn=cmd_new_seed)
    s = sub.add_parser("new-runbook"); s.add_argument("env", help="环境名, 例 ibnk-test")
    s.add_argument("batch", help="上线批次, 例 sprint7")
    s.add_argument("--ignore-inbox", action="store_true", help="团队模式: 收件箱有没并完的也照写手册")
    s.set_defaults(fn=cmd_new_runbook)
    s = sub.add_parser("new-review"); s.add_argument("cr"); s.add_argument("stage", choices=STAGES)
    s.add_argument("--reviewer"); s.add_argument("--force", action="store_true"); s.set_defaults(fn=cmd_new_review)
    sub.add_parser("validate").set_defaults(fn=cmd_validate)
    sub.add_parser("whoami").set_defaults(fn=cmd_whoami)
    s = sub.add_parser("next-item"); s.add_argument("req"); s.add_argument("kind", choices=ITEM_KINDS)
    s.add_argument("--count", type=int, default=1); s.set_defaults(fn=cmd_next_item)
    s = sub.add_parser("pin"); s.add_argument("cr"); s.set_defaults(fn=cmd_pin)
    s = sub.add_parser("check"); s.add_argument("cr"); s.add_argument("--strict", action="store_true",
                                                                       help="有漂移就退出 1 (落实前用)")
    s.set_defaults(fn=cmd_check)
    s = sub.add_parser("overlaps"); s.add_argument("cr"); s.set_defaults(fn=cmd_overlaps)
    s = sub.add_parser("release-inbox"); s.add_argument("batch", nargs="?")
    s.add_argument("--clean", metavar="批次", help="删掉这一批已并入且没再改过的收件箱文件")
    s.set_defaults(fn=cmd_release_inbox)
    s = sub.add_parser("release-import"); s.add_argument("cr")
    s.add_argument("--merged", action="store_true", help="差异已手工合进本机那份, 更新原样副本")
    s.set_defaults(fn=cmd_release_import)
    sub.add_parser("index").set_defaults(fn=cmd_index)
    s = sub.add_parser("lessons"); s.add_argument("--init", action="store_true"); s.add_argument("--next-id", action="store_true"); s.set_defaults(fn=cmd_lessons)
    for _n in ("prune", "prune-reviews"):   # prune-reviews: 旧名, 保留
        s = sub.add_parser(_n); s.add_argument("cr"); s.add_argument("--dry-run", action="store_true")
        s.add_argument("--keep", action="append", choices=("draft", "spec", "reviews"),
                       help="保留某一项, 可给多次 (如 --keep spec)")
        s.set_defaults(fn=cmd_prune)
    args = ap.parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()
