#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Minecraft 世界转换器 —— Web 服务（本地运行）

把 converter.py 的命令行能力封装成浏览器可操作的 Web 应用：
  - 上传存档 zip，或直接填写本机存档目录路径
  - 选择目标平台 / 版本，可选只转主世界、补全光照
  - 后台线程执行转换，前端轮询获取实时进度与日志
  - 完成后下载结果 zip（或直接查看本机输出目录）

运行：
  python server.py [--port 5000]
然后浏览器打开 http://127.0.0.1:5000
"""

import os
import sys
import json
import time
import uuid
import shutil
import zipfile
import subprocess
import threading
from types import SimpleNamespace
from datetime import datetime

# 把上级目录（含 converter.py）加入模块搜索路径
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import converter  # noqa: E402
import netease_decrypt  # noqa: E402
import map_preview  # noqa: E402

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

# 内存任务表：task_id -> 任务状态 dict
TASKS = {}
TASKS_LOCK = threading.Lock()

# 常用版本建议（前端下拉提示用）
VERSION_SUGGESTIONS = {
    "java": ["1.21.1", "1.21.4", "26.3.0", "1.20.1", "1.19.4", "1.18.2"],
    "bedrock": ["1.21.90", "1.21.50", "1.20.80", "1.19.70"],
}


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
            # 跳过 macOS 元数据与目录项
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
                z.write(fp, os.path.join(arcname_base, rel))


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

        args = SimpleNamespace(
            source=src_path,
            platform=platform,
            version=version,
            output=out_dir,
            only_overworld=only_overworld,
            fix_lighting=fix_lighting,
            overwrite=False,
        )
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

    except Exception as e:
        with TASKS_LOCK:
            task["status"] = "error"
            task["error"] = str(e)
        log_cb(f"[错误] {type(e).__name__}: {e}")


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

    except Exception as e:
        with TASKS_LOCK:
            task["status"] = "error"
            task["error"] = str(e)
        log_cb(f"[错误] {type(e).__name__}: {e}")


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


@app.route("/api/decrypt", methods=["POST"])
def api_decrypt():
    """解密网易加密存档。"""
    input_mode = request.form.get("input_mode", "path")  # 'upload' | 'path'
    local_path = (request.form.get("local_path") or "").strip()

    task_id = uuid.uuid4().hex[:12]
    task_dir = os.path.join(WORKSPACE, task_id)
    os.makedirs(task_dir, exist_ok=True)

    if input_mode == "upload":
        file = request.files.get("file")
        if file is None or file.filename == "":
            return jsonify(error="请选择要解密的存档 zip 文件"), 400
        zip_path = os.path.join(task_dir, "upload.zip")
        file.save(zip_path)
        extract_dir = os.path.join(task_dir, "source")
        os.makedirs(extract_dir, exist_ok=True)
        try:
            _safe_extract(zip_path, extract_dir)
        except zipfile.BadZipFile:
            shutil.rmtree(task_dir, ignore_errors=True)
            return jsonify(error="上传的文件不是有效的 zip 压缩包"), 400
        src_path = _find_world_dir(extract_dir)
        if src_path is None:
            shutil.rmtree(task_dir, ignore_errors=True)
            return jsonify(error="zip 中未找到存档目录，请确认这是网易存档的压缩包"), 400
        source_label = os.path.basename(src_path) or file.filename
    else:
        if not local_path:
            return jsonify(error="请填写网易存档目录的绝对路径"), 400
        src_path = os.path.abspath(os.path.expanduser(local_path))
        if not os.path.isdir(src_path):
            return jsonify(error=f"目录不存在: {src_path}"), 400
        source_label = os.path.basename(src_path.rstrip("/")) or src_path

    out_name = f"{source_label}_已解密"
    out_dir = os.path.join(task_dir, out_name)

    task = _new_task(source_label, "decrypt", "-", out_dir)
    task["id"] = task_id
    with TASKS_LOCK:
        TASKS[task_id] = task

    t = threading.Thread(target=_run_decrypt_task, args=(task_id, src_path), daemon=True)
    t.start()
    return jsonify(task_id=task_id)


@app.route("/api/map_preview", methods=["POST"])
def api_map_preview():
    """读取存档区块分布数据，供前端渲染俯视图。"""
    local_path = (request.form.get("local_path") or "").strip()
    dimension = (request.form.get("dimension") or "minecraft:overworld").strip()

    if not local_path:
        return jsonify(error="请填写存档目录的绝对路径"), 400
    src_path = os.path.abspath(os.path.expanduser(local_path))
    if not os.path.isdir(src_path):
        return jsonify(error=f"目录不存在: {src_path}"), 400
    if not os.path.isfile(os.path.join(src_path, "level.dat")):
        return jsonify(error=f"该目录下没有 level.dat，请确认是存档目录: {src_path}"), 400

    try:
        data = map_preview.get_chunk_map(src_path, dimension)
    except Exception as e:
        return jsonify(error=f"读取区块数据失败: {type(e).__name__}: {e}"), 500

    return jsonify(data)


@app.route("/api/suggestions")
def api_suggestions():
    return jsonify(VERSION_SUGGESTIONS)


@app.route("/api/convert", methods=["POST"])
def api_convert():
    platform = request.form.get("platform", "java")
    version = (request.form.get("version") or "").strip()
    input_mode = request.form.get("input_mode", "path")  # 'upload' | 'path'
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

    if input_mode == "upload":
        file = request.files.get("file")
        if file is None or file.filename == "":
            return jsonify(error="请选择要上传的存档 zip 文件"), 400
        zip_path = os.path.join(task_dir, "upload.zip")
        file.save(zip_path)
        extract_dir = os.path.join(task_dir, "source")
        os.makedirs(extract_dir, exist_ok=True)
        try:
            _safe_extract(zip_path, extract_dir)
        except zipfile.BadZipFile:
            shutil.rmtree(task_dir, ignore_errors=True)
            return jsonify(error="上传的文件不是有效的 zip 压缩包"), 400
        src_path = _find_world_dir(extract_dir)
        if src_path is None:
            shutil.rmtree(task_dir, ignore_errors=True)
            return jsonify(error="zip 中未找到 level.dat，请确认这是 Minecraft 存档目录的压缩包"), 400
        source_label = os.path.basename(src_path) or file.filename
    else:
        if not local_path:
            return jsonify(error="请填写本机存档目录的绝对路径"), 400
        src_path = os.path.abspath(os.path.expanduser(local_path))
        if not os.path.isdir(src_path):
            return jsonify(error=f"目录不存在: {src_path}"), 400
        if not os.path.isfile(os.path.join(src_path, "level.dat")):
            return jsonify(error=f"该目录下没有 level.dat，请确认是 Minecraft 存档目录: {src_path}"), 400
        source_label = os.path.basename(src_path.rstrip("/")) or src_path

    # 输出目录：同名 + 目标平台/版本后缀
    out_name = f"{source_label}_{platform}_{version.replace('.', '_')}"
    out_dir = os.path.join(task_dir, out_name)

    task = _new_task(source_label, platform, version, out_dir)
    task["id"] = task_id
    with TASKS_LOCK:
        TASKS[task_id] = task

    t = threading.Thread(
        target=_run_task,
        args=(task_id, src_path, platform, version, only_overworld, fix_lighting),
        daemon=True,
    )
    t.start()

    return jsonify(task_id=task_id)


@app.route("/api/task/<task_id>")
def api_task(task_id):
    task = TASKS.get(task_id)
    if task is None:
        return jsonify(error="任务不存在"), 404
    with TASKS_LOCK:
        snapshot = {
            k: task[k]
            for k in (
                "status", "progress", "progress_detail", "log",
                "source_label", "platform", "version", "output_dir",
                "result_zip", "error",
            )
        }
    return jsonify(snapshot)


@app.route("/api/tasks")
def api_tasks():
    with TASKS_LOCK:
        items = [
            {
                "id": tid,
                "status": t["status"],
                "progress": t["progress"],
                "source_label": t["source_label"],
                "platform": t["platform"],
                "version": t["version"],
                "created_at": t["created_at"],
                "error": t["error"],
            }
            for tid, t in sorted(TASKS.items(), key=lambda kv: kv[1]["created_at"], reverse=True)
        ]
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
    """在文件管理器中定位到输出目录（macOS 用 open -R）。"""
    task = TASKS.get(task_id)
    if task is None:
        return jsonify(error="任务不存在"), 404
    target = task.get("output_dir")
    if target and os.path.isdir(target):
        try:
            subprocess.Popen(["open", "-R", target])
        except Exception:
            pass
    return jsonify(ok=True)


@app.route("/api/task/<task_id>", methods=["DELETE"])
def api_delete(task_id):
    with TASKS_LOCK:
        task = TASKS.pop(task_id, None)
    if task is None:
        return jsonify(error="任务不存在"), 404
    task_dir = os.path.join(WORKSPACE, task_id)
    # 后台清理磁盘（可能很大），避免阻塞响应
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
