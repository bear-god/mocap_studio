# AGENTS.md

本文件为在此仓库中工作的 AI 编码代理提供指引。与用户交互使用简体中文。

## 项目定位

本项目基于开源项目 [FlowHMR](https://github.com/flowhmr/flowhmr) 进行二次开发，目标是构建更方便的**视频 → 人物骨骼**生产线：把一段普通视频变成可直接使用的三维人体动作，并送入下游工具链。

`FlowHMR/` 是指向上游 [flowhmr/flowhmr](https://github.com/flowhmr/flowhmr) 的 git submodule，固定在提交 `269e76ca`，作为不可随意改动的基线；克隆后先执行 `git submodule update --init FlowHMR`。新能力写在它之外，通过明确入口调用它。

## 遇到无法解决的问题时

先参考 [FlowHMR-Windows](https://github.com/xiaoerofficial021-collab/FlowHMR-Windows)：

<https://github.com/xiaoerofficial021-collab/FlowHMR-Windows>

本地已经克隆过一份代码，位于 /home/beargod/projects/FlowHMR-Windows。可以直接在这里获取相关信息。

这是一个面向 Windows 平台的社区移植/集成实现，上游 README 在「Windows extensions」一节中推荐过它。在 Windows 环境适配、依赖打包、导出链路上它可能已有现成答案。

参考时注意它是**衍生实现**而非上游：其中的改动不能直接当作 FlowHMR 的上游行为，引用前先确认对应的上游代码（`FlowHMR/` 子模块内的上游代码）是怎么写的。

## Agent skills

### Issue tracker

Issue 与规格以 GitHub Issues 存放（使用 `gh` CLI）；历史 `.scratch/` 仅作只读参考。见 `docs/agents/issue-tracker.md`。

### Triage labels

五个标准 triage 角色，标签字符串即角色名。见 `docs/agents/triage-labels.md`。

### Domain docs

Single-context：仓库根一个 `GLOSSARY.md` 加 `docs/adr/`。见 `docs/agents/domain.md`。
