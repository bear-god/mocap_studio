# AGENTS.md

面向 AI 编码助手 / 协作者的仓库指引。与用户交互使用简体中文。

## 项目定位

本项目基于开源项目 [FlowHMR](https://github.com/flowhmr/flowhmr) 进行二次开发，目标是构建更方便的**视频 → 人物骨骼**生产线：把一段普通视频变成可直接使用的三维人体动作，并送入下游工具链。

`FlowHMR/` 是指向上游 [flowhmr/flowhmr](https://github.com/flowhmr/flowhmr) 的 git submodule，固定在提交 `269e76ca`，作为不可随意改动的基线；克隆后先执行 `git submodule update --init FlowHMR`。新能力写在它之外，通过明确入口调用它。

## 遇到无法解决的问题时

先参考 [FlowHMR-Windows](https://github.com/xiaoerofficial021-collab/FlowHMR-Windows)：

<https://github.com/xiaoerofficial021-collab/FlowHMR-Windows>

本地已经克隆过一份代码，位于 /home/beargod/projects/FlowHMR-Windows。可直接在这里获取相关信息。

这是一个面向 Windows 平台的社区移植/集成实现，上游 README 在「Windows extensions」一节中推荐过它。在 Windows 环境适配、依赖打包、导出链路上它可能已有现成答案。

参考时注意它是**衍生实现**而非上游：其中的改动不能直接当作 FlowHMR 的上游行为，引用前先确认对应的上游代码（`FlowHMR/` 子模块内的上游代码）是怎么写的。

## 构建与提交

常用命令、工具链与提交前检查见 [docs/agents/development.md](./docs/agents/development.md)；提交前必须跑通对应检查。

## 约定

- 注释与沟通主要使用中文。
- 运行期文本、日志与诊断消息使用英文 ASCII，见[注释规范](./docs/comment-convention.md#运行期文本)。
- 文档遵循[文档结构规范](./docs/doc-structure.md)与[文档写作规范](./docs/doc-writing.md)。
- 注释遵循[注释规范](./docs/comment-convention.md)。
- 术语与 [GLOSSARY.md](./GLOSSARY.md) 一致；探索代码、输出 issue、重构提案、假设与测试名时使用术语表定义的中文名与代码标识符；新增术语先登记术语表。
- 提交信息遵循 [Git 提交规范](./docs/git-commit-convention.md)。
- 删改 `docs/` 中的内容时避免否定式补丁表述，详见[文档写作规范](./docs/doc-writing.md)。
- 临时文件允许写入 `tmp/`。

## Agent skills

issue 与 spec、分诊标签与领域文档的约定见 [docs/agents/README.md](./docs/agents/README.md)。
