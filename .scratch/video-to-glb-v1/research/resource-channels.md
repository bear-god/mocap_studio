# SMPL-H 与 Pi4 权重的可用获取渠道（实测）

> 工单：[`04-resource-channels.md`](../issues/04-resource-channels.md) ｜ 日期：2026-12-05 ｜ 环境：Arch / RTX 4090
> 约束：不使用用户本人 HF / MANO 账号，不要求用户在线接受许可；v1 仅本机自用。
> 本文件所有「实测」结论均为本次真机跑出，命令与输出见文内。

## 0. TL;DR（结论）

| 资源 | 结论 | 渠道 | 校验 |
|---|---|---|---|
| **SMPL-H neutral `model.npz`（87,259,106 B）** | ✅ **已拿到并校验通过**（本次已下载，未依赖任何账号） | HF 社区镜像 `Tevior/smplh`，经本机系统代理（v2ray `127.0.0.1:8080`）+ **30 路 512 KB 分块并行**，6m38s | sha256 = `a60a7e29d33f09ef1a6352907e2f485e161f471330ca40592764374063e751df` ✅；npz 结构校验通过（见 §5） |
| **Pi4 `model.safetensors`（1,995,767,812 B）** | ⚠️ **没有国内镜像/快速渠道**，但**可以下载**：HF 唯一来源 + 64 路并行约 **429 KB/s → 全量约 76 分钟** | 仅 HF `yyfz233/Pi4`（LFS，Range 可用）；ModelScope / OpenXLab / Gitee / GitHub releases 均无转存 | 已用 Range 验证：size `1,995,767,812`、`X-Linked-ETag` = sha256 `fefacac1fb3d23d33c628c41f40d3ce3be98ca064c271948371805db7b5a0e69`、文件头是合法 safetensors |
| Pi4 的降级方案 | `--camera vggt` **可自动获取**（ModelScope 18.4 MB/s，字节一致）；`simplevo` / `static` 为轻量兜底 | ModelScope `facebook/VGGT-Omega` | `X-Linked-Etag` = pinned sha256 `c02da418…` ✅（4,576,706,117 B 的 `vggt_omega_1b_512.pt`） |

**决策建议一句话**：v1 运行时准备阶段**先用后台并行下载把 Pi4 也拿下来（约 1–1.5 小时，不阻塞开发）**；若时间/带宽不允许，先用 `--camera vggt --camera_interval 10`（权重 4.58 GB，ModelScope 4 分钟下完）替代 `simplevo`，`simplevo`/`static` 只作最后兜底。SMPL-H 直接用下述命令/或本地已放好的文件。

---

## 1. 本机现状排查（廉价优先）

| 位置 | 结果 |
|---|---|
| `~/.cache/huggingface`、`~/.cache/modelscope` | **不存在**（无历史下载缓存） |
| `~/.cache/uv` | 7.1 GB 存在（依赖可复用，与权重无关） |
| `~/.cache/torch` | 2.7 MB（dinov3 hub 缓存，见 env-provisioning R4） |
| `~/projects`、`~/tmp`、`~/Downloads`、`/tmp` | 只有**同名脚本**（`smplh2fbx.py`、`smpl_skeleton.py`、`smplh_data.py` 等），**没有** `model.npz` / Pi4 `.safetensors` |
| `~/projects/FlowHMR-Windows/` | `models/` 目录只有 `README.md`；无权重文件 |
| `~/projects/mocap_studio.prewipe-backup/LOCAL_SETUP.md` | 记录了上次成功路线（`Tevior/smplh`、`hf-mirror.com` 6–20 MB/s），**不含文件本身** |
| **本次新增** | ✅ `/home/beargod/projects/mocap_studio/engine/.downloads/smplh/neutral/model.npz`（已校验，见 §5）；`/tmp/mocap-research/smplh/neutral/model.npz` 备份一份 |

