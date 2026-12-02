# 架构设计: 词汇、原则与审查问题

本文件是 review 车道 **F** 的依据 (见 review-lanes.md): docs 阶段只用 `## docs 阶段: 方案设计` 一节; spec / impl 阶段先按那一节核方案有没有被照着落, 再用其余各节审模块结构. 审查时用下面的词汇 (module / interface / depth /
seam / adapter / leverage / locality) 原样称呼, 不换成 "组件 / 服务 / 边界"; 一条发现要落到其中一条原则或一个摩擦信号上.

下文 "Vocabulary and principles"、"Deepening"、"Friction signals" 三节原样复制自 Matt Pocock 的 skills 仓库
(mattpocock/skills 1.3.1: `skills/engineering/codebase-design/SKILL.md`、`DEEPENING.md`, 以及
`improve-codebase-architecture/SKILL.md` 的探查问题), 按 MIT 许可使用, 许可原文附在末尾. 示例是 TypeScript, 对 Go 同样适用
(把 "accept dependencies" 读作通过接口 / 函数参数注入, 把 PGLite 读作本仓库的真库替身).

## 用在 review 里

- 只看本 CR 新增或改动的模块, 以及它们与既有模块之间的 seam; 不借机提整库重构 (那是另立 CR 的事).
- **先读仓库自己的架构文档, 以它为准**: 仓库里写明的架构规则 (如 `docs/*architecture*.md` 的固定规则与 "不要再引入的模式" 表、技术债 / 架构守卫文档与基线、CLAUDE.md / AGENTS.md 的分层与依赖约定) 和已经形成的同类先例. 它们比本文件具体, 发现优先对照它们写 (例: ibnk-api 的 `docs/persistence-architecture.md`、`docs/technical-debt.md`). 本文件提供词汇与判断方法 (深 / 浅、删除测试、seam 纪律、依赖四类); 两者冲突时以仓库为准, 不报与仓库规则相反的建议.
- 每条发现写清: 哪个 module, 哪条原则或摩擦信号, 证据 (file:line, 调用方数量, 删除测试的结论), 最小改法 (合并 / 移动 / 收窄接口 / 去掉单 adapter 的 seam).
- 级别: 依赖方向反了、跨 seam 泄露导致调用方必须知道实现细节、为测试越过接口 -- 一般 P1; 浅模块 / 透传层 / 命名偏离 -- P2. 架构问题很少是 P0, 除非它直接造成正确性或资金安全问题 (那归 B 车道).

## docs 阶段: 方案设计

docs 阶段还没有模块划分, 但方案的方向在 CR 里就定了: 接进哪个既有模型、新建什么实体和状态、改到哪些共用路径.
等到 spec 再审, 方向已经很难回头. 这一节审的是 "这个方案对不对", 不是 "代码怎么切".

**先读什么**: 仓库自己的架构文档, 以及 CR 影响到的既有业务模型的 REQ (例: 资金流转模型、状态机、审批 / 告警 / 配置的通用机制).
它们比本节具体, 发现优先对照它们写.

**和别的车道的分工**: A 核 CR 写的现状是否属实; D 查已选方案里的状态机缺口、幂等、未知结果; E 查范围与立项 CR
"对现有系统的影响" 写得对不对. F 只判方案选得对不对, 同一个问题别的车道已报就不重报.

**CR / REQ 里白纸黑字的业务决策是前提**: 例如 CR 写明 "换汇不记账". 不同意也不报成发现, 写进 "附" 并说明
它和哪个既有模型的哪条规则冲突, 由用户定. 只有 CR 没写、是方案自己带出来的设计选择, 才进发现表.

五个问题, 每条发现写清: 哪个问题, 证据 (CR / REQ 条目号, 既有机制的 file:line 或文档原文), 最小改法.

1. **方案对症**: 变更内容 / 交付范围能不能解决动机里写的问题.
   - [P1] 只解决了动机里问题的一部分, 而另一部分是动机明说要解决的; 或新功能的触发条件在真实数据里不会出现.
   - 动机写的和事实对不上 (那是 A 车道的事实错误) 而方案照字面设计的: 不定级, 写清 CR 说什么、事实是什么, 放进 "附".
