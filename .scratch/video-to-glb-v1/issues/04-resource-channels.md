# 研究：SMPL-H 与 Pi4 权重的可用获取渠道

Type: research
Status: resolved
Blocked by: （无）

## Question

当前只有两个权重文件无法自动、稳定获取（其余全部可走 ModelScope）：

1. `assets/body_models/smplh/neutral/model.npz`：87,259,106 B；已记录镜像值 sha256 `a60a7e29d33f09ef1a6352907e2f485e161f471330ca40592764374063e751df`（HF `Tevior/smplh`，未与 MANO 官方比对）。**它是任何推理的硬依赖。**
2. `ckpts/pi4/model.safetensors`：1,995,767,812 B；许可 CC-BY-NC-4.0；HF `yyfz233/Pi4`，无 ModelScope 镜像。

在**不使用用户本人 HF / MANO 账号、不要求用户接受在线许可**的前提下，找出可用、可校验、可自动化的公开获取渠道；找不到时给出降级方案。

## Answer

**结论：两个文件都可「无账号、无在线许可」拿到；SMPL-H 本次已下载并校验落盘，Pi4 唯一来源是 HF，但按并行分块实测约 76 分钟可全量下载。详细记录见 [`research/resource-channels.md`](../research/resource-channels.md)（含渠道测试记录表、许可与复现脚本）。**

### 1. SMPL-H neutral `model.npz` — ✅ 已解决（已实测下载 + 校验）

- **渠道**：HF 社区镜像 `Tevior/smplh` 的 `neutral/model.npz`，经本机系统代理（v2ray `127.0.0.1:8080`）+ **30 路 512 KB Range 并行**分块下载（单连接仅 6–10 KB/s，并行近线性叠加），**6m38s** 拿到全量。
- **校验**：`size=87,259,106`、`sha256=a60a7e29d33f09ef1a6352907e2f485e161f471330ca40592764374063e751df`，**与工单记录值完全一致**；npz 结构逐字段验证通过：`v_template(6890,3)`、`J_regressor(52,6890)`、`weights(6890,52)`（行和=1）、`shapedirs(6890,3,16)`、`posedirs(6890,3,459)`、`kintree_table(2,52)`、`f(13776,3)`，与 `FlowHMR/flowhmr/core/bodymodels/smpl_skeleton.py` 的读取字段一一对应。
- **产物**：`engine/.downloads/smplh/neutral/model.npz`（副本 `/tmp/mocap-research/smplh/neutral/model.npz`）。注意 `engine/` 目前未被 `.gitignore` 覆盖（未 `git add`），运行时装包工单需补忽略。
- **备份渠道**：`RoninZYR/smplh`（同 sha256，无许可声明）；`vsadhu1/MotionGPT-smpl-models` 的 `smplh/smplh.tar.xz`（113,231,292 B / sha256 `46d5b868…`，与 Tevior 的官方 AMASS 扩展包字节一致）。
- **不可用渠道**：`hf-mirror.com` 现 308 重定向到 huggingface.co（已不是镜像）；`aifasthub.com` 307 同理；`hf-mirror.net` 内容真但更慢（作备份）；MANO 官方站返回登录页（需账号+接受许可，**违反本工单约束**）；ModelScope 无 SMPL-H repo（6 个候选 ID 全 404，其搜索 API 不可用）；GitHub/Gitee 无公开副本；FlowHMR-Windows 便携 ZIP（694 MB，16,827 条目）经 Range 解析确认**不含** body model/权重。

### 2. Pi4 `model.safetensors` — ⚠️ 可得但慢；无国内镜像

- **唯一来源**：HF `yyfz233/Pi4`（非 gated，CC-BY-NC-4.0）。已用 Range 验证：`x-linked-size=1,995,767,812`、`X-Linked-ETag` = sha256 `fefacac1fb3d23d33c628c41f40d3ce3be98ca064c271948371805db7b5a0e69`、文件头为合法 safetensors（`PW` + JSON metadata）。
- **下载可行性实测**：40 路 × 1 MB = 315 KB/s（≈102 min）；**64 路 × 512 KB = 429 KB/s（≈76 min）**。结论：**不算阻塞**——建议运行时准备工单后台并行下载（脚本见研究文档 §6），不阻塞其它工作；下载后校验 sha256 再启用 `pi4`。
- **不存在**：ModelScope 转存（`AI-ModelScope/Pi4`、`AI-ModelScope/yyfz233--Pi4`、`yyfz/Pi4`、`OpenDataLab/Pi4` 等 7 个候选全 404）；OpenXLab / Gitee / WiseModel / GitHub releases 均无。

### 3. Pi4 降级方案（若最终不下 Pi4）

