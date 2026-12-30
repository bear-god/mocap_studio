# 架构决策记录

本目录按编号记录架构决策。新增记录取下一个四位编号，文件名使用 `NNNN-<slug>.md`，标题使用 `# NNNN <名词短语>`。

| 记录 | 决策 |
|---|---|
| [0001-rust-shell-python-worker.md](./0001-rust-shell-python-worker.md) | 推理留在 Python Worker，Rust 承担外壳 |
| [0002-pure-python-glb-export.md](./0002-pure-python-glb-export.md) | GLB 由纯 Python 手写生成 |
| [0003-glb-skinning-top4.md](./0003-glb-skinning-top4.md) | GLB 蒙皮保留 top-4 并重归一化 |
| [0004-camera-backend-resolution.md](./0004-camera-backend-resolution.md) | 相机后端采用冻结契约解析链 |