2. **落在既有模型里**: 仓库已有承担同类职责的模型或机制时, 方案是接进去还是另起一套. 先列出现成机制的位置.
   - [P0] 形成两个真相源: 同一笔钱或同一个状态, 能被新旧两套机制分别改.
   - [P1] 能接进既有模型却另起一套, 且没写理由; 或绕过既有模型的写入方 / 守卫直接改状态.
   - [P2] 另起一套写了理由, 但理由里没比较接进既有模型要付出的代价.
3. **数据模型与状态机**: 新增的实体 / 状态 / 配置项合不合理.
   - [P0] 状态迁移有死路或矛盾 (进得去出不来; 两个写入方能把同一行改成互相矛盾的状态).
   - [P1] 存了但判定时永不读的配置; 一个字段兼两种含义或用魔法值表达状态; REQ 已写明的下一步扩展在这个模型下要改表才能做.
   - [P2] 命名含糊, 可推导的冗余字段.
4. **影响面**: 改到的共用路径有哪些调用方, 默认行为变没变, 撤掉这个功能的代价.
   - [P0] 改了共用路径的默认行为, 有调用方的结果随之改变而 CR 没列出 (列出受影响的调用方).
   - [P1] 撤掉这个功能要回改已写入的数据, CR 没说怎么处置.
5. **更简单的做法**: 有没有一句话说得清、明显更小的方案. 只报能比较两边要动什么的替代方案.
   - [P1] 同样效果有明显更小的方案 (少一张表 / 少一层 / 现有表加一列 / 一个运行时配置 / 复用现有处置流程加一个原因码).
   - 本条不出 P0.

## Vocabulary and principles

Design **deep modules**: a lot of behaviour behind a small interface, placed at a clean seam, testable through that interface. Use this language and these principles wherever code is being designed or restructured. The aim is leverage for callers, locality for maintainers, and testability for everyone.

### Glossary

Use these terms exactly: don't substitute "component," "service," "API," or "boundary." Consistent language is the whole point.

**Module**: anything with an interface and an implementation. Deliberately scale-agnostic: a function, class, package, or tier-spanning slice. _Avoid_: unit, component, service.

**Interface**: everything a caller must know to use the module correctly: the type signature, but also invariants, ordering constraints, error modes, required configuration, and performance characteristics. _Avoid_: API, signature (too narrow, they refer only to the type-level surface).

**Implementation**: what's inside a module, its body of code. Distinct from **Adapter**: a thing can be a small adapter with a large implementation (a Postgres repo) or a large adapter with a small implementation (an in-memory fake). Reach for "adapter" when the seam is the topic; "implementation" otherwise.

**Depth**: leverage at the interface. The amount of behaviour a caller (or test) can exercise per unit of interface they have to learn. A module is **deep** when a large amount of behaviour sits behind a small interface, **shallow** when the interface is nearly as complex as the implementation.

**Seam** _(Michael Feathers)_: a place where you can alter behaviour without editing in that place; the *location* at which a module's interface lives. Where to put the seam is its own design decision, distinct from what goes behind it. _Avoid_: boundary (overloaded with DDD's bounded context).

