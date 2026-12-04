#!/usr/bin/env bash
# sdd 团队模式演示: 一个共享远端, alice (上线负责人) 与 bob 两份克隆, 走一遍
# 编号 / 条目号 / 条目被别人改了 / 上线文件收件箱. 全在临时目录里, 不碰任何真仓库.
#   用法: docs/design/sdd-team-demo.sh [工作目录]
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
SDD="$HERE/../../plugins/sdd/skills/sdd/scripts/sdd.py"
W="${1:-$(mktemp -d)}"
rm -rf "$W" && mkdir -p "$W" && cd "$W"
export GIT_AUTHOR_NAME=demo GIT_AUTHOR_EMAIL=demo@example.invalid
export GIT_COMMITTER_NAME=demo GIT_COMMITTER_EMAIL=demo@example.invalid
export GIT_CONFIG_GLOBAL=/dev/null   # 不读本机全局配置 (sdd.author 只认各克隆里配的)

say()  { printf '\n\033[1;36m== %s\033[0m\n' "$*"; }
run()  { local who=$1; shift; printf '\033[33m[%s]$ sdd.py %s\033[0m\n' "$who" "$*"; (cd "$W/$who" && python3 "$SDD" --root . "$@") || printf '\033[31m(退出码 %s)\033[0m\n' "$?"; }
g()    { local who=$1; shift; git -C "$W/$who" "$@" >/dev/null 2>&1; }
push() { local who=$1 msg=$2 br=${3:-main}; g "$who" add -A; g "$who" commit -qm "$msg"
         [ "$br" = main ] && { g "$who" pull -q --rebase origin main || true; }; g "$who" push -q origin "HEAD:$br"; }

# ---- 共享仓库: 已有个人模式时期的老编号 REQ-001 / CR-001 ----
git init -q --bare -b main remote.git
git clone -q remote.git alice 2>/dev/null
mkdir -p alice/req alice/cr
cat > alice/req/REQ-001-payout.md <<'EOF'
---
id: REQ-001
status: implemented
created: 2026-10-01
summary: >-
  出金
---

# REQ-001: 出金

## 4. 功能需求

- **FR-1**: 客户可以发起出金.
- **FR-2**: 出金前校验余额.

## 5. 业务逻辑与边界

| 编号 | 条件 | 结果 |
|---|---|---|
| BR-1 | 余额不足 | 拒绝 |

## 9. 验收标准

- **AC-1** (FR-1): 发起后状态为处理中.
- **AC-2** (FR-2, BR-1): 余额不足时提示余额不足.

## 变更记录

| 日期 | CR | 摘要 |
|---|---|---|
| 2026-10-01 | - | 初稿 |
EOF
cat > alice/sdd.json <<'EOF'
{"mode": "team", "authors": ["alice", "bob"], "release_owner": "alice", "since": "2026-12-05"}
EOF
(cd alice && python3 "$SDD" --root . init >/dev/null)
echo "release/" >> alice/.gitignore     # 负责人本机的 release/ 不入库
push alice "init: 老编号 + 团队模式开关"
git clone -q remote.git bob 2>/dev/null
(cd bob && python3 "$SDD" --root . init >/dev/null)   # 空目录 (cr/ work/ ...) git 不跟踪, 克隆后补一次

say "0. 没配名字: 团队模式拒绝分配编号"
run bob new-cr try-without-name
g alice config sdd.author alice
g bob config sdd.author bob
run alice whoami

say "1. 两人同时立 CR (互相还没 pull): 名字不同, 序列不相交"
run alice new-cr payout-limit "出金限额"
run bob new-cr payout-memo "出金附言"

say "2. 两人都要往 REQ-001 加验收: 条目号也按人编"
run alice next-item REQ-001 AC --count 2
run bob next-item REQ-001 AC

