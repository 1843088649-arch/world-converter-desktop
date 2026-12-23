#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Minecraft 世界转换器 —— Web 服务（本地运行，桌面版）

桌面版（Windows / macOS）功能对齐安卓「世界转换助手」：
  - 源存档导入：本机路径 / 上传 zip，并自动识别来源（平台、名称、种子、超平坦、是否网易加密）
  - 目标平台 / 版本选择：与安卓相同的分组版本表
  - 后台转换（Amulet），实时进度 + 日志，完成后可下载 zip / 在文件管理器显示
  - 地图预览：基岩版使用真实地形颜色瓦片（渐进加载），Java 版沿用区块分布点阵，前端支持缩放/平移
  - 网易存档解密：路径 / 上传，日志 + 提示「用解密后的存档去转换」
  - 输出管理器：持久化记录所有转换 / 解密任务，支持下载、定位、查看日志、删除
"""

import io
import os
import re
import sys
import json
import time
import uuid
import shutil
import zipfile
import struct
import threading
from types import SimpleNamespace
from datetime import datetime

# 把上级目录（含 converter.py）加入模块搜索路径
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import converter  # noqa: E402
import netease_decrypt  # noqa: E402
import map_preview  # noqa: E402
import terrain_render  # noqa: E402

from flask import Flask, request, jsonify, render_template, send_file  # noqa: E402

BASE_DIR = os.path.dirname(os.path.abspath(__file__))


def _resource_path(rel):
    """定位资源目录：打包后从 PyInstaller 解压目录读取，开发时从源码目录读取。"""
    base = getattr(sys, "_MEIPASS", BASE_DIR)
    return os.path.join(base, rel)


def _workspace_dir():
    """工作目录：打包后写到用户目录（_MEIPASS 只读），开发时用项目目录。"""
    if getattr(sys, "_MEIPASS", None):
        return os.path.join(os.path.expanduser("~"), "MinecraftConverter")
    return os.path.join(os.path.dirname(BASE_DIR), "web_workspace")


WORKSPACE = _workspace_dir()
os.makedirs(WORKSPACE, exist_ok=True)

app = Flask(__name__, template_folder=_resource_path("templates"))
# 允许上传超大文件（存档动辄数 GB），不设大小上限
app.config["MAX_CONTENT_LENGTH"] = None

# 内存任务表：task_id -> 任务状态 dict（转换 / 解密共用）
TASKS = {}
TASKS_LOCK = threading.Lock()
INDEX_FILE = os.path.join(WORKSPACE, "tasks_index.json")

# 地图预览任务表：map_task_id -> 任务状态 dict
MAP_TASKS = {}
MAP_LOCK = threading.Lock()

# 常用版本建议（兼容旧接口）
VERSION_SUGGESTIONS = {
    "java": ["1.21.1", "1.21.4", "26.3.0", "1.20.1", "1.19.4", "1.18.2"],
    "bedrock": ["1.21.90", "1.21.50", "1.20.80", "1.19.70"],
}

# 与安卓端一致的分组版本表（来自 strings.xml / MainActivity.showVersionPickerDialog）
VERSION_GROUPS = {
    "java": [
        {"name": "1.8.8", "subtitle": "Colorful World", "versions": ["1.8.8"]},
        {"name": "1.9", "subtitle": "Combat Update", "versions": ["1.9", "1.9.1", "1.9.2", "1.9.3"]},
        {"name": "1.10", "subtitle": "Frost & Fire", "versions": ["1.10", "1.10.1", "1.10.2"]},
        {"name": "1.11", "subtitle": "Exploration", "versions": ["1.11", "1.11.1", "1.11.2"]},
        {"name": "1.12", "subtitle": "Colorful World", "versions": ["1.12", "1.12.1", "1.12.2"]},
        {"name": "1.13", "subtitle": "Aquatic Update", "versions": ["1.13", "1.13.1", "1.13.2"]},
        {"name": "1.14", "subtitle": "Village & Pillage", "versions": ["1.14", "1.14.1", "1.14.2", "1.14.3", "1.14.4"]},
        {"name": "1.15", "subtitle": "Bee Update", "versions": ["1.15", "1.15.1", "1.15.2"]},
        {"name": "1.16", "subtitle": "Nether Update", "versions": ["1.16", "1.16.1", "1.16.2", "1.16.3", "1.16.4", "1.16.5"]},
        {"name": "1.17", "subtitle": "Caves & Cliffs I", "versions": ["1.17", "1.17.1"]},
        {"name": "1.18", "subtitle": "Caves & Cliffs II", "versions": ["1.18", "1.18.1", "1.18.2"]},
        {"name": "1.19", "subtitle": "Wild Update", "versions": ["1.19", "1.19.1", "1.19.2", "1.19.3", "1.19.4"]},
        {"name": "1.20", "subtitle": "Trails & Tales", "versions": ["1.20", "1.20.1", "1.20.2", "1.20.3", "1.20.4", "1.20.5", "1.20.6"]},
        {"name": "1.21", "subtitle": "Tricky Trials", "versions": ["1.21", "1.21.1", "1.21.2", "1.21.3", "1.21.4", "1.21.5", "1.21.6", "1.21.7", "1.21.8", "1.21.9", "1.21.10", "1.21.11"]},
        {"name": "26.x", "subtitle": "Future Updates", "versions": ["26.1", "26.2"]},
    ],
    "bedrock": [
        {"name": "1.12", "subtitle": "Aquatic Sync", "versions": ["1.12"]},
        {"name": "1.13", "subtitle": "Coral Update", "versions": ["1.13"]},
        {"name": "1.14", "subtitle": "Village & Pillage", "versions": ["1.14", "1.14.1", "1.14.20", "1.14.30", "1.14.60"]},
        {"name": "1.16", "subtitle": "Nether Update", "versions": ["1.16", "1.16.20", "1.16.100", "1.16.200", "1.16.210", "1.16.220"]},
        {"name": "1.17", "subtitle": "Caves & Cliffs I", "versions": ["1.17", "1.17.10", "1.17.20", "1.17.30", "1.17.40"]},
        {"name": "1.18", "subtitle": "Caves & Cliffs II", "versions": ["1.18", "1.18.10", "1.18.20", "1.18.30"]},
        {"name": "1.19", "subtitle": "Wild Update", "versions": ["1.19", "1.19.10", "1.19.20", "1.19.30", "1.19.40", "1.19.50", "1.19.60", "1.19.70", "1.19.80"]},
        {"name": "1.20", "subtitle": "Trails & Tales", "versions": ["1.20", "1.20.10", "1.20.20", "1.20.30", "1.20.40", "1.20.50", "1.20.60", "1.20.70", "1.20.80"]},
        {"name": "1.21", "subtitle": "Tricky Trials", "versions": ["1.21", "1.21.20", "1.21.30", "1.21.40", "1.21.50", "1.21.60", "1.21.70", "1.21.80", "1.21.90", "1.21.100", "1.21.110", "1.21.120", "1.21.130"]},
        {"name": "1.26", "subtitle": "Future Updates", "versions": ["1.26", "1.26.10", "1.26.20", "1.26.30"]},
    ],
}


# ==================== 任务索引持久化（输出管理器） ====================

def _load_index():
    if not os.path.isfile(INDEX_FILE):
        return
    try:
        with open(INDEX_FILE, "r", encoding="utf-8") as f:
            items = json.load(f)
        if not isinstance(items, list):
            return
        for t in items:
            if not isinstance(t, dict) or not t.get("id"):
                continue
            # 服务重启后未完成的任务已中断
            if t.get("status") in ("pending", "running", "zipping"):
                t["status"] = "error"
                t["error"] = "服务已重启，任务中断"
            TASKS[t["id"]] = t
    except Exception:
        pass


def _save_index():
    try:
        with TASKS_LOCK:
            items = []
            for t in TASKS.values():
                items.append({
                    "id": t.get("id"),
                    "status": t.get("status"),
                    "progress": t.get("progress", 0),
                    "progress_detail": t.get("progress_detail", ""),
                    "log": t.get("log", [])[-400:],
                    "source_label": t.get("source_label", ""),
                    "platform": t.get("platform", ""),
                    "version": t.get("version", ""),
                    "output_dir": t.get("output_dir", ""),
                    "result_zip": t.get("result_zip"),
                    "error": t.get("error"),
                    "created_at": t.get("created_at", time.time()),
                })
        tmp = INDEX_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(items, f, ensure_ascii=False)
        os.replace(tmp, INDEX_FILE)
    except Exception:
        pass


_load_index()


# ==================== 通用工具 ====================

def _new_task(source_label, platform, version, output_dir):
    return {
        "id": "",
        "status": "pending",          # pending / running / zipping / done / error
        "progress": 0,                # 0-100
        "progress_detail": "",
        "log": [],
        "source_label": source_label,
        "platform": platform,
        "version": version,
        "output_dir": output_dir,     # 本机输出目录绝对路径
        "result_zip": None,           # 结果 zip 路径
        "error": None,
        "created_at": time.time(),
    }


def _append_log(task, msg):
    with TASKS_LOCK:
        task["log"].append(msg)
        if len(task["log"]) > 800:
            task["log"] = task["log"][-800:]


def _find_world_dir(base):
    """在解压目录里定位真正的存档目录（含 level.dat）。"""
    if os.path.isfile(os.path.join(base, "level.dat")):
        return base
    for root, _dirs, files in os.walk(base):
        if "level.dat" in files:
            return root
    return None


def _safe_extract(zip_path, dest):
    """安全解压 zip，防止路径穿越。"""
    with zipfile.ZipFile(zip_path) as z:
        for member in z.infolist():
            name = member.filename
            if "__MACOSX" in name or name.startswith("."):
                continue
            target = os.path.abspath(os.path.join(dest, name))
            if not target.startswith(os.path.abspath(dest) + os.sep):
                continue
            if member.is_dir():
                os.makedirs(target, exist_ok=True)
            else:
                os.makedirs(os.path.dirname(target), exist_ok=True)
                with z.open(member) as src, open(target, "wb") as dst:
                    shutil.copyfileobj(src, dst)


def _make_zip(src_dir, zip_path, arcname_base):
    """打包输出目录为 zip（用 STORED 不压缩，.mca 已内压缩，速度更快）。"""
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_STORED, allowZip64=True) as z:
        for root, _dirs, files in os.walk(src_dir):
            for f in files:
                fp = os.path.join(root, f)
                rel = os.path.relpath(fp, src_dir)
                # Windows 下 rel 使用反斜杠，zip 规范要求正斜杠，否则部分解压/导入工具识别异常
                z.write(fp, arcname_base + "/" + rel.replace(os.sep, "/"))


def _reveal_path(target):
    """在系统文件管理器中显示目标（macOS Finder / Windows 资源管理器 / Linux）。"""
    if not target or not os.path.exists(target):
        return
    try:
        if sys.platform == "darwin":
            import subprocess
            subprocess.Popen(["open", "-R", target])
        elif os.name == "nt":
            import subprocess
            if os.path.isdir(target):
                subprocess.Popen(["explorer", target])
            else:
                subprocess.Popen(["explorer", "/select,", target])
        else:
            import subprocess
            subprocess.Popen(["xdg-open", target if os.path.isdir(target) else os.path.dirname(target)])
    except Exception:
        pass


def _schedule_delete(path):
    """后台线程删除临时目录（避免在请求线程里做耗时删除）。"""
    if not path:
        return
    def _rm():
        shutil.rmtree(path, ignore_errors=True)
    threading.Thread(target=_rm, daemon=True).start()


# ==================== 原生文件管理器「选择文件夹」（macOS 访达 / Windows 资源管理器） ====================

_PICK_LOCK = threading.Lock()


def _pick_folder_native(title, initial_dir=None):
    """
    调起系统原生文件夹选择窗口，返回所选文件夹绝对路径；用户取消返回 ""。
    - macOS：osascript `choose folder`（访达风格的原生选择器）
    - Windows：PowerShell + WinForms FolderBrowserDialog（资源管理器风格的原生选择器）
    - Linux：zenity / kdialog（若已安装）
    阻塞直到用户选完或取消，所以在独立请求线程里调用。
    """
    import subprocess

    title = (title or "请选择存档文件夹").strip() or "请选择存档文件夹"
    if initial_dir and not os.path.isdir(initial_dir):
        initial_dir = None

    # ---------- macOS ----------
    if sys.platform == "darwin":
        def _esc(s):
            return s.replace("\\", "\\\\").replace('"', '\\"')

        lines = ["set chosen to \"\"", "try"]
        dflt = ""
        if initial_dir:
            dflt = ' default location (POSIX file "%s" as alias)' % _esc(os.path.abspath(initial_dir))
        lines.append('  set chosen to choose folder with prompt "%s"%s' % (_esc(title), dflt))
        lines.append("  return POSIX path of chosen")
        lines.append("on error number -128")
        lines.append('  return ""')
        lines.append("end try")
        script = "\n".join(lines)
        p = subprocess.run(
            ["osascript", "-e", script],
            capture_output=True, text=True, timeout=1800,
        )
        out = (p.stdout or "").strip()
        if not out:
            err = (p.stderr or "").strip()
            if p.returncode == 0 or "User canceled" in err or "-128" in err:
                return ""
            raise RuntimeError("无法打开访达选择窗口：" + (err or f"osascript 退出码 {p.returncode}"))
        # `POSIX path of` 末尾带斜杠；根目录除外
        if out != "/":
            out = out.rstrip("/")
        return out

    # ---------- Windows ----------
    if os.name == "nt":
        import base64

        def _psq(s):
            return s.replace("'", "''")

        init_line = ""
        if initial_dir:
            init_line = "$dlg.SelectedPath = '%s'" % _psq(os.path.abspath(initial_dir))
        ps = "\n".join([
            "Add-Type -AssemblyName System.Windows.Forms",
            "$dlg = New-Object System.Windows.Forms.FolderBrowserDialog",
            "$dlg.Description = '%s'" % _psq(title),
            "$dlg.ShowNewFolderButton = $false",
            "$dlg.UseDescriptionForTitle = $true",
            init_line,
            # 透传的隐藏顶层宿主窗口：避免对话框被浏览器窗口挡在后面
            "$owner = New-Object System.Windows.Forms.Form",
            "$owner.TopMost = $true",
            "$owner.ShowInTaskbar = $false",
            "$owner.StartPosition = 'CenterScreen'",
            "$owner.Opacity = 0",
            "$owner.Show()",
            "if ($dlg.ShowDialog($owner) -eq [System.Windows.Forms.DialogResult]::OK) {",
            "  [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($dlg.SelectedPath))",
            "}",
            "$owner.Close()",
        ])
        enc = base64.b64encode(ps.encode("utf-16-le")).decode("ascii")
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        p = subprocess.run(
            ["powershell.exe", "-NoProfile", "-STA", "-EncodedCommand", enc],
            capture_output=True, timeout=1800, creationflags=creationflags,
        )
        b64 = (p.stdout or b"").decode("ascii", "ignore").strip()
        if b64:
            try:
                return base64.b64decode(b64).decode("utf-8", "replace").strip()
            except Exception:
                return ""
        if p.returncode != 0:
            err = (p.stderr or b"").decode("utf-8", "replace").strip()
            raise RuntimeError("无法打开资源管理器选择窗口：" + (err[:300] or f"powershell 退出码 {p.returncode}"))
        return ""  # 用户取消

    # ---------- Linux ----------
    for cmd in (
        ["zenity", "--file-selection", "--directory", "--title=" + title],
        ["kdialog", "--getexistingdirectory", initial_dir or os.path.expanduser("~"), "--title", title],
    ):
        if shutil.which(cmd[0]):
            p = subprocess.run(cmd, capture_output=True, text=True, timeout=1800)
            out = (p.stdout or "").strip()
            return out
    raise RuntimeError("当前系统没有可用的图形文件夹选择器，请在输入框中手动粘贴路径")


@app.route("/api/pick_folder", methods=["POST"])
def api_pick_folder():
    """打开系统原生文件夹选择窗口，返回所选路径（取消返回 cancelled=true）。"""
    payload = request.get_json(silent=True) or {}
    title = str(payload.get("title") or "请选择 Minecraft 存档文件夹")
    initial = str(payload.get("initial_dir") or "").strip() or None
    if not _PICK_LOCK.acquire(blocking=False):
        return jsonify(error="已经有一个选择窗口打开了，请先完成或关闭它"), 409
    try:
        path = _pick_folder_native(title, initial)
    except Exception as e:
        return jsonify(error=str(e)), 500
    finally:
        _PICK_LOCK.release()
    if not path:
        return jsonify(ok=True, cancelled=True, path="")
    return jsonify(ok=True, cancelled=False, path=path)


# ==================== 源存档识别（对齐安卓导入后自动识别） ====================

def _inspect_from_files(platform, level_dat_path, current_head=None):
    """根据平台与 level.dat 文件路径提取元信息。current_head 为 db/CURRENT 开头字节。"""
    info = {
        "platform": platform,
        "name": "",
        "seed": None,
        "is_flat": False,
        "encrypted": False,
    }
    if current_head and current_head[:4] == netease_decrypt.MAGIC_HEADER:
        info["encrypted"] = True
    try:
        if platform == "bedrock":
            root = converter.read_bedrock_level_dat(level_dat_path)
            if "LevelName" in root:
                info["name"] = root["LevelName"].py_str
            if "RandomSeed" in root:
                info["seed"] = root["RandomSeed"].py_data
            is_flat = ("FlatWorldLayers" in root) or (
                "Generator" in root and root["Generator"].py_int == 2
            )
            info["is_flat"] = bool(is_flat)
        else:
            root = converter.read_java_level_dat(level_dat_path)
            data = root.get("Data", root)
            if "LevelName" in data:
                info["name"] = data["LevelName"].py_str
            if "RandomSeed" in data:
                info["seed"] = data["RandomSeed"].py_data
            is_flat = False
            if "generatorName" in data:
                is_flat = data["generatorName"].py_str == "flat"
            wgs = data.get("WorldGenSettings", None)
            if wgs is not None:
                # 新版 Java 存档种子存放在 WorldGenSettings.seed
                if info["seed"] is None and "seed" in wgs:
                    s = wgs["seed"]
                    info["seed"] = getattr(s, "py_data", s)
                if "dimensions" in wgs:
                    ov = wgs["dimensions"].get("minecraft:overworld", None)
                    if ov is not None and "generator" in ov:
                        gen = ov["generator"]
                        gtype = gen.get("type", None)
                        if gtype is not None and gtype.py_str == "minecraft:flat":
                            is_flat = True
            info["is_flat"] = bool(is_flat)
    except Exception:
        pass
    return info


def _inspect_dir(src_path):
    level_dat = os.path.join(src_path, "level.dat")
    if not os.path.isfile(level_dat):
        raise ValueError(f"该目录下没有 level.dat，请确认是存档目录: {src_path}")
    with open(level_dat, "rb") as f:
        head = f.read(2)
    platform = "java" if head == b"\x1f\x8b" else "bedrock"
    info = _inspect_from_files(platform, level_dat)
    if not info["name"]:
        info["name"] = os.path.basename(src_path.rstrip("/")) or src_path
    if platform == "bedrock":
        cur = os.path.join(src_path, "db", "CURRENT")
        if os.path.isfile(cur):
            try:
                with open(cur, "rb") as f:
                    if f.read(4) == netease_decrypt.MAGIC_HEADER:
                        info["encrypted"] = True
            except Exception:
                pass
    info["has_db"] = os.path.isdir(os.path.join(src_path, "db")) or not info["encrypted"] and platform == "bedrock"
    info["is_bedrock"] = platform == "bedrock"
    if info["seed"] is not None:
        info["seed"] = str(info["seed"])
    return info


def _inspect_zip(zip_path):
    """不解压整个 zip，直接读取内部 level.dat 与 db/CURRENT 识别。"""
    with zipfile.ZipFile(zip_path) as z:
        names = z.namelist()
        level_candidates = [n for n in names if n == "level.dat" or n.endswith("/level.dat")]
        if not level_candidates:
            raise ValueError("zip 中未找到 level.dat，请确认是 Minecraft 存档压缩包")
        level_candidates.sort(key=lambda n: n.count("/"))
        level_name = level_candidates[0]
        level_bytes = z.read(level_name)

        current_bytes = b""
        cur_candidates = [n for n in names if n.endswith("db/CURRENT") or n == "CURRENT"]
        if cur_candidates:
            cur_candidates.sort(key=lambda n: n.count("/"))
            try:
                current_bytes = z.read(cur_candidates[0])[:4]
            except Exception:
                current_bytes = b""

    platform = "java" if level_bytes[:2] == b"\x1f\x8b" else "bedrock"
    tmp_dir = os.path.join(WORKSPACE, "_inspect_" + uuid.uuid4().hex[:8])
    os.makedirs(tmp_dir, exist_ok=True)
    try:
        tmp_level = os.path.join(tmp_dir, "level.dat")
        with open(tmp_level, "wb") as f:
            f.write(level_bytes)
        info = _inspect_from_files(platform, tmp_level, current_bytes)
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
    if not info["name"]:
        info["name"] = os.path.basename(zip_path)
    info["has_db"] = any(n.endswith("db/CURRENT") or "/db/" in n or n.startswith("db/") for n in names)
    info["is_bedrock"] = platform == "bedrock"
    if info["seed"] is not None:
        info["seed"] = str(info["seed"])
    return info


# ==================== 颜色表（延迟加载） ====================

_color_table_cache = None
_color_lock = threading.Lock()


def _get_color_table():
    global _color_table_cache
    with _color_lock:
        if _color_table_cache is None:
            path = _resource_path(os.path.join("templates", "block_colors.json"))
            _color_table_cache = terrain_render.load_color_map(path)
        return _color_table_cache


# ==================== 后台任务：转换 / 解密 ====================

def _run_task(task_id, src_path, platform, version, only_overworld, fix_lighting):
    task = TASKS[task_id]
    out_dir = task["output_dir"]

    def log_cb(msg):
        _append_log(task, msg)

    def progress_cb(i, n):
        with TASKS_LOCK:
            task["progress"] = int(i * 100 / n) if n else 0
            task["progress_detail"] = f"{i:,} / {n:,}"

    try:
        with TASKS_LOCK:
            task["status"] = "running"
        _save_index()

        args = SimpleNamespace(
            source=src_path,
            platform=platform,
            version=version,
            output=out_dir,
            only_overworld=only_overworld,
            fix_lighting=fix_lighting,
            overwrite=False,
        )
        log_cb(f"源存档：{src_path}")
        log_cb(f"目标：{platform} {version}（只转主世界：{'是' if only_overworld else '否'}；补全光照：{'是' if fix_lighting else '否'}）")
        converter.convert(args, progress_callback=progress_cb, log=log_cb)

        with TASKS_LOCK:
            task["status"] = "zipping"
            task["progress"] = 100
            task["progress_detail"] = ""
        log_cb("== 打包结果 zip ==")

        world_name = os.path.basename(out_dir.rstrip("/"))
        zip_path = os.path.join(os.path.dirname(out_dir), world_name + ".zip")
        _make_zip(out_dir, zip_path, world_name)

        with TASKS_LOCK:
            task["result_zip"] = zip_path
            task["status"] = "done"
        log_cb(f"== 完成，结果 zip: {zip_path} ==")
        _save_index()

    except Exception as e:
        with TASKS_LOCK:
            task["status"] = "error"
            task["error"] = str(e)
        log_cb(f"[错误] {type(e).__name__}: {e}")
        _save_index()


def _run_decrypt_task(task_id, src_path):
    """后台执行网易存档解密。"""
    task = TASKS[task_id]
    out_dir = task["output_dir"]

    def log_cb(msg):
        _append_log(task, msg)

    def progress_cb(i, n):
        with TASKS_LOCK:
            task["progress"] = int(i * 100 / n) if n else 0
            task["progress_detail"] = f"{i:,} / {n:,}"

    try:
        with TASKS_LOCK:
            task["status"] = "running"
        _save_index()

        netease_decrypt.decrypt_world(src_path, out_dir, log_cb=log_cb, progress_cb=progress_cb)

        with TASKS_LOCK:
            task["status"] = "zipping"
            task["progress"] = 100
            task["progress_detail"] = ""
        log_cb("== 打包解密结果 zip ==")

        zip_path = os.path.join(os.path.dirname(out_dir), os.path.basename(out_dir) + ".zip")
        _make_zip(out_dir, zip_path, os.path.basename(out_dir))

        with TASKS_LOCK:
            task["result_zip"] = zip_path
            task["status"] = "done"
        log_cb(f"== 完成，结果 zip: {zip_path} ==")
        log_cb("提示：转换时请选择「解密后的存档文件夹」，不要选原始加密存档")
        _save_index()

    except Exception as e:
        with TASKS_LOCK:
            task["status"] = "error"
            task["error"] = str(e)
        log_cb(f"[错误] {type(e).__name__}: {e}")
        _save_index()


# ==================== 地图预览任务（基岩版真实地形瓦片） ====================

def _run_map_task(map_id, db_dir):
    task = MAP_TASKS[map_id]
    tiles_dir = task["tiles_dir"]
    last_progress = {"t": 0.0}

    def log_cb(msg):
        with MAP_LOCK:
            task["log"].append(msg)
            if len(task["log"]) > 200:
                task["log"] = task["log"][-200:]

    def progress_cb(done, total):
        now = time.time()
        with MAP_LOCK:
            task["detail"] = f"{done:,} / {total:,}"
            if done >= total or now - last_progress["t"] > 0.25:
                last_progress["t"] = now
                task["progress"] = int(done * 100 / total) if total else 0
                if task["status"] == "preparing" and done > 0:
                    task["status"] = "rendering"

    def on_tile(col, row, _path):
        with MAP_LOCK:
            task["tiles_ready"].append([col, row])
            if task["status"] == "preparing":
                task["status"] = "rendering"

    def on_meta(meta):
        with MAP_LOCK:
            task["meta"] = meta
            task["status"] = "rendering"

    try:
        color_table = _get_color_table()
        info = terrain_render.render_terrain(
            db_dir, tiles_dir, color_table,
            on_tile=on_tile, on_log=log_cb, progress=progress_cb, on_meta=on_meta,
        )
        with MAP_LOCK:
            task["meta"] = info
            task["progress"] = 100
            task["status"] = "done"
            task["detail"] = f"{info['total_chunks']:,} / {info['total_chunks']:,}"
    except Exception as e:
        log_cb(f"[错误] {type(e).__name__}: {e}")
        with MAP_LOCK:
            task["status"] = "error"
            task["error"] = str(e)
    finally:
        src_dir = task.get("extracted_src")
        if src_dir:
            _schedule_delete(src_dir)


def _cleanup_old_maps(keep_id=None):
    """清理旧地图预览临时目录。"""
    try:
        for name in os.listdir(WORKSPACE):
            if not name.startswith("map_"):
                continue
            if keep_id and name == "map_" + keep_id:
                continue
            with MAP_LOCK:
                if name[4:] in MAP_TASKS and MAP_TASKS[name[4:]].get("status") not in ("done", "error"):
                    continue
            _schedule_delete(os.path.join(WORKSPACE, name))
    except Exception:
        pass


def _resolve_uploaded_world(task_dir, file_storage):
    """上传 zip 解压并定位存档目录；返回 (src_path, label) 或抛 ValueError。"""
    zip_path = os.path.join(task_dir, "upload.zip")
    file_storage.save(zip_path)
    extract_dir = os.path.join(task_dir, "source")
    os.makedirs(extract_dir, exist_ok=True)
    try:
        _safe_extract(zip_path, extract_dir)
    except zipfile.BadZipFile:
        raise ValueError("上传的文件不是有效的 zip 压缩包")
    src_path = _find_world_dir(extract_dir)
    if src_path is None:
        raise ValueError("zip 中未找到 level.dat，请确认这是 Minecraft 存档文件夹的压缩包")
    return src_path


# ==================== 页面与静态资源 ====================

@app.route("/")
def index():
    return render_template("index.html")


@app.route("/logo/<name>")
def logo(name):
    """返回工作室 logo 图片。"""
    if name not in ("ns.png", "zl.png"):
        return "", 404
    path = os.path.join(_resource_path("templates"), "logo_" + name.replace(".png", "") + ".png")
    if not os.path.isfile(path):
        return "", 404
    return send_file(path, mimetype="image/png")


@app.route("/api/versions")
def api_versions():
    return jsonify(versions=VERSION_GROUPS)


@app.route("/api/suggestions")
def api_suggestions():
    return jsonify(VERSION_SUGGESTIONS)


# ==================== 源存档识别接口 ====================

@app.route("/api/inspect", methods=["POST"])
def api_inspect():
    input_mode = request.form.get("input_mode", "path")
    if input_mode == "upload":
        file = request.files.get("file")
        if file is None or file.filename == "":
            return jsonify(error="请选择要识别的存档 zip 文件"), 400
        tmp_dir = os.path.join(WORKSPACE, "_inspectup_" + uuid.uuid4().hex[:8])
        os.makedirs(tmp_dir, exist_ok=True)
        try:
            zip_path = os.path.join(tmp_dir, "upload.zip")
            file.save(zip_path)
            info = _inspect_zip(zip_path)
        except zipfile.BadZipFile:
            shutil.rmtree(tmp_dir, ignore_errors=True)
            return jsonify(error="上传的文件不是有效的 zip 压缩包"), 400
        except Exception as e:
            shutil.rmtree(tmp_dir, ignore_errors=True)
            return jsonify(error=str(e)), 400
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)
        info["source_label"] = info.get("name") or file.filename
        return jsonify(info)

    local_path = (request.form.get("local_path") or "").strip()
    if not local_path:
        return jsonify(error="请填写存档目录的绝对路径"), 400
    src_path = os.path.abspath(os.path.expanduser(local_path))
    if not os.path.isdir(src_path):
        return jsonify(error=f"目录不存在: {src_path}"), 400
    try:
        info = _inspect_dir(src_path)
    except Exception as e:
        return jsonify(error=str(e)), 400
    info["source_label"] = info.get("name") or os.path.basename(src_path.rstrip("/"))
    return jsonify(info)


# ==================== 网易解密 ====================

@app.route("/api/decrypt", methods=["POST"])
def api_decrypt():
    """解密网易加密存档（支持本机路径 / 上传 zip）。"""
    input_mode = request.form.get("input_mode", "path")
    local_path = (request.form.get("local_path") or "").strip()

    task_id = uuid.uuid4().hex[:12]
    task_dir = os.path.join(WORKSPACE, task_id)
    os.makedirs(task_dir, exist_ok=True)

    try:
        if input_mode == "upload":
            file = request.files.get("file")
            if file is None or file.filename == "":
                shutil.rmtree(task_dir, ignore_errors=True)
                return jsonify(error="请选择要解密的存档 zip 文件"), 400
            src_path = _resolve_uploaded_world(task_dir, file)
            source_label = os.path.basename(src_path) or file.filename
        else:
            if not local_path:
                shutil.rmtree(task_dir, ignore_errors=True)
                return jsonify(error="请填写网易存档目录的绝对路径"), 400
            src_path = os.path.abspath(os.path.expanduser(local_path))
            if not os.path.isdir(src_path):
                shutil.rmtree(task_dir, ignore_errors=True)
                return jsonify(error=f"目录不存在: {src_path}"), 400
            source_label = os.path.basename(src_path.rstrip("/")) or src_path
    except ValueError as e:
        shutil.rmtree(task_dir, ignore_errors=True)
        return jsonify(error=str(e)), 400

    out_name = f"{source_label}_已解密"
    out_dir = os.path.join(task_dir, out_name)

    task = _new_task(source_label, "decrypt", "-", out_dir)
    task["id"] = task_id
    with TASKS_LOCK:
        TASKS[task_id] = task
    _save_index()

    t = threading.Thread(target=_run_decrypt_task, args=(task_id, src_path), daemon=True)
    t.start()
    return jsonify(task_id=task_id)


# ==================== 地图预览 ====================

@app.route("/api/map_preview", methods=["POST"])
def api_map_preview():
    """
    地图预览：
      - 基岩版：创建渐进瓦片渲染任务，返回 {mode: "terrain", task_id}
      - Java 版：返回区块分布点阵数据 {mode: "scatter", ...chunk_map}
    支持本机路径 / 上传 zip；upload 时表单字段 input_mode=upload + file。
    """
    input_mode = request.form.get("input_mode", "path")
    local_path = (request.form.get("local_path") or "").strip()
    dimension = (request.form.get("dimension") or "minecraft:overworld").strip()

    map_id = uuid.uuid4().hex[:12]
    map_dir = os.path.join(WORKSPACE, "map_" + map_id)

    try:
        if input_mode == "upload":
            file = request.files.get("file")
            if file is None or file.filename == "":
                return jsonify(error="请选择要预览的存档 zip 文件"), 400
            os.makedirs(map_dir, exist_ok=True)
            src_path = _resolve_uploaded_world(map_dir, file)
        else:
            if not local_path:
                return jsonify(error="请填写存档目录的绝对路径"), 400
            src_path = os.path.abspath(os.path.expanduser(local_path))
            if not os.path.isdir(src_path):
                return jsonify(error=f"目录不存在: {src_path}"), 400
            if not os.path.isfile(os.path.join(src_path, "level.dat")):
                return jsonify(error=f"该目录下没有 level.dat，请确认是存档目录: {src_path}"), 400
    except ValueError as e:
        _schedule_delete(map_dir)
        return jsonify(error=str(e)), 400

    extracted = (input_mode == "upload")
    db_dir = os.path.join(src_path, "db")
    is_bedrock = os.path.isdir(db_dir) and os.path.isfile(os.path.join(db_dir, "CURRENT"))

    if is_bedrock:
        # 网易加密检查（对齐安卓提示）
        try:
            with open(os.path.join(db_dir, "CURRENT"), "rb") as f:
                if f.read(4) == netease_decrypt.MAGIC_HEADER:
                    _schedule_delete(map_dir)
                    return jsonify(error="这是网易加密存档，请先「解密」后再预览/转换（用解密后的新文件夹）"), 400
        except Exception:
            pass

        _cleanup_old_maps(keep_id=map_id)
        os.makedirs(map_dir, exist_ok=True)
        tiles_dir = os.path.join(map_dir, "tiles")
        os.makedirs(tiles_dir, exist_ok=True)
        task = {
            "id": map_id,
            "status": "preparing",   # preparing → rendering → done / error
            "progress": 0,
            "detail": "",
            "log": [],
            "tiles_ready": [],
            "tiles_dir": tiles_dir,
            "meta": None,
            "error": None,
            "created_at": time.time(),
            # 上传模式：渲染完成后清理解压出的源存档目录（瓦片保留）
            "extracted_src": os.path.join(map_dir, "source") if extracted else None,
        }
        with MAP_LOCK:
            MAP_TASKS[map_id] = task
        t = threading.Thread(target=_run_map_task, args=(map_id, db_dir), daemon=True)
        t.start()
        return jsonify(mode="terrain", task_id=map_id)

    # Java 版：沿用 Amulet 读取区块分布点阵
    try:
        data = map_preview.get_chunk_map(src_path, dimension)
    except Exception as e:
        if extracted:
            _schedule_delete(map_dir)
        return jsonify(error=f"读取区块数据失败: {type(e).__name__}: {e}"), 500
    if extracted:
        _schedule_delete(map_dir)
    data["mode"] = "scatter"
    return jsonify(data)


@app.route("/api/map_task/<map_id>")
def api_map_task(map_id):
    task = MAP_TASKS.get(map_id)
    if task is None:
        return jsonify(error="地图任务不存在"), 404
    with MAP_LOCK:
        snapshot = {
            "status": task["status"],
            "progress": task["progress"],
            "detail": task["detail"],
            "log": task["log"][-100:],
            "tiles_ready": list(task["tiles_ready"]),
            "meta": task["meta"],
            "error": task["error"],
        }
    return jsonify(snapshot)


@app.route("/api/map_tile/<map_id>/<int:col>/<int:row>")
def api_map_tile(map_id, col, row):
    task = MAP_TASKS.get(map_id)
    if task is None:
        return "", 404
    path = os.path.join(task["tiles_dir"], f"tile_{col}_{row}.png")
    if not os.path.isfile(path):
        return "", 404
    return send_file(path, mimetype="image/png")


# ==================== 转换 ====================

@app.route("/api/convert", methods=["POST"])
def api_convert():
    platform = request.form.get("platform", "java")
    version = (request.form.get("version") or "").strip()
    input_mode = request.form.get("input_mode", "path")
    local_path = (request.form.get("local_path") or "").strip()
    only_overworld = request.form.get("only_overworld") in ("on", "true", "1")
    fix_lighting = request.form.get("fix_lighting") in ("on", "true", "1")

    if platform not in ("java", "bedrock"):
        return jsonify(error="目标平台无效"), 400
    if not version:
        return jsonify(error="请填写目标版本号"), 400

    task_id = uuid.uuid4().hex[:12]
    task_dir = os.path.join(WORKSPACE, task_id)
    os.makedirs(task_dir, exist_ok=True)

    try:
        if input_mode == "upload":
            file = request.files.get("file")
            if file is None or file.filename == "":
                shutil.rmtree(task_dir, ignore_errors=True)
                return jsonify(error="请选择要上传的存档 zip 文件"), 400
            src_path = _resolve_uploaded_world(task_dir, file)
            source_label = os.path.basename(src_path) or file.filename
        else:
            if not local_path:
                shutil.rmtree(task_dir, ignore_errors=True)
                return jsonify(error="请填写本机存档目录的绝对路径"), 400
            src_path = os.path.abspath(os.path.expanduser(local_path))
            if not os.path.isdir(src_path):
                shutil.rmtree(task_dir, ignore_errors=True)
                return jsonify(error=f"目录不存在: {src_path}"), 400
            if not os.path.isfile(os.path.join(src_path, "level.dat")):
                shutil.rmtree(task_dir, ignore_errors=True)
                return jsonify(error=f"该目录下没有 level.dat，请确认是 Minecraft 存档目录: {src_path}"), 400
            source_label = os.path.basename(src_path.rstrip("/")) or src_path
    except ValueError as e:
        shutil.rmtree(task_dir, ignore_errors=True)
        return jsonify(error=str(e)), 400

    # 输出目录：同名 + 目标平台/版本后缀
    out_name = f"{source_label}_{platform}_{version.replace('.', '_')}"
    out_dir = os.path.join(task_dir, out_name)

    task = _new_task(source_label, platform, version, out_dir)
    task["id"] = task_id
    task["input_mode"] = input_mode
    with TASKS_LOCK:
        TASKS[task_id] = task
    _save_index()

    t = threading.Thread(
        target=_run_task,
        args=(task_id, src_path, platform, version, only_overworld, fix_lighting),
        daemon=True,
    )
    t.start()

    return jsonify(task_id=task_id)


# ==================== 任务 / 输出管理 ====================

def _task_snapshot(task):
    return {
        "id": task.get("id"),
        "status": task["status"],
        "progress": task["progress"],
        "progress_detail": task["progress_detail"],
        "log": task["log"],
        "source_label": task["source_label"],
        "platform": task["platform"],
        "version": task["version"],
        "output_dir": task["output_dir"],
        "result_zip": task["result_zip"],
        "has_zip": bool(task["result_zip"] and os.path.isfile(task["result_zip"])),
        "error": task["error"],
        "created_at": task["created_at"],
    }


@app.route("/api/task/<task_id>")
def api_task(task_id):
    task = TASKS.get(task_id)
    if task is None:
        return jsonify(error="任务不存在"), 404
    with TASKS_LOCK:
        snapshot = _task_snapshot(task)
    return jsonify(snapshot)


@app.route("/api/tasks")
def api_tasks():
    with TASKS_LOCK:
        items = [_task_snapshot(t) for t in TASKS.values()]
    items.sort(key=lambda x: x["created_at"], reverse=True)
    return jsonify(tasks=items)


@app.route("/api/download/<task_id>")
def api_download(task_id):
    task = TASKS.get(task_id)
    if task is None:
        return jsonify(error="任务不存在"), 404
    if task["status"] != "done" or not task["result_zip"]:
        return jsonify(error="结果尚未就绪"), 400
    zip_path = task["result_zip"]
    if not os.path.isfile(zip_path):
        return jsonify(error="结果文件不存在（可能已被清理）"), 404
    return send_file(zip_path, as_attachment=True, download_name=os.path.basename(zip_path))


@app.route("/api/reveal/<task_id>")
def api_reveal(task_id):
    """在系统文件管理器中定位到输出目录（Finder / 资源管理器）。"""
    task = TASKS.get(task_id)
    if task is None:
        return jsonify(error="任务不存在"), 404
    target = task.get("output_dir")
    if target and os.path.exists(target):
        _reveal_path(target)
        return jsonify(ok=True)
    return jsonify(error="输出目录不存在"), 404


@app.route("/api/task/<task_id>", methods=["DELETE"])
def api_delete(task_id):
    with TASKS_LOCK:
        task = TASKS.pop(task_id, None)
    if task is None:
        return jsonify(error="任务不存在"), 404
    _save_index()
    task_dir = os.path.join(WORKSPACE, task_id)

    def _clean():
        shutil.rmtree(task_dir, ignore_errors=True)

    threading.Thread(target=_clean, daemon=True).start()
    return jsonify(ok=True)


def main():
    import argparse
    parser = argparse.ArgumentParser(description="Minecraft 世界转换器 Web 服务")
    parser.add_argument("--host", default="127.0.0.1", help="监听地址（默认 127.0.0.1，仅本机访问）")
    parser.add_argument("--port", type=int, default=5000, help="端口（默认 5000）")
    args = parser.parse_args()
    print(f"转换器 Web 服务启动：http://{args.host}:{args.port}")
    print(f"工作目录：{WORKSPACE}")
    app.run(host=args.host, port=args.port, debug=False, threaded=True)


if __name__ == "__main__":
    main()