**Adapter**: a concrete thing that satisfies an interface at a seam. Describes *role* (what slot it fills), not substance (what's inside).

**Leverage**: what callers get from depth. More capability per unit of interface they learn. One implementation pays back across N call sites and M tests.

**Locality**: what maintainers get from depth. Change, bugs, knowledge, and verification concentrate in one place rather than spreading across callers. Fix once, fixed everywhere.

### Deep vs shallow

**Deep module** = small interface + lots of implementation:

```
┌─────────────────────┐
│   Small Interface   │  ← Few methods, simple params
├─────────────────────┤
│                     │
│  Deep Implementation│  ← Complex logic hidden
│                     │
└─────────────────────┘
```

**Shallow module** = large interface + little implementation (avoid):

```
┌─────────────────────────────────┐
│       Large Interface           │  ← Many methods, complex params
├─────────────────────────────────┤
│  Thin Implementation            │  ← Just passes through
└─────────────────────────────────┘
```

When designing an interface, ask:

- Can I reduce the number of methods?
- Can I simplify the parameters?
- Can I hide more complexity inside?

### Principles

- **Depth is a property of the interface, not the implementation.** A deep module can be internally composed of small, mockable, swappable parts; they just aren't part of the interface. A module can have **internal seams** (private to its implementation, used by its own tests) as well as the **external seam** at its interface.
- **The deletion test.** Imagine deleting the module. If complexity vanishes, it was a pass-through. If complexity reappears across N callers, it was earning its keep.
- **The interface is the test surface.** Callers and tests cross the same seam. If you want to test *past* the interface, the module is probably the wrong shape.
- **One adapter means a hypothetical seam. Two adapters means a real one.** Don't introduce a seam unless something actually varies across it.

### Designing for testability

Good interfaces make testing natural:

1. **Accept dependencies, don't create them.**

   ```typescript
   // Testable
   function processOrder(order, paymentGateway) {}

   // Hard to test
   function processOrder(order) {
     const gateway = new StripeGateway();
   }
   ```

2. **Return results, don't produce side effects.**

   ```typescript
   // Testable
   function calculateDiscount(cart): Discount {}

   // Hard to test
   function applyDiscount(cart): void {
     cart.total -= discount;
   }
   ```

3. **Small surface area.** Fewer methods = fewer tests needed. Fewer params = simpler test setup.

### Relationships

- A **Module** has exactly one **Interface** (the surface it presents to callers and tests).
- **Depth** is a property of a **Module**, measured against its **Interface**.
- A **Seam** is where a **Module**'s **Interface** lives.
- An **Adapter** sits at a **Seam** and satisfies the **Interface**.
- **Depth** produces **Leverage** for callers and **Locality** for maintainers.

### Rejected framings

- **Depth as ratio of implementation-lines to interface-lines** (Ousterhout): rewards padding the implementation. We use depth-as-leverage instead.
- **"Interface" as the TypeScript `interface` keyword or a class's public methods**: too narrow: interface here includes every fact a caller must know.
- **"Boundary"**: overloaded with DDD's bounded context. Say **seam** or **interface**.

## Deepening

How to deepen a cluster of shallow modules safely, given its dependencies. Uses the vocabulary above: **module**, **interface**, **seam**, **adapter**.

### Dependency categories

When assessing a candidate for deepening, classify its dependencies. The category determines how the deepened module is tested across its seam.

#### 1. In-process

Pure computation, in-memory state, no I/O. Always deepenable: merge the modules and test through the new interface directly. No adapter needed.

#### 2. Local-substitutable

Dependencies that have local test stand-ins (PGLite for Postgres, in-memory filesystem). Deepenable if the stand-in exists. The deepened module is tested with the stand-in running in the test suite. The seam is internal; no port at the module's external interface.

#### 3. Remote but owned (Ports & Adapters)

Your own services across a network boundary (microservices, internal APIs). Define a **port** (interface) at the seam. The deep module owns the logic; the transport is injected as an **adapter**. Tests use an in-memory adapter. Production uses an HTTP/gRPC/queue adapter.

Recommendation shape: *"Define a port at the seam, implement an HTTP adapter for production and an in-memory adapter for testing, so the logic sits in one deep module even though it's deployed across a network."*

#### 4. True external (Mock)

Third-party services (Stripe, Twilio, etc.) you don't control. The deepened module takes the external dependency as an injected port; tests provide a mock adapter.

### Seam discipline

- **One adapter means a hypothetical seam. Two adapters means a real one.** Don't introduce a port unless at least two adapters are justified (typically production + test). A single-adapter seam is just indirection.
- **Internal seams vs external seams.** A deep module can have internal seams (private to its implementation, used by its own tests) as well as the external seam at its interface. Don't expose internal seams through the interface just because tests use them.

### Testing strategy: replace, don't layer

- Old unit tests on shallow modules become waste once tests at the deepened module's interface exist; delete them.
- Write new tests at the deepened module's interface. The **interface is the test surface**.
- Tests assert on observable outcomes through the interface, not internal state.
- Tests should survive internal refactors, since they describe behaviour, not implementation. If a test has to change when the implementation changes, it's testing past the interface.

## Friction signals

- Where does understanding one concept require bouncing between many small modules?
- Where are modules **shallow**, with an interface nearly as complex as the implementation?
- Where have pure functions been extracted just for testability, but the real bugs hide in how they're called (no **locality**)?
- Where do tightly-coupled modules leak across their seams?
- Which parts of the codebase are untested, or hard to test through their current interface?

Apply the **deletion test** to anything you suspect is shallow: would deleting it concentrate complexity, or just move it? A "yes, concentrates" is the signal you want.

---

## License (mattpocock/skills)

```
MIT License

Copyright (c) 2026 Matt Pocock

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```