# 两个 CR 都改 AC-1, 各自新增一条 AC
python3 - "$W" <<'EOF'
import sys, re, os
w = sys.argv[1]
for who, cid, new in (("bob", "CR-bob-001", "AC-bob-1"), ("alice", "CR-alice-001", "AC-alice-1")):
    p = [os.path.join(w, who, "cr", f) for f in os.listdir(os.path.join(w, who, "cr")) if f.startswith(cid)][0]
    t = open(p, encoding="utf-8").read()
    t = t.replace("  - REQ-NNN (FR-x, BR-y, AC-z)", "  - REQ-001 (AC-1, %s)" % new)
    t = t.replace("| FR-n (新增) | 无 | |", "| %s (新增, FR-1) | 无 | 新验收 |" % new)
    open(p, "w", encoding="utf-8").write(t)
EOF

say "3. bob 先把他的 CR 推成一个 PR 分支, 然后 alice 记原文指纹 (pin): 立刻看到 bob 也在改 AC-1"
run bob pin CR-bob-001
push bob "CR-bob-001" bob/payout-memo
run alice pin CR-alice-001

say "4. bob 先落实: 改了 AC-1 的原文, 合进 main"
python3 - "$W/bob/req/REQ-001-payout.md" <<'EOF'
import sys
p = sys.argv[1]; t = open(p, encoding="utf-8").read()
t = t.replace("- **AC-1** (FR-1): 发起后状态为处理中.", "- **AC-1** (FR-1): 发起后状态为处理中, 并显示附言.")
t = t.replace("- **AC-2** (FR-2, BR-1):", "- **AC-bob-1** (FR-1): 附言不超过 140 字.\n- **AC-2** (FR-2, BR-1):")
t = t.replace("| 2026-10-01 | - | 初稿 |", "| 2026-10-01 | - | 初稿 |\n| 2099-01-01 | CR-bob-001 | AC-1 显示附言; 新增 AC-bob-1 |")
open(p, "w", encoding="utf-8").write(t)
EOF
push bob "CR-bob-001 落实"

say "5. alice pull 之后: status / check 发现 AC-1 在他立 CR 之后被 CR-bob-001 改了, 落实前 --strict 拦下"
g alice pull -q --rebase origin main
run alice status CR-alice-001
run alice check CR-alice-001 --strict

say "6. 上线文件: bob 不是负责人, new-spec 建在入库的收件箱, 不要求先定批次"
run bob new-spec CR-bob-001
echo "- 迁移: 000001 加 memo 列" >> "$W/bob/release-inbox/CR-bob-001-payout-memo.md"
push bob "CR-bob-001 上线事实"
g alice pull -q --rebase origin main

say "7. alice 定批次之前写手册: 收件箱没并完, 被拦"
sed -i 's/^release: .*/release: sprint1/' "$W/alice/cr/"CR-bob-001-*.md
push alice "定批次: CR-bob-001 -> sprint1"
mkdir -p "$W/alice/release/sprint1"
run alice release-inbox
run alice new-runbook test sprint1

say "8. alice 并入; 之后 bob 又补了一条, alice 看到的是差异, 本机那份不被覆盖"
run alice release-import CR-bob-001
echo "生产取值: 见 _secret (alice 本机加的)" >> "$W/alice/release/sprint1/CR-bob-001-payout-memo.md"
echo "- 回填: 跑 seed 补老数据的 memo" >> "$W/bob/release-inbox/CR-bob-001-payout-memo.md"
push bob "CR-bob-001 补上线事实"
g alice pull -q --rebase origin main
run alice release-inbox sprint1
run alice release-import CR-bob-001
printf '\033[90m(alice 把差异合进本机那份后)\033[0m\n'
echo "- 回填: 跑 seed 补老数据的 memo" >> "$W/alice/release/sprint1/CR-bob-001-payout-memo.md"
run alice release-import CR-bob-001 --merged
run alice new-runbook test sprint1

say "9. validate: 切换日之后还用老格式建的、同号文件, 都报错"
cp "$W/alice/cr/"CR-alice-001-*.md "$W/alice/cr/CR-002-legacy-style.md"
sed -i 's/^id: .*/id: CR-002/; s/^created: .*/created: 2099-01-02/' "$W/alice/cr/CR-002-legacy-style.md"
cp "$W/alice/cr/"CR-alice-001-*.md "$W/alice/cr/CR-alice-001-dup.md"
run alice validate 2>&1 | grep -E '错误|检查完成' || true

say "演示目录: $W"
