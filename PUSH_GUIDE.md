# 发布到 GitHub 并打包 Windows 版（方式 A）

> 本文件是给你的操作备忘。除「开代理」和「登录 GitHub」需你本人操作外，其余命令直接复制粘贴即可。

## 前提

- 已装好 `gh` 命令行工具（本次已装到 `~/.local/bin/gh`）
- 本地仓库已初始化并提交（`world-converter/` 目录，23 个文件）
- 你有一个 GitHub 账号，且能开代理访问 github.com

---

## 第 1 步：开代理

打开你的代理软件（Clash / V2Ray / Surge 等）。如果是「增强/TUN/全局」模式，无需额外配置；如果是「系统代理」模式，再执行下面两行让 git 走代理（把端口换成你代理的实际端口，常见 7890）：

```bash
git config --global http.proxy http://127.0.0.1:7890
git config --global https.proxy http://127.0.0.1:7890
```

（不想全局配代理，可去掉 `--global`，只对本仓库生效。）

## 第 2 步：登录 GitHub（只需一次）

```bash
gh auth login
```

按提示选择：

1. `GitHub.com`
2. 协议选 `HTTPS`
3. 是否用 git 凭据登录 → `Yes`
4. 认证方式选 `Login with a web browser`（会打印一个一次性 code，并打开浏览器；在浏览器里输入该 code 授权即可）

验证：`gh auth status` 显示 `Logged in to github.com as <你的用户名>`。

## 第 3 步：创建仓库并推送

```bash
cd /Users/yueyue/WorkBuddy/2026-12-19-21-23-01/world-converter

# 公开仓库（建议 public，符合 GPLv3 开源协议要求）
gh repo create minecraft-world-converter --public --source . --push
```

> 想换仓库名，把 `minecraft-world-converter` 改成你喜欢的名字即可。

## 第 4 步：触发 Windows 打包

```bash
gh workflow run "Build Windows Executable"
```

查看进度：

```bash
gh run watch
```

（Ctrl+C 退出观看，任务仍在后台继续。）打包约 3~5 分钟。

## 第 5 步：下载打包好的 .exe

打包完成后，任选其一：

- 网页：打开 `github.com/<你的用户名>/minecraft-world-converter` → **Actions** → 最新一次成功运行 → 底部 **Artifacts** → 下载 `minecraft-converter-windows`。
- 命令行：

```bash
gh run download -n minecraft-converter-windows
```

解压后得到 `Minecraft世界转换器/` 文件夹（含 `.exe`），整个文件夹发给对方即可。

---

## 补充说明

- **为什么必须你本人 push**：登录 GitHub 和推送要用你的账号凭据 + 代理，无法由我代操作。
- **工作流文件**：`.github/workflows/build-windows.yml` 已配好，推上去后在云端 `windows-latest` 上跑 Python 3.12 + PyInstaller，自动产出 `.exe`，无需你本地有 Windows。
- **开源合规**：本工具基于 Amulet（GPLv3），公开仓库能同时满足「分发时提供源码」的要求。
- **打包完成 ≠ 自动推送回来**：`.exe` 作为 Actions 的 Artifact 保留（默认 90 天），需要你手动下载。