**FlowHMR-Windows 的 release / 便携包是否含 body model？→ 不含。**
- GitHub API `releases/latest`（`windows-v0.4.2`）资产清单：`FFmpeg-9.0.2-Source.tar.gz`、`FlowHMR-Windows-Source.zip`、`-Update.json`、`.patch`、`FlowHMR-Windows.zip`（694,102,235 B）、`README-Windows.md`、`SHA256SUMS.txt`——**没有任何权重资产**。
- 用 HTTP Range 拉了便携 ZIP 的尾部 EOCD + 中央目录（16,827 个条目，1,863,103 B）并完整解析：包含 `FlowHMR/runtime/Lib/site-packages/**`（内嵌 Python 环境）、`flowhmr/model_sources.py`、`runtime_vggt_camera.py`、`third_party/vggt-omega/**` 源码；**没有** `body_models/smplh/neutral/model.npz`、没有任何 `.safetensors`/`.ckpt` 权重，也没有 Pi4 后端（`runtime_camera_backends`、`setup_pi4` 条目数均为 0，Windows 版根本没有 Pi4 代码路径）。
- 该仓库 `models/README.md` 亦明确：公开模型由程序按需下载，**需要登录的官方包（MANO/SMPL-H）必须手动下载**。

---

## 2. 网络事实（决定一切的前提）

- 本机**无直连国际网络**：`--noproxy '*'` 访问 huggingface.co（v4/v6）均 15 s 超时。
- 唯一出口是系统 v2ray：HTTP `127.0.0.1:8080`、SOCKS5 `127.0.0.1:1080`，单 outbound（vmess → `47.245.108.160:1080`，`/etc/v2ray/config.json`）。其余 `vpoint_*.json` 只是本地 freedom 配置，不能提速。
- **单连接约 6–10 KB/s；并行连接近似线性叠加**。这是本次所有下载策略的基础。
- 国内渠道（ModelScope、阿里云 PyPI、GitHub API/raw、阿里云 CDN）走直连，MB/s 级。

---

## 3. 渠道测试记录表

### 3.1 SMPL-H neutral `model.npz`（目标：87,259,106 B / sha256 `a60a7e29…3e751df`）

| # | URL / 渠道 | HTTP | 实测 | 大小 / 校验 | 结论 |
|---|---|---|---|---|---|
| 1 | `https://huggingface.co/Tevior/smplh/resolve/main/neutral/model.npz`（单连接） | 206 | 1 MB / 40 s ≈ **9.1 KB/s** | — | 单连接不可用 |
| 2 | 同上，**30 路 × 512 KB Range 并行** | 206×167 | **87,259,106 B / 6m38s ≈ 220 KB/s** | sha256 ✅ 完全一致 | ✅ **采用**（本次已下载并校验） |
| 3 | `https://huggingface.co/api/models/Tevior/smplh?blobs=true` | 200 | 1.6 s（JSON） | 列出 `neutral/model.npz` lfs.size=87,259,106、sha256=`a60a7e29…`；另有 `smplh.tar.xz` 113,231,292 B / sha256 `46d5b868…`、`male|female/model.npz`、`SMPLH_MALE/FEMALE.pkl` | ✅ 元数据可用（廉价探测手段） |
| 4 | `https://hf-mirror.com/...`（曾用镜像） | 308 | 重定向到 `huggingface.co`，随后极慢 | — | ⛔ **已不再是镜像**（当天实测） |
| 5 | `https://aifasthub.com/...` | 307 | 重定向到 `huggingface.co`，≈8 KB/s | — | ⛔ 不是镜像 |
| 6 | `https://hf-mirror.net/...` | 206 | 16 路并行 101 KB/s（单连接 ≈12 KB/s）；Range 可用 | 4,150,429 B 前缀 sha256 与真值**逐字节一致** | ⚠️ 真实镜像但比代理直连更慢，仅作备份（运营商/来源不透明） |
| 7 | `https://download.is.tue.mpg.de/download.php?domain=mano&resume=1&sfile=smplh.tar.xz` | 200 | 返回 **text/html 登录页**（Set-Cookie PHPSESSID），无文件体 | — | ⛔ 官方站需账号 + 接受 MANO 许可，**违反本工单约束** |
| 8 | ModelScope 精确 ID 探测：`Tevior/smplh`、`AI-ModelScope/smplh`、`AI-ModelScope/Tevior--smplh`、`iic/smplh`、`zkwang2001/smplh`、`AI-ModelScope/SMPL-H` | 404 | — | — | ⛔ 无镜像 |
| 9 | ModelScope 搜索 API | 404/503 | `/api/v1/dolphin/models`、`.../models/search`、`/api/v1/search*` 等 12 个候选路径均 404/503；`/api/v1/dolphin/datasets` 可用但不支持按名过滤 | — | ⚠️ **无法程序化搜索 ModelScope**；改以精确 ID 探测 + 外部搜索引擎交叉验证 |
| 10 | GitHub repo 搜索 `q=smplh`（API） | 200 | 19 个仓库，均不带 body model（`RuiqingTang/SMPLH2VMD/models` 只有 `.vmd`；`keatonkraiger/SMPL_2_Python3` 只给官方 gated 链接） | — | ⛔ 无公开 87 MB npz |
| 11 | Gitee API `search/repositories?q=smplh` | 200 | 返回 `[]`（未认证搜索不可用） | — | ⛔ 无结果 |
| 12 | 备份镜像：`RoninZYR/smplh`（HF） | 200 | API 显示 `SMPLH_NEUTRAL.npz` 87,259,106 B、**sha256 同为 `a60a7e29…`** | 字节等价、无 LICENSE/README | ⚠️ 可作第二来源 |
| 13 | 备份镜像：`vsadhu1/MotionGPT-smpl-models`（HF） | 200 | `smplh/smplh.tar.xz` 113,231,292 B / sha256 `46d5b868…` **与 Tevior 完全一致**（即官方 AMASS 扩展包原件）；`smplh/SMPLH_NEUTRAL.npz` 39,708,959 B / sha256 `42969b34…`（**不同字节**，float32、16 betas 的转换版） | — | ⚠️ 作为 `smplh.tar.xz` 的交叉校验来源；39 MB 版未采用 |

