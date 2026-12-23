# Minecraft 世界转换器 · 桌面版（Windows / macOS）

一个基于 [Amulet](https://github.com/Amulet-Team/Amulet-Map-Editor) 的世界转换工具，支持：

- **Java 版 ↔ 基岩版（含网易中国版）双向转换**
- **同平台不同版本转换**（如 Java 1.21.1 → 26.3.0）

提供两种使用方式：**网页版**（浏览器操作）和 **命令行版**。

> 官网：<https://zl-studio.app.workbuddy.host/>
> 联合出品：New Super 新宿畔工作室 × ZL Studio 中联工作室
> 安卓版（世界转换助手）仓库：<https://gitee.com/cocoyueyue/world-converter-android>

## 〇、网页版（推荐）

一条命令启动，浏览器里操作，无需记命令行：

```bash
./run_web.sh            # 默认端口 5000
./run_web.sh 8080       # 自定义端口
```

然后浏览器打开 **http://127.0.0.1:5000**，即可：

1. 选择目标平台（Java 版 / 基岩版）和版本号；
2. 选择输入方式——**本机路径**（点输入框或「📁 选择文件夹」，在弹出的系统文件管理器里选中存档文件夹，适合大存档）或 **上传 zip**；
3. 勾选选项（只转主世界 / 补全光照）；
4. 点「开始转换」，实时看进度条和日志；
5. 完成后下载结果 zip，或直接「在访达 / 资源管理器中显示」输出目录。

> 转换在本机后台线程执行，数据不出本机。大世界（几十万区块）约需 1 小时以上，页面会自动轮询进度，可放心挂机。

网页版文件：`web/server.py`（Flask 后端）+ `web/templates/index.html`（前端页面）。

**内置功能（桌面版 v2.2.2，逻辑 1:1 对齐安卓端「世界转换助手」2.2.1）**：

- **工作室标识与官网**：页面顶部展示 New Super 新宿畔工作室、ZL Studio 中联工作室 logo 与官网链接。
- **系统原生选择文件夹**：所有「本机路径」输入框均为只读，点击输入框或「📁 选择文件夹」直接调起系统文件选择窗口——macOS 为访达（`osascript choose folder`）、Windows 为资源管理器窗口（PowerShell WinForms `FolderBrowserDialog`，带隐藏置顶宿主避免被浏览器遮挡）；取消不会改动原值。
- **源存档自动识别**：填路径或上传 zip 后自动识别平台（基岩/Java）、世界名称、种子、是否超平坦、是否网易加密；识别到基岩版时自动把目标平台切到 Java 版（反之亦然）。
- **分组版本选择器**：与安卓一致的版本表（Java 1.8.8 → 1.21.11 / 26.x；基岩 1.12 → 1.26.30），按大版本分组展开选择，也支持手动输入版本号。
- **网易加密存档拦截**：检测到网易加密存档会提示「必须先解密」，点击「去解密 →」自动带入路径；解密完成后提示「用解密后的存档去转换」，一键回填转换目录。
- **地图预览（对齐安卓最新）**：
  - 基岩版：`terrain_render.py` 解析 LevelDB 子区块方块，按 `block_colors.json`（源自 BlockGraver）渲染**真实地形颜色**；输出 1024×1024 瓦片、总上限 480MB（≈500MB）自适应降采样、按瓦片渐进加载（从左上到右下逐片出现）；
  - Java 版：沿用 Amulet 读取区块分布点阵；
  - 前端支持滚轮缩放（最高 8 倍）、拖动平移、双指缩放、重置视图。
- **网易版解密**：支持本机路径 / 上传 zip，显示解密进度与日志；`0x80 1D 30 01` 魔数 + XOR，`netease_decrypt.py`。全在本机进行。
- **输出管理器**：转换 / 解密任务持久化记录（`web_workspace/tasks_index.json`），列出名称、目标、状态、输出目录，支持下载 zip、在 Finder/资源管理器显示、查看日志、删除。
- **转换进度页**：世界信息、状态徽章、进度条、可折叠日志、结果下载 / 定位 / 跳转输出管理器。

> 注：安卓端独有的手机相关工具（NBT 编辑器、资源包转换、内置终端、启动本机 Minecraft）桌面版未包含；转换核心工作流已对齐。

## 一、环境准备

需要 **Python 3.12**（不要用 3.13，`amulet-nbt` 没有 3.13 的预编译 wheel，会现场编译失败）。

```bash
# 创建虚拟环境并安装依赖
python3.12 -m venv .venv312
.venv312/bin/pip install -r requirements.txt
```

> 本机已有现成环境：`/Users/yueyue/WorkBuddy/2026-12-19-21-23-01/.venv312`（已装好 amulet-core 1.9.54）。
> 直接用 `run.sh` 即可。

## 二、用法

```bash
python converter.py <源世界路径> <目标平台> <目标版本> <输出目录> [选项]
```

- `目标平台`：`java` 或 `bedrock`
- `目标版本`：如 `1.21.1`、`26.3.0`、`1.21.90`（版本号可写 1.21.1，程序会自动映射到数据版本相同、amulet 实际支持的版本）

### 常用选项

| 选项 | 说明 |
|------|------|
| `--only-overworld` | 只保留主世界（移除下界/末地，仅 Java 目标） |
| `--fix-lighting` | 转换后补全高度图/光照（较慢，通常不需要，游戏会自动重光照） |
| `--overwrite` | 覆盖已存在的输出目录 |

### 示例

```bash
# 基岩版 → Java 1.21.1（只转主世界）
./run.sh "/Users/yueyue/Downloads/g0sZZwfDJW0=" bedrock 1.21.1 "/Users/yueyue/Downloads/输出_Java_1.21.1" --only-overworld

# 基岩版 → Java 26.3.0
./run.sh 源存档 bedrock 26.3.0 输出目录

# Java → 基岩版 1.21.90
./run.sh 源存档 java 1.21.90 输出目录
```

> 大世界（几十万区块）转换约需 1 小时以上，建议在终端后台运行：
> `nohup ./run.sh ... > convert.log 2>&1 &`

## 三、程序已自动处理的问题

1. **负高度方块丢失**：转换前先写入正确的 `WorldGenSettings`（维度高度 -64~320），避免 y<0 的地面/建筑底部丢失。
2. **超平坦世界生成器错误**：自动检测源世界是否为超平坦（平坦城市常见），并把目标世界的生成器同步为 `minecraft:flat`，避免新区块生成山川地形。
3. **26.x 独立生成设置文件**：数据版本 ≥4771 时自动写 `data/minecraft/world_gen_settings.dat`。
4. **出生点/种子/游戏模式**：自动从源世界继承。

## 四、已知限制（Amulet 转换的通用限制）

- 网易版**模组方块**（快速建造、blockcopy、wuwei 等）在目标版没有对应物，会被丢弃或变成空气；原版方块和建筑完整保留。
- 网易版**实体**用私有格式，部分实体（生物、物品展示框、盔甲架等）可能无法迁移。
- 高度图/光照数据 Amulet 默认不生成（游戏会自动重光照，视觉无影响）；如需精确补全可加 `--fix-lighting`。

## 五、打包成独立桌面程序（免 Python 环境，可分发）

想让**别人不用装 Python/命令行**、直接在自己电脑上双击运行，用 PyInstaller 打包成独立程序。打包后整个转换引擎（含 Amulet、LevelDB、numpy 等）都塞进单个 `.app` / `.exe`，运行时不依赖任何中心服务器——**谁用就在谁的电脑上转换**。

### macOS（生成 `.app`）

本机是 Mac，直接打包：

```bash
# 在项目根目录的 .venv312 里装好 pyinstaller 后：
cd world-converter
../.venv312/bin/pyinstaller build_macos.spec --noconfirm
```

产物：`dist/Minecraft世界转换器.app`，双击即用（自动打开浏览器，转换写到你用户目录下的 `~/MinecraftConverter/`）。

### Windows（生成 `.exe`）

PyInstaller 不支持跨平台打包，`.exe` 必须在 Windows 环境产出。两种方式：

**方式 A — GitHub Actions 自动打包（推荐，无需 Windows 电脑）**：把 `world-converter` 目录推到一个 GitHub 仓库，进入 Actions →「Build Windows Executable」→ Run workflow，几分钟后到 Artifacts 下载打包好的 `.exe` 文件夹。配置文件：`.github/workflows/build-windows.yml`。

**方式 B — 在 Windows 机器上手动打包**：双击 `build_windows.bat`（已含自动装依赖 + 打包），或手动执行：

```bat
:: 需要 Python 3.12
python -m pip install -r requirements.txt pyinstaller
pyinstaller build_windows.spec --noconfirm
```

产物：`dist\Minecraft世界转换器\` 文件夹（含 `Minecraft世界转换器.exe`），整个文件夹一起发给对方即可。

> 关键依赖（amulet-nbt 2.1.8、amulet-leveldb 1.0.7、amulet-rocksdb 1.0.6、amulet-mutf8 1.0.7）在 Windows 上均有 `cp312-win_amd64` 预编译 wheel，Windows 打包可直接装，无需编译。


## 六、开源声明与许可

- 本项目以 **GPLv3** 许可发布，全文见仓库内 [`COPYING`](./COPYING)。
- 转换引擎：[Amulet Map Editor](https://github.com/Amulet-Team/Amulet-Map-Editor)（MIT License）。
- 网易存档解密模块 `netease_decrypt.py`：移植自 [Dicecan / NetEaseDecryptorSDK](https://github.com/Dicecan/NetEaseDecryptorSDK)（GPLv3），算法 0x80 1D 30 01 魔数 + XOR 推导，衍生代码同样按 GPLv3 发布；详见文件头声明。
- 方块颜色表 `web/templates/block_colors.json`：源自 BlockGraver 的 `blocks.json5`（已按 surface_behavior 过滤），仅用于地图预览的近似显示。
- Minecraft 为 Mojang / Microsoft 的商标；网易中国版为网易公司运营。本项目为社区工具，与 Mojang、Microsoft、网易均无关联。
