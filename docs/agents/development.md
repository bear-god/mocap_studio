# 开发环境与命令

本页记录仓库的常用命令与验证流程；`engine/` 的完整准备步骤见[推理运行时准备](../setup.md)。

## 运行时准备

```bash
git submodule update --init FlowHMR
python scripts/provision.py
python scripts/smoke.py
```

只执行部分步骤或查看状态：

```bash
python scripts/provision.py --only venv
python scripts/provision.py --check
python scripts/smoke.py --only M4,M6
python scripts/smoke.py --list
```

## 测试环境

GLB 导出器测试使用 Python 3.11 与 `numpy<2`：

```bash
uv venv --python 3.11 .venv
uv pip install --python .venv/bin/python "numpy<2" pytest
```

## 测试命令

一条命令完成环境检查、构建、单元测试、真实 Shell 与 Worker 端到端闭环、GLB/Blender 验收与清理：

```bash
./scripts/acceptance.sh
```

产物（`summary.md`、`summary.json`、截图、GLB、参考 npz 与日志）写入 `output/acceptance/`。

GLB 导出器单测使用合成 body model 与合成动作，无需 GPU 或权重：

```bash
.venv/bin/python -m pytest tests/ -q
```

Khronos glTF-Validator 检查：

```bash
(cd tests && npm install)
.venv/bin/python -m pytest tests/ -q -k validator
```

Blender 无头验收：

```bash
python tests/make_blender_fixture.py output/glb_check
blender -b --factory-startup --python-exit-code 1 \
    -P worker/glb/validate_glb_blender.py -- \
    output/glb_check/synthetic.glb --reference output/glb_check/reference.npz
```

真实 Shell 与 Worker Playwright 用例（需先启动 Shell）：`cd web && MOCAP_E2E_BASE_URL=http://127.0.0.1:8787 pnpm test:e2e:real`。

契约 fixtures 校验：

```bash
python3 docs/spec/fixtures/validate.py
```

导出器体积与耗时基准：

```bash
.venv/bin/python tests/bench_glb.py
```

## 控制台输出

AI 执行命令时禁止将完整控制台输出直接读入上下文，按以下方式截取：

- 输出可能较长时重定向到 `tmp/` 下的文件，再用 `rg` 或 `Select-String` 检索关键行，或只读需要的行段。
- 使用管道截断输出，例如 `... 2>&1 | tail -n 50` 或 `... 2>&1 | Select-Object -Last 50`。
- 优先使用精简输出：`git status --short`、`pytest tests/ -q`；只查询错误与失败摘要。
- 测试失败只读失败摘要与失败用例。
- 长日志只读摘要或关键字段检索。

## 提交前检查

- 契约文档或 fixtures 改动：执行 `python3 docs/spec/fixtures/validate.py`，确认输出 `OK`。
- 代码改动：执行 `.venv/bin/python -m pytest tests/ -q`，确认全部通过。
- 文档与提交信息：遵循[文档写作规范](../doc-writing.md)与 [Git 提交规范](../git-commit-convention.md)。
