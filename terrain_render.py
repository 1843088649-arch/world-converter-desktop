#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
基岩版存档「真实地形颜色」渲染（1:1 移植自安卓端 BedrockTerrainRenderer.kt）

从基岩版 LevelDB 的 SubChunkPrefix（tag 0x2F）记录中解析每个 16×16×16 子区块的方块数据，
找到每个 (x, z) 位置地表最高处的非空气方块，按 assets/block_colors.json（源自 BlockGraver
blocks.json5）里的颜色渲染成逐方块俯视地形图。

与安卓一致的策略：
  - 输出按 1024×1024 瓦片切分（每张 PNG ≈ 数 MB），突破「单张位图 100MB 画布上限」
  - 全部瓦片总字节上限 480MB（≈ 500MB），超出才按 2 的幂次降采样（1 像素 = N×N 方块）
  - 按瓦片行→列→区块顺序渐进渲染，每完成一个瓦片即通过回调通知（前端逐片显示）
  - 过滤异常垃圾坐标（|cx|,|cz| > 100000），用 64 位整数计算范围防溢出
"""

import json
import os
import struct

import numpy as np

TAG_SUBCHUNK = 0x2F
BG_RGBA = (26, 26, 26, 255)
TILE_SIZE = 1024
MAX_TOTAL_BITMAP_BYTES = 480_000_000
MAX_CHUNK_COORD = 100_000


def load_color_map(json_path):
    """加载方块颜色表：{minecraft:xxx: 0xRRGGBB} → {name: (r, g, b)}。"""
    with open(json_path, "r", encoding="utf-8") as f:
        raw = json.load(f)
    table = {}
    for k, v in raw.items():
        try:
            c = int(v)
        except (TypeError, ValueError):
            continue
        if c == 0:
            continue
        table[k] = ((c >> 16) & 0xFF, (c >> 8) & 0xFF, c & 0xFF)
    return table


# ---------------- NBT palette 解析（little-endian，提取每个 compound 的 name 字段） ----------------

def _read_str(data, pos, n):
    if pos + 2 > n:
        return "", n
    ln = data[pos] | (data[pos + 1] << 8)
    pos += 2
    if ln > n - pos:
        return "", n
    return data[pos:pos + ln].decode("utf-8", "replace"), pos + ln


def _skip_element(data, pos, tag, n):
    """跳过指定 tag 类型的一个元素（内容部分，不含名字/标签头）。"""
    if tag == 0x0A:
        return _skip_compound(data, pos, n)
    if tag == 0x08:
        return _read_str(data, pos, n)[1]
    if tag == 0x01:
        return pos + 1
    if tag == 0x02:
        return pos + 2
    if tag == 0x03:
        return pos + 4
    if tag == 0x04:
        return pos + 8
    if tag == 0x05:
        return pos + 4
    if tag == 0x06:
        return pos + 8
    if tag == 0x07:
        if pos + 4 > n:
            return n
        ln = struct.unpack_from("<i", data, pos)[0]
        return pos + 4 + max(0, ln)
    if tag == 0x0B:
        if pos + 4 > n:
            return n
        ln = struct.unpack_from("<i", data, pos)[0]
        return pos + 4 + max(0, ln) * 4
    if tag == 0x0C:
        if pos + 4 > n:
            return n
        ln = struct.unpack_from("<i", data, pos)[0]
        return pos + 4 + max(0, ln) * 8
    if tag == 0x09:
        if pos + 5 > n:
            return n
        elem = data[pos]
        ln = struct.unpack_from("<i", data, pos + 1)[0]
        pos += 5
        if ln < 0 or ln > 1_000_000:
            return n
        for _ in range(ln):
            if pos >= n:
                break
            pos = _skip_element(data, pos, elem, n)
        return pos
    return n if tag != 0 else pos


def _skip_compound(data, pos, n):
    """跳过整个 compound 内容（含嵌套），直到匹配的 End tag。"""
    depth = 1
    while depth > 0 and pos < n:
        tag = data[pos]
        pos += 1
        if tag == 0x00:
            depth -= 1
            continue
        _, pos = _read_str(data, pos, n)  # 字段名
        if tag == 0x0A:
            depth += 1
        else:
            pos = _skip_element(data, pos, tag, n)
    return pos


def _read_compound_name(data, pos, n):
    """读取 compound 内容，提取 name 字符串字段，其余字段跳过。"""
    result = None
    while pos < n:
        tag = data[pos]
        pos += 1
        if tag == 0x00:
            break
        field_name, pos = _read_str(data, pos, n)
        if tag == 0x08:
            val, pos = _read_str(data, pos, n)
            if field_name == "name":
                result = val
        else:
            pos = _skip_element(data, pos, tag, n)
    return result, pos


def _parse_palette_names(data, count):
    """从连续 little-endian NBT compound 中提取每个条目的 name 字段。"""
    names = []
    pos = 0
    n = len(data)
    while len(names) < count and pos < n:
        tag = data[pos]
        if tag != 0x0A:
            break
        pos += 1
        _, pos = _read_str(data, pos, n)  # 根标签名（通常为空）
        name, pos = _read_compound_name(data, pos, n)
        names.append(name or "")
    return names


def parse_subchunk(value, color_table):
    """
    解析 subchunk value。
    返回 (pal_rgb uint8[P,3], pal_valid bool[P], indices int32[4096])；失败返回 None。
    XZY 顺序：i = x*256 + z*16 + y
    """
    n = len(value)
    if n < 3:
        return None
    version = value[0]
    if version not in (8, 9):
        return None
    off = 3 if version == 9 else 2
    if off >= n:
        return None
    header = value[off]
    off += 1
    bits = header >> 1
    if bits not in (1, 2, 3, 4, 5, 6, 8, 16):
        return None
    ipw = 32 // bits
    wc = (4096 + ipw - 1) // ipw
    wb = wc * 4
    if off + wb > n:
        return None
    words = np.frombuffer(value, dtype="<u4", count=wc, offset=off)
    off += wb
    if off + 4 > n:
        return None
    pal_count = struct.unpack_from("<i", value, off)[0]
    off += 4
    if pal_count < 0 or pal_count > 65536:
        return None
    names = _parse_palette_names(value[off:], pal_count)

    idx = np.arange(4096, dtype=np.int32)
    widx = idx // ipw
    shift = (idx % ipw) * bits
    mask = (1 << bits) - 1
    indices = ((words[widx] >> shift) & mask).astype(np.int32)

    p = len(names)
    pal_rgb = np.zeros((p, 3), dtype=np.uint8)
    pal_valid = np.zeros(p, dtype=bool)
    for i, nm in enumerate(names):
        c = color_table.get(nm)
        if c is not None:
            pal_rgb[i] = c
            pal_valid[i] = True
    return pal_rgb, pal_valid, indices


def _ceil_div(a, b):
    return (a + b - 1) // b


def render_terrain(db_dir, tiles_dir, color_table, on_tile=None, on_log=None, progress=None, on_meta=None):
    """
    渲染一个基岩版 db 目录的主世界地形，输出为瓦片 PNG。

    :param db_dir: 存档的 db 目录（含 CURRENT / MANIFEST / *.ldb）
    :param tiles_dir: 瓦片 PNG 输出目录
    :param color_table: load_color_map() 的结果
    :param on_tile: 回调 on_tile(col, row, path)
    :param on_log: 日志回调 on_log(msg)
    :param progress: 进度回调 progress(done, total)
    :param on_meta: 预扫描完成后的元信息回调 on_meta(info)（此时尚未渲染瓦片）
    :return: 结果元信息 dict（width/height/raw_width/raw_height/block_scale/tiles_cols/tiles_rows/...）
    """
    import leveldb
    from PIL import Image

    def log(msg):
        if on_log:
            on_log(msg)

    os.makedirs(tiles_dir, exist_ok=True)
    db = leveldb.LevelDB(db_dir)
    try:
        # 1. 预扫描：只记录每个区块有哪些 subY
        sub_by_chunk = {}
        for key, _val in db.iterate():
            if len(key) == 10 and key[8] == TAG_SUBCHUNK:
                cx, cz = struct.unpack_from("<ii", key, 0)
                if cx < -MAX_CHUNK_COORD or cx > MAX_CHUNK_COORD or cz < -MAX_CHUNK_COORD or cz > MAX_CHUNK_COORD:
                    continue
                sub_y = struct.unpack_from("<b", key, 9)[0]
                sub_by_chunk.setdefault((cx, cz), []).append(sub_y)

        log(f"已读取 {len(sub_by_chunk)} 个区块")
        if not sub_by_chunk:
            raise ValueError("未找到区块数据（可能不是基岩版存档或存档损坏）")

        # 2. 计算方块坐标范围
        cxs = [c[0] for c in sub_by_chunk]
        czs = [c[1] for c in sub_by_chunk]
        min_bx = min(cxs) * 16
        max_bx = max(cxs) * 16 + 15
        min_bz = min(czs) * 16
        max_bz = max(czs) * 16 + 15
        raw_w = max_bx - min_bx + 1
        raw_h = max_bz - min_bz + 1

        # 3. 自适应降采样（2 的幂次，保证区块对齐瓦片）
        scale = 1
        while True:
            out_w = _ceil_div(raw_w, scale)
            out_h = _ceil_div(raw_h, scale)
            if out_w * out_h * 4 <= MAX_TOTAL_BITMAP_BYTES:
                break
            scale *= 2
        if scale > 1:
            log(f"地形 {raw_w}×{raw_h} 方块超过上限，降采样为 {out_w}×{out_h}（1像素≈{scale}×{scale}方块）")
        else:
            log(f"地形范围 {raw_w}×{raw_h} 方块（瓦片化输出）")

        tile_cols = _ceil_div(out_w, TILE_SIZE)
        tile_rows = _ceil_div(out_h, TILE_SIZE)

        # 4. 按瓦片行→列→区块排序，渐进渲染
        def chunk_order(c):
            cx, cz = c
            bpx = (cx * 16 - min_bx) // scale
            bpz = (cz * 16 - min_bz) // scale
            return (bpz // TILE_SIZE, bpx // TILE_SIZE, cz, cx)

        chunks = sorted(sub_by_chunk.keys(), key=chunk_order)
        total = len(chunks)

        meta = {
            "mode": "terrain",
            "width": out_w,
            "height": out_h,
            "raw_width": raw_w,
            "raw_height": raw_h,
            "block_scale": scale,
            "tile_size": TILE_SIZE,
            "tiles_cols": tile_cols,
            "tiles_rows": tile_rows,
            "total_chunks": total,
            "tiles": [],
        }
        if on_meta:
            on_meta(meta)

        cur_col = cur_row = -1
        cur_w = cur_h = 0
        tile_px = None
        tiles_meta = []

        def flush_tile():
            nonlocal tile_px, cur_col, cur_row
            if tile_px is None or cur_col < 0:
                return
            img = Image.fromarray(tile_px, "RGBA")
            path = os.path.join(tiles_dir, f"tile_{cur_col}_{cur_row}.png")
            img.save(path, "PNG", compress_level=1)
            tiles_meta.append([cur_col, cur_row])
            if on_tile:
                on_tile(cur_col, cur_row, path)
            tile_px = None
            cur_col = cur_row = -1

        if progress:
            progress(0, total)

        for i, (cx, cz) in enumerate(chunks):
            bpx = (cx * 16 - min_bx) // scale
            bpz = (cz * 16 - min_bz) // scale
            tc = bpx // TILE_SIZE
            tr = bpz // TILE_SIZE
            if (tc, tr) != (cur_col, cur_row):
                flush_tile()
                cur_col, cur_row = tc, tr
                cur_w = min(TILE_SIZE, out_w - tc * TILE_SIZE)
                cur_h = min(TILE_SIZE, out_h - tr * TILE_SIZE)
                tile_px = np.empty((cur_h, cur_w, 4), dtype=np.uint8)
                tile_px[:] = BG_RGBA
            local_bx = bpx - cur_col * TILE_SIZE
            local_bz = bpz - cur_row * TILE_SIZE

            sub_ys = sorted(sub_by_chunk[(cx, cz)], reverse=True)
            found = np.zeros((16, 16), dtype=bool)
            base_key = struct.pack("<ii", cx, cz)
            for sub_y in sub_ys:
                if found.all():
                    break
                key = base_key + bytes((TAG_SUBCHUNK, sub_y & 0xFF))
                try:
                    value = db.get(key)
                except Exception:
                    continue
                if not value:
                    continue
                parsed = parse_subchunk(value, color_table)
                if parsed is None:
                    continue
                pal_rgb, pal_valid, indices = parsed
                cols = indices.reshape(16, 16, 16)  # [x][z][y]
                valid = pal_valid[cols]
                has = valid.any(axis=2)
                new = has & (~found)
                if new.any():
                    rev = valid[:, :, ::-1]  # 索引 0 = y15
                    top_idx = rev.argmax(axis=2)  # 0..15
                    ys = 15 - top_idx
                    xg, zg = np.nonzero(new)
                    yg = ys[xg, zg]
                    ci = cols[xg, zg, yg]
                    rgb = pal_rgb[ci]  # (K,3)
                    tx = local_bx + xg // scale
                    tz = local_bz + zg // scale
                    m = (tx >= 0) & (tx < cur_w) & (tz >= 0) & (tz < cur_h)
                    if m.all():
                        tile_px[tz, tx, :3] = rgb
                    elif m.any():
                        tile_px[tz[m], tx[m], :3] = rgb[m]
                found |= has

            if progress:
                progress(i + 1, total)

        flush_tile()
        log(f"渲染完成 {len(chunks)} 个区块（瓦片 {tile_cols}×{tile_rows}）")
        meta["tiles"] = tiles_meta
        return meta
    finally:
        try:
            db.close()
        except Exception:
            pass


if __name__ == "__main__":
    import sys

    if len(sys.argv) < 3:
        print("用法: python terrain_render.py <存档目录> <瓦片输出目录>")
        sys.exit(1)
    here = os.path.dirname(os.path.abspath(__file__))
    cmap = load_color_map(os.path.join(here, "block_colors.json"))
    src = sys.argv[1]
    db_dir = os.path.join(src, "db") if os.path.isdir(os.path.join(src, "db")) else src
    info = render_terrain(
        db_dir,
        sys.argv[2],
        cmap,
        on_log=print,
        progress=lambda i, n: None,
    )
    print(json.dumps({k: v for k, v in info.items() if k != "tiles"}, ensure_ascii=False, indent=2))