**采用命令（可复制）**：见 §6 通用分块下载器，`URL` 换成 `Tevior/smplh` 的 `neutral/model.npz`，`SZ=87259106 CHUNK=524288 CONC=30`。

### 3.2 Pi4 `model.safetensors`（目标：1,995,767,812 B / sha256 `fefacac1…5a0e69`）

| # | URL / 渠道 | HTTP | 实测 | 结果 | 结论 |
|---|---|---|---|---|---|
| 1 | `https://huggingface.co/api/models/yyfz233/Pi4?blobs=true` | 200 | 1.2 s | `gated:False`、`license:cc-by-nc-4.0`、`model.safetensors` lfs.size=**1,995,767,812**、sha256=`fefacac1fb3d23d33c628c41f40d3ce3be98ca064c271948371805db7b5a0e69`、repo commit `59f307317fb630c9c5a5aa635038d98ed106aaf5` | ✅ 元数据确认 |
| 2 | `.../resolve/main/model.safetensors`，`Range: bytes=0-1023` | 206 | 5.4 s | 响应头 `x-linked-size: 1995767812`、`x-linked-etag:"fefacac1…"`、`accept-ranges: bytes`；文件头 `50 57 02 00 00 00 00 00` + JSON `{"__metadata__":{"format_version":"3","source_sha256":…` → **合法 safetensors** | ✅ 可 Range、可校验、文件类型正确 |
| 3 | 同上，**40 路 × 1 MB 并行**（91 s） | 206 | 29,423,739 B / 91 s = **315 KB/s** | 推算全量 **≈102 min** | ⚠️ 可行但慢 |
| 4 | 同上，**64 路 × 512 KB 并行**（76 s） | 206 | 33,355,148 B / 76 s = **429 KB/s** | 推算全量 **≈76 min** | ✅ **推荐的后台下载方式** |
| 5 | ModelScope 精确 ID 探测：`AI-ModelScope/Pi4`、`AI-ModelScope/yyfz233--Pi4`、`yyfz/Pi4`、`OpenDataLab/Pi4`、`Shanghai_AI_Laboratory/Pi4`、`shanghai_ai_laboratory/Pi4`、`AI-ModelScope/Pi3X` 等 | 404 | — | — | ⛔ **无 ModelScope 转存** |
| 6 | GitHub `yyfz/Pi4` README（raw 200）；文章/公告 | — | — | 权重只指向 HF `yyfz233/Pi4`；无 Release 权重资产 | ⛔ 无 GitHub 渠道 |
| 7 | `yyfz233/Pi3X`（HF） | 200 | 5,440,325,620 B 的 `model.safetensors` | 与 Pi4 是**不同模型**（5.44 GB），不能替代 | ⛔ 不可用 |
| 8 | OpenXLab / Gitee / WiseModel | — | 搜索 302/404，未发现转存 | — | ⛔ 无 |

### 3.3 VGGT-Omega（Pi4 的动态相机替代）

