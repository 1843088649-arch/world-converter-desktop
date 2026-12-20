# Minecraft 世界转换器

一个基于 [Amulet](https://github.com/Amulet-Team/Amulet-Map-Editor) 的世界转换工具，支持：

- **Java 版 ↔ 基岩版（含网易中国版）双向转换**
- **同平台不同版本转换**（如 Java 1.21.1 → 26.3.0）

提供两种使用方式：**网页版**（浏览器操作）和 **命令行版**。

## 〇、网页版（推荐）

一条命令启动，浏览器里操作，无需记命令行：

```bash
./run_web.sh            # 默认端口 5000
./run_web.sh 8080       # 自定义端口
```

然后浏览器打开 **http://127.0.0.1:5000**，即可：

1. 选择目标平台（Java 版 / 基岩版）和版本号；
2. 选择输入方式——**本机路径**（直接填存档目录，适合大存档）或 **上传 zip**；
3. 勾选选项（只转主世界 / 补全光照）；
4. 点「开始转换」，实时看进度条和日志；
5. 完成后下载结果 zip，或直接「在 Finder 中显示」输出目录。

> 转换在本机后台线程执行，数据不出本机。大世界（几十万区块）约需 1 小时以上，页面会自动轮询进度，可放心挂机。

网页版文件：`web/server.py`（Flask 后端）+ `web/templates/index.html`（前端页面）。

**内置功能**：

- **工作室标识与官网**：页面顶部展示 New Super 新宿畔工作室、ZL Studio 中联工作室 logo 与官网链接。
- **地图预览**：转换前可预览源世界的区块分布热力图（自动过滤异常坐标，聚焦城区 ±2000 格）。
- **网易版解密**：一键解密网易加密存档（`0x80 1D 30 01` 魔数 + XOR，`netease_decrypt.py`），解密后再转。全在本机进行。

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
