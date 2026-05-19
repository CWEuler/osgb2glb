# OSGB to GLB 批量转换工具

将 OpenSceneGraph 二进制格式（OSGB）三维模型批量转换为 glTF 二进制格式（GLB），用于 CesiumJS 等 Web 3D 引擎加载展示。

## 转换流程

```
OSGB ──osgconv──▶ OBJ + MTL
  │
  └──osgconv──▶ OSGT ──解析base64──▶ PNG 纹理
                                    │
               MTL ◀──更新纹理路径──┘
                │
          obj2gltf
                ▼
               GLB
```

1. `osgconv` 将 OSGB 转为 OBJ + MTL
2. `osgconv` 将 OSGB 转为 OSGT 文本格式（提取嵌入纹理）
3. 解析 OSGT 中的 base64 纹理数据，用 Pillow 保存为 PNG
4. 更新 MTL 文件中的纹理路径引用
5. `obj2gltf` 将 OBJ（含纹理）转为 GLB

## 环境依赖

- **Python 3.10+**（需要 Pillow）
- **Node.js**（需要 obj2gltf）
- **OpenSceneGraph 3.7**（预编译二进制，提供 osgconv）

### 安装依赖

```bash
# Python 依赖
pip install Pillow

# Node.js 依赖
npm install -g obj2gltf
```

### OSG 安装

将 OpenSceneGraph 预编译二进制安装到 `C:\Program Files (x86)\OpenSceneGraph\bin`，确保以下文件存在：

- `bin\osgconv.exe`
- `bin\osgPlugins-3.7.0\osgdb_obj.dll`

## 目录结构

```
osgbTool/
├── osgb2glb.py          # 批量转换脚本
├── simple/               # 输入目录（202 个 OSGB 模型）
├── 3d/                   # 输入目录（167 个 OSGB 模型）
├── output/               # simple 的 GLB 输出
├── output_3d/            # 3d 的 GLB 输出
└── temp/                 # 临时文件（自动清理）
```

## 使用方法

```bash
# 转换 simple 目录中的模型（输出到 output/）
python osgb2glb.py

# 指定输入输出目录
python osgb2glb.py -i 3d -o output_3d

# 保留临时文件（用于调试）
python osgb2glb.py --keep-temp
```

### 命令行参数

| 参数 | 说明 | 默认值 |
|------|------|--------|
| `-i, --input` | 输入 OSGB 目录 | `./simple` |
| `-o, --output` | 输出 GLB 目录 | `./output` |
| `--keep-temp` | 保留临时文件 | 否 |

## 转换结果

| 目录 | 模型数量 | 转换成功 | 耗时 |
|------|---------|---------|------|
| simple/ | 202 | 202 | ~2 min |
| 3d/ | 167 | 167 | ~2.7 min |

每次转换完成后会自动生成 `conversion_report.txt` 报告文件。

## 注意事项

- 部分模型的纹理使用 RGBA 格式存储（非 RGB），当前脚本会跳过这些纹理，以纯色模式完成转换
- 坐标系转换（Z-up → Y-up）由 obj2gltf 自动处理
- 材质转换（Phong/Lambert → PBR）由 obj2gltf 自动处理
- 嵌入 OSGB 中的纹理通过 OSGT 文本格式解析提取，不依赖 OSG 的图像编解码插件