| # | URL / 渠道 | HTTP | 实测 | 校验 | 结论 |
|---|---|---|---|---|---|
| 1 | `https://www.modelscope.cn/models/facebook/VGGT-Omega`（API `repo/files`） | 200 | 0.44 s | 文件清单含 `vggt_omega_1b_512.pt` **4,576,706,117 B**、`vggt_omega_1b_416_reproduce.pt` 4,576,703,488 B、`vggt_omega_1b_256_text.pt` 5,399,490,950 B | ✅ 公开 |
| 2 | `.../resolve/master/vggt_omega_1b_512.pt`，10 MB Range | 206 | 10,485,760 B / 0.57 s = **18.4 MB/s** | 响应头 `X-Linked-Etag: c02da418b18bb01d0392598d3f6147366bcde1bb70fd08a5e3bf7925b0667934` = `FlowHMR-Windows/flowhmr/model_sources.py` 里 pinned 的 sha256 ✅ | ✅ **全量约 4.1 分钟** |
| 3 | HF `facebook/VGGT-Omega` API | 200 | `gated: manual`（官方需申请访问） | 同文件 lfs.sha256 与上一致 | ⛔ 官方 gated；ModelScope 是其字节一致的公开镜像 |

### 3.4 其它基础设施

| 目标 | 实测 | 结论 |
|---|---|---|
| `api.github.com`（JSON） | 快速（首次 repo search 9.5 s，后续 1–2 s） | ✅ 可用于 `setup_pi4_camera.py`（13 个代码文件） |
| `raw.githubusercontent.com`（README 等小文件） | 3.7 s / 1.5 KB | ✅ |
| GitHub Release 资产 Range | **后缀 Range `bytes=-65536` 返回 501**；绝对 Range 可用，但高峰期约 1.6–9 KB/s | ⚠️ 仅用于小探测（本次用 1.86 MB 中央目录验证便携包内容） |
| 阿里云 PyPI `pycolmap` | 200；有 `cp311-manylinux_2_28_x86_64` wheel（4.2.1 / 4.3.0.dev0） | ✅ `simplevo` 依赖可装 |
| 清华/上交/南大/中科大 HF 镜像 | `hugging-face/` 路径均 404 | ⛔ 不提供 HF 镜像 |

---

## 4. 许可与归属（重要）

| 资源 | 真实许可 | 本渠道的许可风险 |
|---|---|---|
| SMPL-H（`model.npz` / `smplh.tar.xz`） | **Max-Planck（MPI/MPG）SMPL+H 非商业研究许可**：禁止任何商业用途、禁止再分发、需接受 MANO 站点条款（官方 `mano.is.tue.mpg.de` 登录 + license 才能下载） | 来源是**第三方无授权再分发镜像**（`Tevior/smplh` 为 2025-11-11 自动上传，HF 卡片 `license: apache-2.0` 是上传者随意填的**错误元数据**；其仓库内 `LICENSE.txt` 实际就是官方 MANO/SMPL+H 许可全文）。`RoninZYR/smplh`（2026-04 上传）无任何 LICENSE/README；`vsadhu1` 同样无许可声明。→ **SMPL-H 的许可义务不因镜像而消失**；v1「本机自用、非商业」合规压力最小，但**不得再分发或对外提供服务**，README 需写明。 |
| Pi4 `model.safetensors` | **CC-BY-NC-4.0**（HF 模型卡明确）；仓库 license 目录还包含 APACHE-2.0 / DINOV3 / SAM2 / THREE / PI3 / MOGE / DepthAnythingV2 等第三方许可 | 从官方 HF 仓库直接下载，无 gated、无需账号 → 许可/归属清晰；**仅非商业**。 |
| VGGT-Omega（若采用） | HF `facebook/VGGT-Omega` = `gated: manual`，`license: other`（Meta 条款） | ModelScope `facebook/VGGT-Omega` 是**公开、字节一致**的镜像（`X-Linked-Etag` = 上游 sha256），但**绕过了官方访问申请**——与 SAM3D 的情况相同，属于「技术可行、合规需用户确认」；本机自用风险低，README 需列明。 |
| FlowHMR 权重 / SAM3D / YOLO26 | 同一前序研究（`env-provisioning.md` §5）：FlowHMR 权重非商业、SAM3D gated→ModelScope 镜像、YOLO26 AGPL-3.0 | 同上；本工单不改变该结论。 |

