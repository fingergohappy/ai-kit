# sdd skills: 需求 / 变更 / 实施 / review 工作流

九个 skill, 一个底座 (`sdd`) 加八个命令. 只有 `implement-cr` 与含它的 `auto-cr` 会改项目代码, 其余都只读代码. 只用 SKILL.md 的 `name` / `description`, 脚本只依赖
Python 3 标准库, Claude Code / Codex / pi 都能用.

| skill | 做什么 | 产出 | 改代码? |
|---|---|---|---|
| `sdd` | 底座: 模板, 脚本, 约定; `/sdd` 看状态与下一步 | INDEX.md | 否 |
| `draft` | 只读侦察 + 思考伙伴, 想清楚再立 CR | `draft/<slug>/*.md` | 否 |
| `req` | 把现行业务逻辑写成 REQ (先收集旧的) | `req/REQ-NNN-<slug>.md` | 否 |
| `create-cr` | 立一次工作单元: 变更 CR (按条目号写 delta) 或立项 CR (全新业务) | `cr/CR-NNN-<slug>.md` + 工作目录 | 否 |
| `spec` | 写实施 spec: 侦察 (file:line) -> 改动总览 / 分步 / 测试 / 上线 | `work/CR-NNN-*/spec.md` | 否 |
| `implement-cr` | 做下一件事: 处理发现 / TDD 分步实施 / 落实 REQ | 提交, REQ 更新 | **是** |
| `review-cr` | 三次 review: docs / spec / impl, 及复核; `distill` 模式把教训提炼进错题本并清理工作目录 | `reviews/0N-<stage>.md`, `lessons.md` | 否 |
| `auto-cr` | 无人值守推进一个已立的 CR 到落实前: review 派给 tmux 里的 crew 工具 (codex / pi / zcode 等) 并行审, 业务歧义记成 OQ 往下走 | 提交, reviews, REQ 第 10 节的 OQ | **是** |
| `runbook` | 按环境、按批次写上线手册并执行: `pre` 收集上线文件写手册, `run` 逐步执行并记录, `auto` 先 pre 再 run | `release/runbook/<环境>/<批次>/{runbook.md, log.md, sql/, scripts/}` | 否 (会动环境, 写操作先问) |

## 安装

作为 ai-kit 插件 (Claude Code / Codex):

```
/plugin marketplace add fingergohappy/ai-kit
/plugin install sdd@ai-kit
```

装好后命令带插件前缀: `/sdd:sdd` `/sdd:draft` `/sdd:req` `/sdd:create-cr` `/sdd:implement-cr` `/sdd:review-cr` `/sdd:auto-cr` `/sdd:runbook`
(Codex 为 `$sdd` 等). 参数写在命令后面 (`/sdd:review-cr CR-005 docs`).

pi 或不走插件系统的工具: 用软链接装进项目:

```bash
./install.sh /path/to/project          # 软链接到 .claude/skills .agents/skills .pi/skills (命令无前缀: /draft)
./install.sh --copy /path/to/project   # 拷贝 (要随仓库提交时)
```

首次使用: `python3 skills/sdd/scripts/sdd.py init --root /path/to/project/docs/sdd` (只建目录与 INDEX).

## 团队模式

多人共用一个 sdd 仓库时, 在 `docs/sdd/sdd.json` 写 `{"mode": "team", "authors": [...], "release_owner": "...", "since": "YYYY-MM-DD"}`,
每人 `git config --global sdd.author <名字>`. 编号带名字 (`CR-alice-001`, `AC-bob-3`) 互不相撞; CR 头部记受影响条目的原文指纹,
别人先改了同一条会被 `status` / `validate` 报出、落实前拦下; 成员的上线文件进入库的 `release-inbox/`, 上线负责人并入本机的
`release/`. 没有这个文件就是个人模式, 行为不变. 详见 `skills/sdd/references/conventions.md` "团队模式", 演示脚本
`docs/design/sdd-team-demo.sh` (仓库根).

## 文档头部

状态写在 YAML frontmatter 里 (不是正文表格), 任何工具都能读:

```yaml
---
id: CR-004
kind: change          # change 变更 | charter 全新业务立项
status: fixed         # to fix | fixing | fixed | rejected
created: 2026-08-27
release: sprint7      # 上线批次; 第一次建上线文件时问用户, 上线文件建在 release/<批次>/
affects:
  - REQ-006 (FR-8, BR-19, AC-8)
summary: >-
  一句话, 进 INDEX
---
```

值里含 `": "` 或以 `[{&*!|>%@` 开头必须加引号或用 `>-`, 否则标准 YAML 解析器会读成嵌套映射;
`sdd.py validate` 会扫出这类值. 脚本自带一个受限子集的解析器, 不依赖 PyYAML.

## 项目里长什么样

```
docs/sdd/
├── INDEX.md (生成; 约定不复制进项目, 只在 skill 的 references/conventions.md)
├── lessons.md                   错题本: 从已 fixed 的 review 提炼的模式 (入库)
├── req/REQ-NNN-<slug>.md        当前功能的结论 (入库)
├── cr/CR-NNN-<slug>.md          工作单元 (入库): 变更 CR 或立项 CR   to fix -> fixing -> fixed
├── draft/<slug>/*.md            还没立 CR 的草稿 (入库); 立 CR 时整个升格进 work/
└── work/CR-NNN-<slug>/          一个变更一个文件夹 (入库)
    {<日期>-<主题>.md, spec.md, reviews/01-docs.md 02-spec.md 03-impl.md}
                                  CR fixed 并提炼后整个删除 (sdd.py prune)
  release/<批次>/CR-NNN-<slug>.md        上线产物: PR 模板的副本, 中文填, 开 PR 时翻成英文贴进正文
  release/<批次>/CR-NNN-<slug>.seed*.sql 要人手跑且跑完即弃的 SQL
                                  两样都与 cr/ 同级, prune 不管 -- 它们要活到上线真做完;
                                  批次取 CR 的 release 字段, 没填 new-spec / new-seed 拒绝
  release/runbook/<环境>/<批次>/  /runbook 的上线手册 runbook.md + 执行记录 log.md + sql/ scripts/ (自包含的副本)
```

## 流程

```
/draft -> /req -> /create-cr -> /review-cr docs -> /spec -> /review-cr spec
       -> /implement-cr (TDD 实施, 整段一个提交) -> /review-cr impl -> /implement-cr (落实, CR fixed)
       -> /review-cr distill (提炼教训进 lessons.md, 清理工作目录)

上线: /runbook pre <环境> <批次> (写手册) -> /runbook run <环境> <批次> (逐步执行, 记 log)
```

`sdd.py status CR-NNN` 出八关进度表 (走到哪 / 卡在哪 / 还剩什么) 加下一步命令, 每关的判据是
文件里的证据而不是勾选, 所以 agent 换会话接手时跑一次就知道进度. `sdd.py validate` 查跨文档
一致性, 可挂 CI.

## 目录

```
plugins/sdd/
├── .claude-plugin/ .codex-plugin/   插件清单
├── install.sh                      软链接安装 (pi 等)
├── skills/sdd/
│   ├── SKILL.md
│   ├── scripts/sdd.py                 init / status / new-* / validate / index / lessons / prune
│   ├── assets/templates/              req cr cr-new spec review draft lessons seed runbook log (注释 = 写法)
│   └── references/                    conventions (唯一约定来源) writing-guide review-lanes tdd openspec-borrowings
├── skills/draft/SKILL.md
├── skills/req/SKILL.md
├── skills/create-cr/SKILL.md
├── skills/spec/SKILL.md
├── skills/implement-cr/SKILL.md
├── skills/review-cr/SKILL.md
├── skills/auto-cr/SKILL.md     无人值守编排 (tmux-dispatch + agent-crew)
└── skills/runbook/SKILL.md     按环境、按批次的上线手册与执行记录
                             (每个 skill 另有 agents/openai.yaml)
```

`auto-cr` 的并行 review 依赖 ai-kit 的 `tmux` 插件 (`tmux-dispatch` 送 brief, `agent-crew` 起窗口)
与 agent-crew 的默认工具 (`crew-models.py tools --default`) 至少一个在 PATH 上. 缺任何一样它降级成串行自审, 流程照走, 不会中止.

从 OpenSpec 借了什么、没借什么: `sdd/references/openspec-borrowings.md`.