| 方案 | 获取 | 能力 | 结论 |
|---|---|---|---|
| `--camera vggt` | ✅ **ModelScope `facebook/VGGT-Omega`，18.4 MB/s，4.1 分钟**；`X-Linked-Etag` = pinned sha256 `c02da418…`（4,576,706,117 B，与上游字节一致） | 动态相机（学习式），质量接近 Pi4 | **首选替代**。但 4090 上必须 `--camera_interval 10`（A100 interval=1 峰值 31.69 GiB；interval=10 为 17.22 GiB），需实测显存并可降 `--sam_chunk_size 8/4` |
| `--camera simplevo` | ✅ 仅需 `pycolmap`（阿里云 PyPI 有 cp311 manylinux wheel） | **仅累积相对旋转、无平移/尺度**（代码事实：只更新 rotation），固定 24 mm 焦距，`interval` 强制 8，匹配失败时保持上一帧旋转 | 只适合原地旋转/近似固定机位；运镜素材会错 → 仅兜底 |
| `--static_camera` | ✅ 无依赖 | 单位相机 + 默认内参 | 仅固定机位素材 |

- 切换相机后端会使 SAM 特征缓存失效（`camera_cache_suffixes`：vggt=`sam3d_feat.pt`，其余 `sam3d_feat_<mode>.pt`），多跑一次 SAM 特征即可，不影响正确性。
- **建议默认策略**：`pi4 就绪 → pi4`；否则 `vggt(--camera_interval 10)`；再否则 `simplevo`；最后 `static`（与 map.md 现行「否则 simplevo，否则 static」略有差异，供实现工单决策）。

### 4. 许可/归属

- **SMPL-H**：真实许可为 Max-Planck 非商业研究许可（禁商用、禁再分发）。`Tevior/smplh` 的 HF 卡片 `apache-2.0` 是上传者错误元数据，其仓库内 `LICENSE.txt` 就是官方 MANO/SMPL+H 许可全文 → 第三方无授权再分发；v1「本机自用、非商业」风险最低，但**不得再分发或对外服务**，README 需写明。
- **Pi4**：CC-BY-NC-4.0，从官方 HF 仓库直取，归属清晰，仅非商业。
- **VGGT-Omega**：HF 官方 `gated: manual`；ModelScope 镜像公开且字节一致（etag=sha256），属「绕过官方访问申请」——与 SAM3D 同样处理，本机自用可接受，需记录。
- 其它渠道（`hf-mirror.net` 等来源不明的镜像）不应作为默认渠道；所有镜像安装必须用 pinned sha256 校验。

### 5. 下一步动作（移交）

- 工单 05（运行时准备）：① 把已校验 SMPL-H 放到 `engine/assets/body_models/smplh/neutral/model.npz`；② 可选先下 VGGT-Omega（4 分钟）；③ 后台并行下载 Pi4（~76 min）并校验；④ 为 `engine/` 补 `.gitignore`。
- 复现命令、分块下载脚本、完整渠道测试记录表见 [`research/resource-channels.md`](../research/resource-channels.md)。

## Notes for the resolver

- 已知可用高速渠道：ModelScope（约 11–14 MB/s，`X-Linked-Etag` 即 sha256）；阿里云 PyPI / pytorch-wheels；GitHub raw / api.github.com 小文件可用。HF 官方与 `hf-mirror.com` 当日仅约 7.6 KB/s–超时，但**带宽是变量，执行前复测**。
- 可尝试：ModelScope 搜索（模型/数据集，含社区转存）、OpenXLab、Gitee / WiseModel、GitHub releases 或仓库内资源、论文项目页 / Google Drive / OneDrive 直链、`hf-mirror` 断点续传 / 分块重试、`hf_transfer`；也检查本机是否已有副本（`~/.cache`、`/home/beargod/projects`）。
- 下载 SMPL-H（≤100 MB）可用于完整校验 sha256 并确认可解码为 `(6890, 3)` 的 `v_template` 等字段；Pi4（1.86 GB）只允许范围请求验证可下载与文件头，完整下载留给运行时准备工单。
- 降级方案也要给结论：`--camera simplevo`（CPU 估相机旋转，需 `pycolmap`）能否完全替代 Pi4；`--camera vggt`（ModelScope 可下 4.58 GB，`vggt-omega` 子模块代码本地已有）作为动态相机备选的成本与风险；`--static_camera` 的适用范围。
- 记录每个来源的许可/归属信息，以及「第三方镜像 vs 官方 gated」的合规风险；最终建议必须可复制执行（URL + 命令 + 期望 sha256）。
- 产出：`research/resource-channels.md`；把结论写进本文件 `## Answer` 并把 `Status` 改为 `resolved`；不要修改 `FlowHMR/`。