> 供应链提示：`hf-mirror.net`（非 `hf-mirror.com`）内容虽逐字节验证一致，但运营者不明、无公开说明，**不建议**作为主渠道；本次仅作测速记录。同理，所有镜像渠道在正式安装时都必须用 pinned sha256 校验（本次 SMPL-H 已做）。

---

## 5. SMPL-H 下载与校验记录（已完成的产物）

**产物**
- `/home/beargod/projects/mocap_studio/engine/.downloads/smplh/neutral/model.npz`（87,259,106 B，sha256 见下）
- 副本：`/tmp/mocap-research/smplh/neutral/model.npz`；分块缓存 `/tmp/mocap-research/smplh_chunks/`（167 × 512 KB）

**sha256**
```
a60a7e29d33f09ef1a6352907e2f485e161f471330ca40592764374063e751df  model.npz
```
与工单/`env-provisioning.md` §3 记录值**完全一致**。

**npz 结构校验**（系统 `python3` 3.14 + numpy 2.5，未安装新包）：

```
keys: ['J','J_regressor','J_regressor_prior','bs_style','bs_type','f','kintree_table',
       'posedirs','shapedirs','v_template','weights','weights_prior']
v_template   (6890, 3)   float64   ✓
J_regressor  (52, 6890)            ✓   (SMPL-H 52 关节)
weights      (6890, 52)            ✓   行和 min=max=1.0
shapedirs    (6890, 3, 16)         ✓   16 betas（AMASS 扩展版，符合 FlowHMR betas=(1,16)）
posedirs     (6890, 3, 459)        ✓   9×51 = 52 关节 SMPL-H
kintree_table(2, 52)               ✓
f            (13776, 3)            ✓
bs_type=lrotmin  bs_style=lbs
```
- 与 `FlowHMR/flowhmr/core/bodymodels/smpl_skeleton.py` 的读取字段逐一对应：`SMPLSkeleton` 读 `J_regressor / shapedirs / v_template / kintree_table`（可选 `hands_meanl/r`），`SMPLMesh` 另读 `f / posedirs / weights`，全部存在；`J` 字段是旧版 (24,3)，FlowHMR 用 `J_regressor @ v_template` 自算，不影响。
- `Tevior/smplh/info.txt` 原文：「SMPLH gender specific models with **extended shape parameters (16 instead of original 10)**. The head vertices are also locked… initially intended to be used in project **AMASS**」——与工单要的 `smplh_amass_neutral` 完全对应。
- 旁证：`smplh.tar.xz`（113,231,292 B）在 `Tevior/smplh` 与 `vsadhu1/MotionGPT-smpl-models` 两个互不相关仓库中 sha256 相同（`46d5b868…`），说明上游是同一份 MANO 官方包。

**待办（不属本工单）**：`engine/` 目前**没有被 `.gitignore` 覆盖**，`git status` 会显示 `engine/.downloads/smplh/neutral/model.npz`。本次未 `git add`；运行时准备工单应把 `engine/` 加入忽略规则（或在 `engine/` 布局落地时统一处理）。

---

## 6. 通用分块并行下载器（本次实际使用，可复用到 Pi4）

放任意路径执行；依赖只有 `bash` + `curl`。原理：系统代理只限制单连接，分块并行可线性叠加。

