#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
存档区块分布俯视图数据提取模块

用 Amulet 读取存档各维度的区块坐标与边界，供前端渲染 2D 区块俯视图。

用法：
  from map_preview import get_chunk_map
  data = get_chunk_map("/path/to/world", "minecraft:overworld")
"""

import amulet

# 维度显示名映射
DIMENSION_NAMES = {
    "minecraft:overworld": "主世界",
    "minecraft:the_nether": "下界",
    "minecraft:the_end": "末地",
}


def get_dimensions(world_path):
    """列出存档包含的维度。"""
    level = amulet.load_level(world_path)
    try:
        return [d for d in level.dimensions]
    finally:
        level.close()


def _filter_outliers(coords, tail=0.005):
    """
    过滤异常区块坐标（网易版存档可能含损坏/越界的区块坐标，会撑爆边界）。

    用 X、Z 各自的 (tail, 1-tail) 分位数作为合理范围，超出则视为异常剔除。
    返回 (过滤后坐标, 剔除数量)。
    """
    if len(coords) < 20:
        return coords, 0
    n = len(coords)
    xs = sorted(c[0] for c in coords)
    zs = sorted(c[1] for c in coords)
    lo = int(n * tail)
    hi = int(n * (1 - tail))
    x_lo, x_hi = xs[lo], xs[hi]
    z_lo, z_hi = zs[lo], zs[hi]

    filtered = [c for c in coords if x_lo <= c[0] <= x_hi and z_lo <= c[1] <= z_hi]
    return filtered, len(coords) - len(filtered)


def get_chunk_map(world_path, dimension="minecraft:overworld"):
    """
    读取某维度的区块坐标与边界。

    返回 dict：
      dimension, dimension_label, count,
      chunks: [[cx,cz], ...]（紧凑 int 数组），
      bounds: {min_x, max_x, min_z, max_z},
      removed: 被剔除的异常区块数
    """
    level = amulet.load_level(world_path)
    try:
        if dimension not in level.dimensions:
            raise ValueError(f"存档不含维度 {dimension}，可用维度: {list(level.dimensions)}")

        coords = list(level.level_wrapper.all_chunk_coords(dimension))
        if not coords:
            return {
                "dimension": dimension,
                "dimension_label": DIMENSION_NAMES.get(dimension, dimension),
                "count": 0,
                "chunks": [],
                "bounds": {"min_x": 0, "max_x": 0, "min_z": 0, "max_z": 0},
                "removed": 0,
            }

        # 过滤异常坐标，让俯视图聚焦在主要区域
        filtered, removed = _filter_outliers(coords)
        if not filtered:
            filtered, removed = coords, 0

        min_x = min(c[0] for c in filtered)
        max_x = max(c[0] for c in filtered)
        min_z = min(c[1] for c in filtered)
        max_z = max(c[1] for c in filtered)

        return {
            "dimension": dimension,
            "dimension_label": DIMENSION_NAMES.get(dimension, dimension),
            "count": len(filtered),
            "chunks": [[c[0], c[1]] for c in filtered],
            "bounds": {"min_x": min_x, "max_x": max_x, "min_z": min_z, "max_z": max_z},
            "removed": removed,
        }
    finally:
        level.close()


if __name__ == "__main__":
    import sys
    import json
    if len(sys.argv) < 2:
        print("用法: python map_preview.py <存档目录> [维度]")
        sys.exit(1)
    dim = sys.argv[2] if len(sys.argv) > 2 else "minecraft:overworld"
    data = get_chunk_map(sys.argv[1], dim)
    # 打印摘要（不打印全部坐标，避免刷屏）
    print(json.dumps({
        "dimension": data["dimension"],
        "dimension_label": data["dimension_label"],
        "count": data["count"],
        "bounds": data["bounds"],
    }, ensure_ascii=False, indent=2))
