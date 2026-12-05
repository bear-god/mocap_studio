# Issue 跟踪器：本地 Markdown

本仓库的 issue 与规格（spec）以 Markdown 文件形式存放在 `.scratch/` 下。

## 约定

- 一个功能一个目录：`.scratch/<feature-slug>/`
- 规格文件为 `.scratch/<feature-slug>/spec.md`
- 实现 issue 一个工单一文件：`.scratch/<feature-slug>/issues/<NN>-<slug>.md`，从 `01` 开始编号，永远不要把所有工单合并成一个文件
- triage 状态记录在 issue 文件靠顶部的 `Status:` 行（角色字符串见 `triage-labels.md`）
- 评论与会话记录追加到文件末尾的 `## Comments` 标题下

## 当技能说「发布到 issue 跟踪器」

在 `.scratch/<feature-slug>/` 下新建文件（目录不存在就创建）。

## 当技能说「读取相关工单」

读取引用路径处的文件。用户通常会直接给出路径或 issue 编号。

## Wayfinding 操作

供 `/wayfinder` 使用。**地图（map）** 是一个文件，每个工单对应一个**子文件**。

- **地图**：`.scratch/<effort>/map.md`（承载 Notes / Decisions-so-far / Fog 正文）
- **子工单**：`.scratch/<effort>/issues/NN-<slug>.md`，从 `01` 开始编号，正文写问题本身。`Type:` 行记录工单类型（`research`/`prototype`/`grilling`/`task`）；`Status:` 行记录 `claimed`/`resolved`
- **阻塞**：靠顶部的 `Blocked by: NN, NN` 行。当它列出的每个文件都是 `resolved` 时，该工单解除阻塞
- **前沿（Frontier）**：扫描 `.scratch/<effort>/issues/`，找出打开、未阻塞、未被认领的文件；编号最小者优先
- **认领**：动工前先写 `Status: claimed` 并保存
- **解决**：在 `## Answer` 标题下追加答案，写 `Status: resolved`，然后把一条上下文指针（要点 + 链接）追加到 `map.md` 的 Decisions-so-far 中