```bash
#!/usr/bin/env bash
# fetch_parallel.sh — HTTP Range 分块并行下载 + 组装
# 用法: URL=... SIZE=... SHA256=... OUT=/path/file CHUNK=524288 CONC=32 ./fetch_parallel.sh
set -euo pipefail
: "${URL:?}" "${SIZE:?}" "${OUT:?}"
CHUNK="${CHUNK:-524288}"; CONC="${CONC:-32}"
PARTS="${PARTS:-${OUT}.parts}"
mkdir -p "$PARTS"
N=$(( (SIZE + CHUNK - 1) / CHUNK ))

chunk() {
  local i=$1 off=$(( $1 * CHUNK )) end=$(( $1 * CHUNK + CHUNK - 1 ))
  [ $end -ge $SIZE ] && end=$(( SIZE - 1 ))
  local want=$(( end - off + 1 ))
  local f; f=$(printf '%s/%06d.part' "$PARTS" "$i")
  [ -f "$f" ] && [ "$(stat -c%s "$f")" = "$want" ] && return 0
  for a in 1 2 3 4 5 6; do
    curl -sL --max-time 1800 --connect-timeout 30 -r "${off}-${end}" "$URL" -o "$f.tmp" || true
    if [ -f "$f.tmp" ] && [ "$(stat -c%s "$f.tmp")" = "$want" ]; then mv "$f.tmp" "$f"; return 0; fi
    rm -f "$f.tmp"; sleep $(( a * 2 ))
  done
  echo "FAILED chunk $i" >&2; return 1
}
export -f chunk CHUNK SIZE PARTS URL
seq 0 $(( N - 1 )) | xargs -P "$CONC" -n 1 bash -c 'chunk "$@"' _

cat $(for i in $(seq 0 $((N-1))); do printf '%s/%06d.part ' "$PARTS" "$i"; done) > "$OUT"
if [ -n "${SHA256:-}" ]; then
  echo "$SHA256  $OUT" | sha256sum -c -
fi
```

**SMPL-H 实测参数**：`SIZE=87259106 SHA256=a60a7e29d33f09ef1a6352907e2f485e161f471330ca40592764374063e751df CHUNK=524288 CONC=30` →
`https://huggingface.co/Tevior/smplh/resolve/main/neutral/model.npz`，**6m38s 完成**。

**Pi4 建议参数**（未执行完整下载，仅按实测速率推算）：
`SIZE=1995767812 SHA256=fefacac1fb3d23d33c628c41f40d3ce3be98ca064c271948371805db7b5a0e69 CHUNK=524288 CONC=64` →
`https://huggingface.co/yyfz233/Pi4/resolve/main/model.safetensors`，**预计 76–100 分钟**（前台会拖慢其它下载，建议 `nohup`/后台跑）。

校验（下载后必做）：
```bash
sha256sum ckpts/pi4/model.safetensors   # 期望 fefacac1fb3d23d33c628c41f40d3ce3be98ca064c271948371805db7b5a0e69
python3 - <<'PY'
import json,struct
f="ckpts/pi4/model.safetensors"
with open(f,"rb") as fp:
    n=struct.unpack("<Q",fp.read(8))[0]; meta=json.loads(fp.read(n))
print("header bytes:",n,"tensors:",len(meta)-1,"fmt:",meta["__metadata__"]["format_version"])
PY
```

---

## 7. Pi4 降级方案评估（`--camera` 四选一）

代码事实来源：`FlowHMR/flowhmr/utils/perception_options.py`、`runtime_camera_backends.py`、`runtime_vggt_camera.py`、`docs/inference.md`、`docs/performance.md`。

### 7.1 对照表

| 方案 | 权重 | 获取 | 相机能力 | GPU/时耗 | 适用/局限 |
|---|---|---|---|---|---|
| `pi4`（上游默认） | 1.86 GB，HF only | ⚠️ 并行下载 ~76–100 min | **动态相机**：估计位姿 + **度量尺度** + 由 ray 拟合内参 | batch 随采样帧数线性增长（`np.stack` 后单次 forward）→ 4090 上长视频建议 `--camera_interval 8/10` | 质量最好；下载慢是唯一障碍 |
| `vggt` | 4.58 GB，**ModelScope 18.4 MB/s → ~4 min** | ✅ 可全自动 | **动态相机**（学习式多帧），不依赖 Pi4 | A100 300 帧 interval=1 峰值 **31.69 GiB**（4090 24 GB 必爆）；**interval=10 为 17.22 GiB**、额外约 2 s | 4090 上必须 `--camera_interval 10+`；与 SAM 叠加显存紧，需实测 `--sam_chunk_size 8/4` |
| `simplevo` | 无权重（`pycolmap`，阿里云 PyPI 有 cp311 wheel） | ✅ 可全自动 | **仅累积相对旋转**（`rotation = relative.rotation @ rotation`，平移始终为单位阵），固定 24 mm 焦距先验，`interval` 强制 8 | CPU（SIFT 半分辨率 + pycolmap 两视图），几乎不占显存 | 只适合**原地旋转/近似固定机位**；相机平移则世界坐标错误；匹配失败时会「保持上一帧旋转」累计漂移 |
| `static`（`--static_camera`） | 无 | ✅ | 单位相机 + 默认内参（`make_static_camera`） | 0.02 s | **仅固定机位**（三脚架）；手持/运镜素材会错误 |

