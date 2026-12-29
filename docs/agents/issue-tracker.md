# Issue 跟踪器：GitHub

本仓库的 issue 与规格存放在 GitHub Issues 中。所有操作使用 `gh` CLI。

## 约定

- **创建 issue**：`gh issue create --title "..." --body "..."`。多行正文用 heredoc。
- **读取 issue**：`gh issue view <number> --json number,title,body,labels,comments`。
- **列出 issue**：`gh issue list --state open --json number,title,body,labels,comments --jq '[.[] | {number, title, body, labels: [.labels[].name], comments: [.comments[].body]}]'`，配合 `--label` 与 `--state` 过滤。
- **把 issue 设为父 issue 的子 issue**：`gh issue create --parent <parent> ...`，或随后 `gh issue edit <parent> --add-sub-issue <child>`（`gh` 2.94+）。旧版 `gh`：`gh api --method POST repos/<owner>/<repo>/issues/<parent>/sub_issues -F sub_issue_id=<child-db-id>`（数据库 id，见下方 **阻塞**）。不用子 issue 时，在子 issue 正文顶部写 `Part of #<parent>`。
- **阻塞**：使用 GitHub 原生 issue 依赖（规范且 UI 可见）。添加边：`gh issue create --blocked-by <n>,<n> ...`，或 `gh issue edit <child> --add-blocked-by <blocker>`（`gh` 2.94+）。旧版 `gh`：`gh api --method POST repos/<owner>/<repo>/issues/<child>/dependencies/blocked_by -F issue_id=<blocker-db-id>`，其中 `<blocker-db-id>` 是阻塞者数字 **database id**（`gh api repos/<owner>/<repo>/issues/<n> --jq .id`，不是 `#number` 或 `node_id`）。依赖不可用时，在子 issue 正文顶部写 `Blocked by: #<n>, #<n>`；所有阻塞者关闭即解除阻塞。
- **统计未关闭阻塞者**：`gh api repos/<owner>/<repo>/issues/<n> --jq .issue_dependencies_summary.blocked_by`（只统计 open；0 表示可开工）。`gh issue view <n> --json blockedBy` 会包含已关闭阻塞者，需过滤：`--jq '[.blockedBy.nodes[] | select(.state == "OPEN")] | length'`。
- **评论**：`gh issue comment <number> --body "..."`。
- **加/删标签**：`gh issue edit <number> --add-label "..."` / `--remove-label "..."`。
- **关闭**：先 `gh issue comment <number> --body "..."` 说明，再 `gh issue close <number>`。对已关闭 issue，`gh issue close --comment` 会丢弃评论但仍退出 0。

在 clone 内运行时 `gh` 会自动从 `git remote -v` 推断仓库。

只往用户自己的仓库提 issue。绝不要往 `mattpocock/skills`（这些技能的来源仓库）提，除非用户拥有它。在 fork 中 `gh` 可能默认指向上游父仓库，所以每个 session 第一次 `gh issue create` 前先 `gh repo view --json nameWithOwner` 确认目标，若不是用户仓库就先向用户确认。

## PR 作为请求入口

**PR 作为请求入口：否。**（若本仓库把外部 PR 当作功能请求，改为 `yes`；`/triage` 会读取该开关。）

设为 `yes` 时，PR 使用与 issue 相同的标签与状态，命令换成 `gh pr` 等价物：

- **读取 PR**：`gh pr view <number>`，再 `gh pr view <number> --comments`（非 TTY 下 `--comments` 只打印评论不打印正文），以及 `gh pr diff <number>`。
- **列出待 triage 的外部 PR**：`gh api --paginate 'repos/{owner}/{repo}/pulls?state=open' --jq '.[] | select(.author_association | IN("OWNER","MEMBER","COLLABORATOR") | not) | {number, title, author: .user.login, author_association, labels: [.labels[].name]}'`。
- **评论 / 加标签 / 关闭**：`gh pr comment`、`gh pr edit --add-label`/`--remove-label`、`gh pr close`。

GitHub 的 issue 与 PR 共用编号空间，单独的 `#42` 可能是两者之一：先用 `gh pr view 42` 解析，失败再 `gh issue view 42`。

## 当技能说「发布到 issue 跟踪器」

创建 GitHub issue。

## 当技能说「读取相关工单」

按上面 **读取 issue** 操作。

## Wayfinding 操作

供 `/wayfinder` 使用。**地图（map）** 是一个 issue，**子工单**是子 issue。

- **地图**：一个带 `wayfinder:map` 标签的 issue，正文承载 Notes / Decisions-so-far / Fog（`gh issue create --label wayfinder:map`）。
- **子工单**：作为子 issue 链接到地图（见 **把 issue 设为父 issue 的子 issue**）。未启用子 issue 时，把子工单加入地图正文的 task list，并在正文顶部写 `Part of #<map>`。标签：`wayfinder:<type>`（`research`/`prototype`/`grilling`/`task`）。认领后把 issue 指派给驱动开发的开发者。
- **阻塞**：见 **约定** 下的 **阻塞**。
- **前沿（Frontier）查询**：按地图顺序列出地图的 open 子 issue 中无 assignee、无 open blocker 者，第一个即入选：`gh api --paginate repos/{owner}/{repo}/issues/<map>/sub_issues --jq '.[] | select(.state == "open" and (.assignees | length) == 0 and .issue_dependencies_summary.blocked_by == 0) | "#\(.number) \(.title)"'`。无子 issue 时，改从地图正文的 task list 读取子工单，并过滤掉已有 assignee 或 `Blocked by` 行仍有 open issue 的项。
- **认领**：`gh issue edit <n> --add-assignee @me`，session 的第一次写操作。
- **解决**：`gh issue comment <n> --body "<answer>"` → `gh issue close <n>` → 在地图 `## Decisions so far` 标题下追加一条上下文指针（要点 + 链接）。

历史 effort 的 `.scratch/<effort>/` 保留为只读资料，新建工单与地图不再写到那里。
