# 0002 GLB 由纯 Python 手写生成

v1 的交付产物是可在 Blender/Unity/UE 打开的 GLB（SMPL-H 52 关节骨架 + 蒙皮网格 + 30fps 动画）。上游只提供 `.npz`，FBX 导出依赖仅 Python 3.10 的 `fbxsdkpy`，本机无法安装。我们决定：**在 Python worker 内用 numpy + 标准库手写 glTF 2.0 / GLB**，Blender 只作验收工具。

## Considered Options

- **Blender 无头（bpy）建骨架/蒙皮/动画后导出**：本机 Blender 5.3 可行，但 900 帧要 1.5–8.7 s、多 276 MB 运行时依赖，且踩到骨骼顺序、Y-up/Z-up、动画起点等 4 个坑。
- **npz→BVH→Blender→GLB**：复用上次尝试的 BVH 写出器，但文本精度导致误差 6.7e-5 m，且为了 GLB 仍然引入 Blender。
- **移植 FBX 导出器再转 GLB**：`fbxsdkpy` 不可安装，双转换链路。
- **浏览器 three.js GLTFExporter 生成**：把 rest 网格/权重/动画下发浏览器，前端/后端职责错位，API 用户拿不到文件。
- **gltf-transform / node**：仍要自己写 skin/IBM/动画缓冲，只多了 Node 运行时依赖。

## Consequences

- 我们自己维护约 300–400 行导出器（`worker/glb/`），坐标、单位、命名、时间轴全部显式可控；输出逐字节可复现。
- 正确性用双重验证：Khronos glTF-Validator（0 error）+ Blender 无头逐帧与 numpy LBS 比对（< 1e-5 m），两者都进验收脚本。
- 不依赖 Blender/FBX SDK/Node 运行时；CI 可用合成 body model 测试，无需 GPU 或真实权重。
- GLB 内嵌 SMPL-H 的 skinning weights 与 shaped 网格，属于非商业模型数据；v1 只本机自用、不对外分发，公开分发前必须做许可评审。