> 缓存联动：`camera_cache_suffixes(mode)` → vggt 用 `sam3d_feat.pt`，pi4/simplevo/static 用 `sam3d_feat_<mode>.pt`。**切换相机后端会使特征缓存失效**，需多跑一次 SAM 特征（151 帧约 +20 s），不是正确性问题。

### 7.2 结论

1. **动态相机质量排序：pi4 ≈ vggt > simplevo ≫ static**。simplevo/static 只是"能跑通"的兜底，不满足「视频 → 人物骨骼」对运镜素材的预期。
2. **Pi4 不应被判定为"不可得"**：64 路并行 429 KB/s、约 76 分钟可全量拿到（本会话已用同法成功下载 SMPL-H 87 MB，验证了通道和脚本）。建议运行时准备工单**后台并行下载 Pi4**，期间不阻塞其它工作；下载完成→校验 sha256→自动启用 `pi4`。
3. 若 Pi4 下载被放弃：**用 `vggt` 而不是 `simplevo` 作默认降级**（ModelScope 4 分钟、字节一致、动态相机质量接近）；唯一代价是 4090 上必须 `--camera_interval 10`（甚至 15–20），以及需要 `third_party/vggt-omega` 代码（本地已与上游 pinned SHA 一致）。
4. `simplevo` 作为「无 GPU 显存 / 无 VGGT 代码 / 快速验证」兜底；`static` 只在素材确实固定机位时使用（用户上传的视频大多不是，需在 UI 说明）。
5. 与 map.md 现有默认策略的差异：map 写「Pi4 就绪 → pi4，否则 simplevo，否则 static」；建议改为 **pi4 → vggt → simplevo → static**，并在 README 记录（是否改策略属实现工单决策，本单据实给建议）。

---

## 8. 给运行时准备（工单 05）的可执行清单

```bash
# 1) SMPL-H：直接复用已校验文件（或按 §6 重新下载）
mkdir -p engine/assets/body_models/smplh/neutral
cp engine/.downloads/smplh/neutral/model.npz engine/assets/body_models/smplh/neutral/model.npz
sha256sum engine/assets/body_models/smplh/neutral/model.npz
# 期望 a60a7e29d33f09ef1a6352907e2f485e161f471330ca40592764374063e751df

# 2) VGGT-Omega（可选，动态相机保底）：ModelScope 直连，约 4 分钟
mkdir -p engine/ckpts/vggt-omega
curl -L -o engine/ckpts/vggt-omega/vggt_omega_1b_512.pt \
  'https://www.modelscope.cn/models/facebook/VGGT-Omega/resolve/master/vggt_omega_1b_512.pt'
sha256sum engine/ckpts/vggt-omega/vggt_omega_1b_512.pt
# 期望 c02da418b18bb01d0392598d3f6147366bcde1bb70fd08a5e3bf7925b0667934

# 3) Pi4（推荐后台跑）：见 §6，CONC=64
#    URL=https://huggingface.co/yyfz233/Pi4/resolve/main/model.safetensors
#    期望 sha256 fefacac1fb3d23d33c628c41f40d3ce3be98ca064c271948371805db7b5a0e69
```

**注意**：Pi4 权重与 `tools/setup_pi4_camera.py` 的**代码**是两条独立通道——代码走 `api.github.com`（13 个文件，`yyfz/Pi4@32dfbea9…`，已验证可达），权重走 HF。二者都到位后 `--camera pi4` 才可用。

---

## 9. 未解 / 后续

- ModelScope 没有可用的公开搜索 API（`/api/v1/dolphin/models*` 全 404/503），本次只能用「精确 ID 探测 + 搜索引擎」。若后续 ModelScope 出现转存，必须重新验证（尤其 Pi4）。
- Pi4 的完整下载与 sha256 校验本工单**未执行**（按工单约束只做 Range 验证）；按实测 429 KB/s 估算 76 min，属于运行时准备工单的执行项。
- HF 带宽是变量（`LOCAL_SETUP` 记录过 6–20 MB/s，今日单连接仅 6–10 KB/s）。执行前应复测；并行分块对带宽波动鲁棒（支持断点续传，`PARTS` 目录保留可续跑）。
- `hf-mirror.net` 仅作备选记录，来源不透明，**不要**作为默认渠道。
