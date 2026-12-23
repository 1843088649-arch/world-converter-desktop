#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
网易中国版（我的世界）存档解密模块

移植自 Dicecan 的 NetEaseDecryptorSDK（GPLv3，Java），算法一致：
  - 加密文件头为魔数 0x80 1D 30 01（4 字节）
  - 用 db/CURRENT 加密体 + MANIFEST 文件名（含换行 0x0A）XOR 推导密钥
  - 密钥 16 字节且前后 8 字节相同时，取前 8 字节
  - 解密即去掉 4 字节头后与密钥逐字节 XOR

用法：
  from netease_decrypt import decrypt_world
  out = decrypt_world("/path/to/netease/world", "/path/to/output")
"""

import os
import shutil

MAGIC_HEADER = bytes([0x80, 0x1D, 0x30, 0x01])
HEADER_SIZE = 4


def is_encrypted(data: bytes) -> bool:
    """判断数据是否带网易加密魔数头。"""
    return len(data) >= HEADER_SIZE and data[:HEADER_SIZE] == MAGIC_HEADER


def derive_key(current_bytes: bytes, manifest_name: str) -> bytes:
    """根据 CURRENT 文件内容 + MANIFEST 文件名推导解密密钥。"""
    if len(current_bytes) < HEADER_SIZE:
        raise ValueError("CURRENT 文件过小或无效")
    if current_bytes[:HEADER_SIZE] != MAGIC_HEADER:
        raise ValueError("CURRENT 文件并非网易加密（魔数不匹配）")

    encrypted_body = current_bytes[HEADER_SIZE:]
    source = (manifest_name + "\n").encode("utf-8")

    raw_key = bytearray(len(encrypted_body))
    for i in range(len(encrypted_body)):
        raw_key[i] = encrypted_body[i] ^ source[i % len(source)]
    raw_key = bytes(raw_key)

    if len(raw_key) == 16 and raw_key[:8] == raw_key[8:16]:
        return raw_key[:8]
    # 网易密钥为 8 字节周期密钥。CURRENT 明文长度取决于 MANIFEST 文件名长度
    # （6 位编号=16 字节、7 位编号=17 字节），不能只在恰好 16 字节时折叠，
    # 否则 17 字节密钥与真实 8 字节周期错位导致解密乱码。统一取前 8 字节。
    if len(raw_key) >= 8:
        return raw_key[:8]
    return raw_key


def decrypt_bytes(data: bytes, key: bytes) -> bytes:
    """解密单个文件内容（无魔数头则原样返回）。"""
    if not is_encrypted(data):
        return data
    body = data[HEADER_SIZE:]
    return bytes(body[i] ^ key[i % len(key)] for i in range(len(body)))


def decrypt_world(src_dir: str, dst_dir: str, log_cb=None, progress_cb=None):
    """
    解密一个网易加密存档目录。

    - src_dir：网易存档根目录（含 db/ 与 level.dat 等）
    - dst_dir：输出目录（解密后的明文存档）
    - log_cb(msg) / progress_cb(done, total) 可选回调
    返回 dst_dir。
    """
    def log(msg):
        if log_cb:
            log_cb(msg)

    src_dir = os.path.abspath(src_dir)
    dst_dir = os.path.abspath(dst_dir)

    db_dir = os.path.join(src_dir, "db")
    if not os.path.isdir(db_dir):
        raise ValueError("未找到 db 数据库目录，请确认选择的是网易存档根目录")

    # 定位 CURRENT 与 MANIFEST
    db_files = [f for f in os.listdir(db_dir) if os.path.isfile(os.path.join(db_dir, f))]
    current_name = next((f for f in db_files if f == "CURRENT"), None)
    manifest_name = next((f for f in db_files if f.startswith("MANIFEST")), None)

    if current_name is None or manifest_name is None:
        raise ValueError("db 目录下缺失 CURRENT 或 MANIFEST 核心指针文件")

    log("读取 CURRENT 指针文件，计算解密密钥...")
    current_path = os.path.join(db_dir, current_name)
    with open(current_path, "rb") as f:
        current_bytes = f.read()

    try:
        key = derive_key(current_bytes, manifest_name)
        encrypted = True
        log("检测到网易加密，已成功计算解密密钥")
    except ValueError:
        # 未加密的存档，直接复制
        key = None
        encrypted = False
        log("该存档未加密，将原样复制")

    # 准备输出目录
    if os.path.isdir(dst_dir):
        shutil.rmtree(dst_dir)
    os.makedirs(dst_dir, exist_ok=True)

    # 复制外部元数据（level.dat 等）
    log("复制存档元数据文件...")
    for name in os.listdir(src_dir):
        sp = os.path.join(src_dir, name)
        if os.path.isfile(sp):
            shutil.copy2(sp, os.path.join(dst_dir, name))

    # 解密 db 目录
    log("解密并导出 LevelDB 数据库...")
    dst_db = os.path.join(dst_dir, "db")
    os.makedirs(dst_db, exist_ok=True)

    total = len(db_files)
    for i, name in enumerate(sorted(db_files)):
        sp = os.path.join(db_dir, name)
        dp = os.path.join(dst_db, name)
        with open(sp, "rb") as f:
            data = f.read()
        if encrypted and key is not None:
            data = decrypt_bytes(data, key)
        with open(dp, "wb") as f:
            f.write(data)
        if progress_cb:
            progress_cb(i + 1, total)

    log(f"解密完成，输出目录：{dst_dir}")
    return dst_dir


if __name__ == "__main__":
    import sys
    if len(sys.argv) < 3:
        print("用法: python netease_decrypt.py <网易存档目录> <输出目录>")
        sys.exit(1)
    result = decrypt_world(
        sys.argv[1], sys.argv[2],
        log_cb=lambda m: print(m),
        progress_cb=lambda i, n: print(f"  {i}/{n}") if i % 100 == 0 or i == n else None,
    )
    print("结果:", result)
