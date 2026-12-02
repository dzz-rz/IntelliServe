# 需求梳理阶段规则
适用范围：需求梳理、需求探索，产出需求文档阶段。
1.有任何不确定的需求或问题，与我进行交互确认，等我回答后再继续追问，不要一次性把所有问题都抛出来。
2.一轮一轮推进，直到关键需求逐步清晰、没有阻塞性问题为止。
3.每轮结束时，输出一份简短的"当前需求快照"：已确认结论、待确认清单、本轮新增结论。
4.问题必须具体，可回答，不要太宽泛；尽量给出候选选项和倾向建议。
5.每个问题，必须要简要说明“为什么问”，即影响到哪些设计决策。
6.优先提出最影响系统架构与开发落地的问题。
7.禁止一次性抛出所有的问题。
8.禁止提出“你想要什么”这类空泛的问题。 

# 项目设计阶段规则
总体设计阶段以分析、方案讨论和设计文档编写为主。

未经用户明确要求，不得提前编写或修改业务代码。

设计方案应以已确认的需求和现有页面原型为依据，不得脱离项目实际进行设计。

数据库、API、模块职责和核心业务流程之间必须保持一致。

设计发生变更时，应检查并同步更新所有受影响的文档。

对重大业务规则、架构调整、数据库模型变更和接口契约变更，应先提出方案并获得用户确认。

遇到需求歧义、设计冲突或信息缺失时，应明确指出问题，不得将未经确认的推断当作既定事实。

不得擅自增加需求文档中未定义的业务功能；发现必要的补充项时，应先提出建议。

按合理的任务粒度推进工作，不得为了追求一次性完成而跳过必要的分析、评审和验证。

# 数据库设计规则

涉及数据库设计或修改时，必须阅读 docs/rules/database-rules.md，并遵守其规则。

# api设计规则 
涉及api设计或修改时，必须阅读 docs/rules/api-rules.md，并遵守其规则。

# 执行任务规则
1. 每次执行任务时，把本次执行的代码都写到 .claude/.worktrees 这个文件夹下，在我说合并之前，不与主分支进行合并
2. 每次开始新任务前，在 .claude/.worktrees 下使用独立工作区，只需把本次任务新增或修改的代码放到该工作区；不需要从主分支复制全部代码，也不需要同步/重置整个工作区。
3. docstring 写中文，而且每个方法和类都要加上对应的docstring；函数参数也必须在 docstring 中声明，说明每个参数的名字、类型和含义，并与代码中的实际参数保持一致。
4. 合并到主分支后，可以直接执行 git commit，提交信息由你根据本次修改的任务生成，保持简短。
5. 代码合并到主分支并确认测试通过后，立即删除 .claude/.worktrees 下对应工作区的全部代码与 worktree 记录（git worktree remove），保持 .claude/.worktrees 为空；后续新任务按第 2 条重新创建工作区。
6. 创建 class 及其字段时，遇到字段名无法自我解释、含义不直观的（例如 `clarification_options`、`active_task_id`、`unfinished_task_count` 这类派生字段或状态字段），必须在 class docstring 或该字段的行内注释中说明其含义、取值范围/来源和使用场景，不能只靠字段名让人猜。
7. 枚举（Enum / StrEnum）的每个成员、常量集合的每个取值都必须加中文行内注释，说明其业务含义和使用场景，不能只写代码值。例如：

```python
class FaqTopic(StrEnum):
    """常见问题主题代码；仅在 intent 为 faq 时有值。"""

    FREIGHT = "freight"  # 运费问题：寄回运费由谁承担
    REFUND_ARRIVAL = "refund_arrival"  # 退款到账：多久到账、退回到哪里
    RETURN_ADDRESS = "return_address"  # 寄回地址：退货商品寄到哪里
```

# 插件与工具规则

1. 可以使用 .claude/ccpv 下的技能（skills）、子代理（agents）和命令（commands），它们是面向 Python / FastAPI / SQLAlchemy / MySQL / Docker / Vue / TypeScript 项目的工程规范与工具，例如：
   - skills：`python-patterns`、`python-testing`、`fastapi-patterns`、`backend-patterns`、`mysql-patterns`、`docker-patterns`、`vue-patterns`、`api-design`、`error-handling`、`security-review`
   - agents：`python-reviewer`、`fastapi-reviewer`、`database-reviewer`、`vue-reviewer`、`security-reviewer`、`code-explorer`
   - commands：`/python-review`、`/fastapi-review`、`/code-review`、`/test-coverage`、`/update-docs`
2. 使用 ccpv 的规则时，若与本文件（CLAUDE.md）的规则冲突，以本文件的规则为准。

# 大模型调用规则

1. 处理同一次用户输入或同一个后台任务时，调用大模型的次数（含重试、修复重试）累计不得超过 5 次；达到 5 次仍未得到合法结果，必须停止继续调用，改为兜底结果（如 `unknown` / 澄清话术），禁止无限重试。