# AGENTS.md

本文件为在此仓库中工作的 AI 编码代理提供指引。与用户交互使用简体中文。

## 项目定位

本项目基于开源项目 [FlowHMR](https://github.com/flowhmr/flowhmr) 进行二次开发，目标是构建更方便的**视频 → 人物骨骼**生产线：把一段普通视频变成可直接使用的三维人体动作，并送入下游工具链。

`FlowHMR/` 是 vendored 的上游快照（`269e76ca`，无 `.git`），作为不可随意改动的基线；新能力写在它之外，通过明确入口调用它。

## 遇到无法解决的问题时

先参考 [FlowHMR-Windows](https://github.com/xiaoerofficial021-collab/FlowHMR-Windows)：

<https://github.com/xiaoerofficial021-collab/FlowHMR-Windows>

这是一个面向 Windows 平台的社区移植/集成实现，上游 README 在「Windows extensions」一节中推荐过它。在 Windows 环境适配、依赖打包、导出链路上它可能已有现成答案。

参考时注意它是**衍生实现**而非上游：其中的改动不能直接当作 FlowHMR 的上游行为，引用前先确认对应的上游代码（`FlowHMR/` 内的快照）是怎么写的。
