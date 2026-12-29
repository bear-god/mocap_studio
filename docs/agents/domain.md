# 领域文档

工程类技能在探索代码库时应如何消费本仓库的领域文档。

## 探索之前先读这些

- 仓库根的 **`GLOSSARY.md`**，或
- 仓库根的 **`GLOSSARY-MAP.md`**（若存在）：它指向每个上下文各一个 `GLOSSARY.md`，读完与当前主题相关的每一个。
- **`docs/adr/`**：读涉及即将改动区域的 ADR。在 multi-context 仓库中，还要看 `src/<context>/docs/adr/` 里各上下文自己的决策。

**这些文件不存在就静默跳过**：不要指出缺失，也不要主动提议创建。`/domain-modeling` 技能（经 `/grill-with-docs` 和 `/improve-codebase-architecture` 触达）会在术语或决策真正被敲定时按需创建它们。

## 文件结构

本仓库是 **single-context**：

```
/
├── GLOSSARY.md
├── docs/adr/
│   ├── 0001-xxx.md
│   └── 0002-xxx.md
└── ...

（若根目录将来出现 `GLOSSARY-MAP.md`，即说明已变为 multi-context：先读那张地图，
再读各上下文自己的 `GLOSSARY.md` 与 `src/<context>/docs/adr/`。）
```

## 使用术语表（glossary）的词汇

产出需要命名领域概念（issue 标题、重构提案、假设、测试名）时，使用 `GLOSSARY.md` 中定义的术语，禁止漂移到术语表明确避免的同义词。

需要的概念不在术语表里时，有两种可能：项目未使用该语言（重新考虑），或术语表存在缺口（记录下来交给 `/domain-modeling`）。

## 标出 ADR 冲突

产出与既有 ADR 相矛盾时，必须明确指出来，并说明重开讨论的理由，不得悄悄覆盖：

> _与 ADR-0007（事件溯源订单）冲突，但值得重开，因为……_
