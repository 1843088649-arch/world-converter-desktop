#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Minecraft 世界转换器（基于 Amulet）

支持：
  - Java 版 ↔ 基岩版（Bedrock/网易版）双向转换
  - 同平台不同版本转换（如 Java 1.21.x → Java 26.x，或反之）

用法示例：
  # 基岩版 → Java 1.21.1
  python converter.py 源存档 bedrock 1.21.1 输出目录

  # 基岩版 → Java 26.3.0
  python converter.py 源存档 bedrock 26.3.0 输出目录

  # Java → 基岩版
  python converter.py 源存档 java 1.21.90 输出目录

  # 只转主世界 + 补全高度图/光照
  python converter.py 源存档 bedrock 1.21.1 输出目录 --only-overworld --fix-lighting

运行环境：Python 3.12 + amulet-core（本程序依赖项目内 .venv312 虚拟环境）。

本程序已内置处理以下 Amulet 转换的常见坑：
  1. 负高度(y<0)方块丢失 —— 转换前先写入正确的 WorldGenSettings。
  2. 超平坦世界生成器错误 —— 自动检测源世界是否为超平坦，并同步到目标。
  3. 26.x(数据版本≥4771) 的独立 world_gen_settings.dat 文件。
  4. 高度图/光照缺失（可选修复，--fix-lighting）。
"""

import argparse
import io
import json
import os
import shutil
import struct
import sys
import time

import numpy as np

import amulet
from amulet.level.formats.anvil_world import AnvilFormat
from amulet.level.formats.leveldb_world import LevelDBFormat
from amulet_nbt import (
    load,
    CompoundTag,
    ListTag,
    StringTag,
    IntTag,
    LongTag,
    ByteTag,
    NamedTag,
)

# 数据版本 ≥ 此值时，WorldGenSettings 存独立文件 data/minecraft/world_gen_settings.dat
JAVA_DATA_VERSION_THRESHOLD = 4771

# ==================== 版本号解析 ====================


def parse_version(s: str):
    """把 '1.21.1' / '1.21.90' / '26.3.0' 解析成 3 元组 (major, minor, patch)。"""
    parts = str(s).strip().split(".")
    nums = [int(p) for p in parts if p.isdigit()]
    if not nums:
        raise ValueError(f"无法解析版本号: {s!r}")
    while len(nums) < 3:
        nums.append(0)
    return tuple(nums[:3])


def resolve_version(tm, platform: str, version):
    """在 amulet 的版本列表里找目标版本。

    amulet 的版本列表是离散的（例如 Java 没有单独的 1.21.1，只有 1.21.0，
    二者数据版本相同）。找不到精确匹配时，取同 major.minor 下 patch 最接近者。
    """
    versions = tm.version_numbers(platform)
    v = tuple(version)
    if v in versions:
        return v
    # 同 major.minor 的候选
    same = [x for x in versions if x[0] == v[0] and x[1] == v[1]]
    if same:
        le = [x for x in same if x[2] <= v[2]]
        if le:
            return max(le)  # 取 patch ≤ 目标里最大的（最接近）
        return min(same)  # 全部大于目标，取最小
    # 连 major.minor 都没有，取整体最近
    return min(
        versions,
        key=lambda x: (abs(x[0] - v[0]), abs(x[1] - v[1]), abs(x[2] - v[2])),
    )


# ==================== 源世界读取 ====================


def read_bedrock_level_dat(path: str):
    """读基岩版 level.dat（8 字节头 + 小端序 NBT）。"""
    with open(path, "rb") as f:
        data = f.read()
    _ver, length = struct.unpack("<ii", data[:8])
    tag = load(io.BytesIO(data[8:]), compressed=False, little_endian=True)
    return tag.compound


def read_java_level_dat(path: str):
    """读 Java 版 level.dat（gzip 大端序 NBT）。"""
    return load(path).compound


def detect_flat(source_path: str, platform: str):
    """检测源世界是否为超平坦（Flat/Superflat）世界。返回 (是否平坦, 平坦层配置或None)。"""
    if platform == "bedrock":
        root = read_bedrock_level_dat(os.path.join(source_path, "level.dat"))
        flat_layers = None
        if "FlatWorldLayers" in root:
            try:
                fwl = json.loads(root["FlatWorldLayers"].py_str)
                flat_layers = (
                    [(l["block_name"], l["count"]) for l in fwl.get("block_layers", [])],
                    fwl.get("biome_id", 1),
                )
            except Exception:
                flat_layers = None
        gen = root.get("Generator", None)
        is_flat = (gen is not None and gen.py_int == 2) or flat_layers is not None
        return is_flat, flat_layers
    else:  # java
        root = read_java_level_dat(os.path.join(source_path, "level.dat"))
        data = root.get("Data", None)
        if data is None:
            return False, None
        if "generatorName" in data:
            return data["generatorName"].py_str == "flat", None
        wgs = data.get("WorldGenSettings", None)
        if wgs is not None and "dimensions" in wgs:
            ov = wgs["dimensions"].get("minecraft:overworld", None)
            if ov is not None and "generator" in ov:
                gen = ov["generator"]
                gtype = gen.get("type", None)
                return (gtype is not None and gtype.py_str == "minecraft:flat"), None
        return False, None


def detect_source(source_path: str, level):
    """汇总源世界信息。返回 dict。"""
    platform = level.level_wrapper.platform
    version = level.level_wrapper.version
    name = level.level_wrapper.level_name

    is_flat, flat_layers = detect_flat(source_path, platform)

    seed = None
    spawn = None
    gametype = None
    try:
        if platform == "bedrock":
            root = read_bedrock_level_dat(os.path.join(source_path, "level.dat"))
            for k in ("RandomSeed", "worldStartCount"):
                if k in root:
                    seed = root[k].py_data
                    break
            if all(k in root for k in ("SpawnX", "SpawnY", "SpawnZ")):
                spawn = (root["SpawnX"].py_int, root["SpawnY"].py_int, root["SpawnZ"].py_int)
            if "GameType" in root:
                gametype = root["GameType"].py_int
        else:
            root = read_java_level_dat(os.path.join(source_path, "level.dat"))
            data = root.get("Data", {})
            if "RandomSeed" in data:
                seed = data["RandomSeed"].py_data
            if all(k in data for k in ("SpawnX", "SpawnY", "SpawnZ")):
                spawn = (data["SpawnX"].py_int, data["SpawnY"].py_int, data["SpawnZ"].py_int)
            if "GameType" in data:
                gametype = data["GameType"].py_int
    except Exception as e:
        print(f"  [警告] 读取源元数据失败: {e}")

    return {
        "platform": platform,
        "version": version,
        "name": name,
        "is_flat": is_flat,
        "flat_layers": flat_layers,
        "seed": seed,
        "spawn": spawn,
        "gametype": gametype,
    }


# ==================== 目标世界创建 ====================

# 基岩 block_name → Java block 名（用于平坦世界层）
BEDROCK_TO_JAVA_BLOCK = {
    "minecraft:grass": "minecraft:grass_block",
    "minecraft:tallgrass": "minecraft:grass",
}

# 基岩 biome_id → Java biome（常见项）
BEDROCK_BIOME = {
    1: "minecraft:plains",
    2: "minecraft:desert",
    37: "minecraft:the_void",
}


def build_flat_generator(layers, biome):
    """构建 Java 平坦世界生成器（minecraft:flat）。layers: [(block_name, count)]。"""
    nbt_layers = ListTag(
        [
            CompoundTag(
                {
                    "height": IntTag(cnt),
                    "block": StringTag(BEDROCK_TO_JAVA_BLOCK.get(bn, bn)),
                }
            )
            for bn, cnt in layers
        ]
    )
    biome_str = BEDROCK_BIOME.get(biome, "minecraft:plains")
    settings = CompoundTag(
        {
            "layers": nbt_layers,
            "biome": StringTag(biome_str),
            "features": ByteTag(0),
            "lakes": ByteTag(0),
            "structure_overrides": ListTag([]),
        }
    )
    return CompoundTag({"type": StringTag("minecraft:flat"), "settings": settings})


def build_noise_generator():
    """构建 Java 正常（噪声）世界生成器（minecraft:noise）。"""
    bs = CompoundTag(
        {"type": StringTag("minecraft:multi_noise"), "preset": StringTag("minecraft:overworld")}
    )
    return CompoundTag(
        {
            "type": StringTag("minecraft:noise"),
            "settings": StringTag("minecraft:overworld"),
            "biome_source": bs,
        }
    )


def build_world_gen_settings(seed, is_flat, flat_layers):
    """构建 WorldGenSettings 复合标签（三个维度）。"""
    def dim(type_name, generator):
        return CompoundTag({"type": StringTag(type_name), "generator": generator})

    if is_flat:
        layers = flat_layers[0] if flat_layers else [
            ("minecraft:bedrock", 1),
            ("minecraft:dirt", 2),
            ("minecraft:grass", 1),
        ]
        biome = flat_layers[1] if flat_layers else 1
        ov_gen = build_flat_generator(layers, biome)
    else:
        ov_gen = build_noise_generator()

    nether_gen = build_noise_generator()
    nether_gen["settings"] = StringTag("minecraft:nether")
    nether_gen["biome_source"]["preset"] = StringTag("minecraft:nether")
    end_gen = build_noise_generator()
    end_gen["settings"] = StringTag("minecraft:end")
    end_bs = CompoundTag({"type": StringTag("minecraft:the_end")})
    end_gen["biome_source"] = end_bs

    dims = CompoundTag(
        {
            "minecraft:overworld": dim("minecraft:overworld", ov_gen),
            "minecraft:the_nether": dim("minecraft:the_nether", nether_gen),
            "minecraft:the_end": dim("minecraft:the_end", end_gen),
        }
    )
    wgs = CompoundTag({"seed": LongTag(seed if seed is not None else 0), "dimensions": dims})
    return wgs


def create_java_world_old_format(dst, level, info, target_version, overwrite):
    """创建 Java 目标世界（数据版本 < 4771：WorldGenSettings 在 level.dat 里）。

    必须先写好带 WorldGenSettings 的 level.dat，再用 AnvilFormat.open() 打开，
    否则 amulet 会把维度高度误判成旧版 0~256，导致 y<0 方块丢失。
    """
    if os.path.isdir(dst):
        if overwrite:
            shutil.rmtree(dst)
        else:
            raise FileExistsError(f"输出目录已存在: {dst}")
    os.makedirs(dst, exist_ok=True)

    tm = level.translation_manager
    data_version = tm.get_version("java", target_version).data_version
    seed = info["seed"] if info["seed"] is not None else 0

    data = CompoundTag()
    data["version"] = IntTag(19133)
    data["DataVersion"] = IntTag(data_version)
    data["LevelName"] = StringTag(info["name"])
    if info["spawn"]:
        data["SpawnX"] = IntTag(info["spawn"][0])
        data["SpawnY"] = IntTag(info["spawn"][1])
        data["SpawnZ"] = IntTag(info["spawn"][2])
    data["GameType"] = IntTag(info["gametype"] if info["gametype"] is not None else 1)
    data["RandomSeed"] = LongTag(seed)
    data["WorldGenSettings"] = build_world_gen_settings(
        seed, info["is_flat"], info["flat_layers"]
    )
    NamedTag(CompoundTag({"Data": data})).save_to(os.path.join(dst, "level.dat"))

    out = AnvilFormat(dst)
    out.translation_manager = tm
    out.open()
    return out


def create_java_world_new_format(dst, level, info, target_version, overwrite):
    """创建 Java 目标世界（数据版本 ≥ 4771：WorldGenSettings 存独立文件）。"""
    out = AnvilFormat(dst)
    out.translation_manager = level.translation_manager
    out.create_and_open("java", target_version, overwrite=overwrite)

    # 补元数据
    d = out.root_tag.compound["Data"]
    d["LevelName"] = StringTag(info["name"])
    if info["spawn"]:
        d["SpawnX"] = IntTag(info["spawn"][0])
        d["SpawnY"] = IntTag(info["spawn"][1])
        d["SpawnZ"] = IntTag(info["spawn"][2])
    d["GameType"] = IntTag(info["gametype"] if info["gametype"] is not None else 1)
    if info["seed"] is not None:
        d["RandomSeed"] = LongTag(info["seed"])

    # 写独立 world_gen_settings.dat（26.x 必需，否则种子会随机）
    seed = info["seed"] if info["seed"] is not None else 0
    wgs = build_world_gen_settings(seed, info["is_flat"], info["flat_layers"])
    os.makedirs(os.path.join(dst, "data", "minecraft"), exist_ok=True)
    NamedTag(CompoundTag({"data": wgs})).save_to(
        os.path.join(dst, "data", "minecraft", "world_gen_settings.dat")
    )
    return out


def create_bedrock_world(dst, level, info, target_version, overwrite):
    """创建基岩版目标世界（LevelDB）。"""
    out = LevelDBFormat(dst)
    out.translation_manager = level.translation_manager
    out.create_and_open("bedrock", target_version, overwrite=overwrite)

    # 补元数据（基岩 level.dat 顶层无 Data 包裹）
    root = out.root_tag
    root["LevelName"] = StringTag(info["name"])
    if info["seed"] is not None:
        root["RandomSeed"] = LongTag(info["seed"])
    if info["spawn"]:
        root["SpawnX"] = IntTag(info["spawn"][0])
        root["SpawnY"] = IntTag(info["spawn"][1])
        root["SpawnZ"] = IntTag(info["spawn"][2])
    root["GameType"] = IntTag(info["gametype"] if info["gametype"] is not None else 1)
    if info["is_flat"]:
        root["Generator"] = IntTag(2)
        layers = info["flat_layers"][0] if info["flat_layers"] else [
            ("minecraft:bedrock", 1),
            ("minecraft:dirt", 2),
            ("minecraft:grass", 1),
        ]
        fwl = {
            "biome_id": info["flat_layers"][1] if info["flat_layers"] else 1,
            "block_layers": [{"block_name": bn, "count": c} for bn, c in layers],
            "encoding_version": 6,
            "structure_options": None,
            "world_version": "version.post_1_18",
        }
        root["FlatWorldLayers"] = StringTag(json.dumps(fwl, ensure_ascii=False))
    return out


def create_target_world(dst, level, info, target_platform, target_version, overwrite):
    """根据目标平台/版本创建目标世界，返回可写的 FormatWrapper。"""
    if target_platform == "bedrock":
        return create_bedrock_world(dst, level, info, target_version, overwrite)
    else:  # java
        tm = level.translation_manager
        data_version = tm.get_version("java", target_version).data_version
        if data_version >= JAVA_DATA_VERSION_THRESHOLD:
            return create_java_world_new_format(dst, level, info, target_version, overwrite)
        else:
            return create_java_world_old_format(dst, level, info, target_version, overwrite)


# ==================== 高度图 / 光照修复（可选） ====================

AIR = {"air", "cave_air", "void_air"}
WATER = {"water", "flowing_water", "bubble_column"}
LAVA = {"lava", "flowing_lava"}

NON_SOLID = {
    "air", "cave_air", "void_air", "water", "flowing_water", "lava", "flowing_lava",
    "bubble_column", "plant", "double_plant", "sapling", "carpet", "mushroom",
    "brown_mushroom", "red_mushroom", "sugar_cane", "bamboo", "bamboo_sapling", "kelp",
    "seagrass", "sea_pickle", "coral", "coral_fan", "button", "lever", "pressure_plate",
    "light_weighted_pressure_plate", "heavy_weighted_pressure_plate", "light", "bars",
    "chain", "end_rod", "torch", "wall_torch", "soul_torch", "soul_wall_torch",
    "redstone_torch", "redstone_wall_torch", "redstone_wire", "repeater", "comparator",
    "daylight_detector", "tripwire", "tripwire_hook", "rail", "powered_rail",
    "detector_rail", "activator_rail", "glass_pane", "stained_glass_pane", "wall_sign",
    "sign", "hanging_sign", "wall_hanging_sign", "vine", "twisting_vines", "weeping_vines",
    "cave_vines", "ladder", "cobweb", "snow", "snow_layer", "candle", "lantern",
    "soul_lantern", "flower_pot", "potted_plant", "scaffolding", "banner", "wall_banner",
}

SKY_TRANSPARENT = {
    "air", "cave_air", "void_air", "glass", "stained_glass", "glass_pane",
    "stained_glass_pane", "bars", "chain", "end_rod", "light", "torch", "wall_torch",
    "soul_torch", "soul_wall_torch", "redstone_torch", "redstone_wall_torch", "lantern",
    "soul_lantern", "candle", "lever", "button", "pressure_plate",
    "light_weighted_pressure_plate", "heavy_weighted_pressure_plate", "redstone_wire",
    "repeater", "comparator", "tripwire", "tripwire_hook", "rail", "powered_rail",
    "detector_rail", "activator_rail", "vine", "twisting_vines", "weeping_vines",
    "cave_vines", "ladder", "plant", "double_plant", "sapling", "carpet", "mushroom",
    "brown_mushroom", "red_mushroom", "sugar_cane", "bamboo", "bamboo_sapling", "kelp",
    "seagrass", "sea_pickle",
}

LIGHT_TRANSPARENT = {
    "glass", "stained_glass", "glass_pane", "stained_glass_pane", "bars", "chain",
    "end_rod", "light", "lantern", "soul_lantern", "candle", "torch", "wall_torch",
    "soul_torch", "soul_wall_torch", "redstone_torch", "redstone_wall_torch",
}

LIGHT_EMISSION = {
    "glowstone": 15, "sea_lantern": 15, "shroomlight": 15, "froglight": 15,
    "lantern": 15, "jack_o_lantern": 15, "beacon": 15, "conduit": 15,
    "torch": 14, "wall_torch": 14, "end_rod": 14, "soul_torch": 10,
    "soul_wall_torch": 10, "soul_lantern": 10, "soul_campfire": 10,
    "redstone_torch": 7, "redstone_wall_torch": 7, "campfire": 15, "fire": 15,
    "lava": 15, "flowing_lava": 15, "magma_block": 3, "brown_mushroom": 1,
    "crying_obsidian": 10, "amethyst_cluster": 5, "large_amethyst_bud": 4,
    "medium_amethyst_bud": 2, "small_amethyst_bud": 1, "redstone_lamp": 15,
    "lit_redstone_lamp": 15, "furnace": 13, "lit_furnace": 13,
    "blast_furnace": 13, "lit_blast_furnace": 13, "smoker": 13, "lit_smoker": 13,
}


def _block_emission(b):
    bn = b.base_name
    props = dict(b.properties) if b.properties else {}
    if bn == "light":
        return int(props.get("level", 15)) if "level" in props else 15
    if bn in ("redstone_lamp", "lit_redstone_lamp", "unlit_redstone_lamp"):
        return 15 if props.get("lit", True) else 0
    return LIGHT_EMISSION.get(bn, 0)


def fix_chunk_lighting(chunk):
    """计算高度图 + 天空光照 + 方块光照，写入 chunk.misc。"""
    sub_chunks = sorted(chunk.blocks.sub_chunks)
    if not sub_chunks:
        return
    cy_min, cy_max = sub_chunks[0], sub_chunks[-1]

    sections = [chunk.blocks.get_sub_chunk(cy) for cy in range(cy_min, cy_max + 1)]
    blocks_xyz = np.concatenate(sections, axis=1)  # [X][Y][Z]

    palette = chunk.block_palette
    names = [palette[i].base_name for i in range(len(palette))]
    name_arr = np.array(names, dtype=object)[blocks_xyz]  # [X][Y][Z]

    is_air = np.isin(name_arr, list(AIR))
    is_water = np.isin(name_arr, list(WATER))
    is_lava = np.isin(name_arr, list(LAVA))
    non_solid = np.isin(name_arr, list(NON_SOLID))
    is_solid = ~is_air & ~is_water & ~is_lava & ~non_solid

    leaf_set = set(n for n in names if "leaves" in n)
    is_leaf = np.isin(name_arr, list(leaf_set)) if leaf_set else np.zeros_like(is_air, dtype=bool)

    sky_reduce = ~np.isin(name_arr, list(SKY_TRANSPARENT))

    def highest(mask):
        rev = mask[:, ::-1, :]
        idx = np.argmax(rev, axis=1)
        top_abs = cy_max * 16 + 15
        has = rev.any(axis=1)
        return np.where(has, top_abs - idx, cy_min * 16).astype(np.int32).T  # [Z][X]

    ws = highest(~is_air)
    of = highest(~is_air & ~is_water)
    mb = highest(is_solid)
    mnl = highest(is_solid & ~is_leaf)
    chunk.misc["height_mapC"] = {
        "WORLD_SURFACE": ws,
        "WORLD_SURFACE_WG": ws,
        "OCEAN_FLOOR": of,
        "OCEAN_FLOOR_WG": of,
        "MOTION_BLOCKING": mb,
        "MOTION_BLOCKING_NO_LEAVES": mnl,
    }

    above = np.cumsum(sky_reduce[:, ::-1, :], axis=1)[:, ::-1, :] - sky_reduce
    sky_xyz = np.clip(15 - above, 0, 15).astype(np.uint8)  # [X][Y][Z]
    sky_yzx = sky_xyz.transpose(1, 2, 0)  # [Y][Z][X]
    sky_dict = {}
    for i, cy in enumerate(range(cy_min, cy_max + 1)):
        sky_dict[cy] = sky_yzx[i * 16:(i + 1) * 16]
    chunk.misc["sky_light"] = sky_dict

    emission = np.zeros(blocks_xyz.shape, dtype=np.int16)
    for idx in range(len(palette)):
        lvl = _block_emission(palette[idx])
        if lvl > 0:
            emission[blocks_xyz == idx] = lvl

    opacity = np.full(blocks_xyz.shape, 15, dtype=np.int16)
    opacity[is_air] = 1
    opacity[is_water | is_lava] = 3
    opacity[np.isin(name_arr, list(LIGHT_TRANSPARENT))] = 0
    if leaf_set:
        opacity[is_leaf] = 1

    light_xyz = emission.copy()
    for _ in range(15):
        new = light_xyz.copy()
        new[1:, :, :] = np.maximum(new[1:, :, :], light_xyz[:-1, :, :] - opacity[1:, :, :])
        new[:-1, :, :] = np.maximum(new[:-1, :, :], light_xyz[1:, :, :] - opacity[:-1, :, :])
        new[:, 1:, :] = np.maximum(new[:, 1:, :], light_xyz[:, :-1, :] - opacity[:, 1:, :])
        new[:, :-1, :] = np.maximum(new[:, :-1, :], light_xyz[:, 1:, :] - opacity[:, :-1, :])
        new[:, :, 1:] = np.maximum(new[:, :, 1:], light_xyz[:, :, :-1] - opacity[:, :, 1:])
        new[:, :, :-1] = np.maximum(new[:, :, :-1], light_xyz[:, :, 1:] - opacity[:, :, :-1])
        light_xyz = new
    block_xyz = np.clip(light_xyz, 0, 15).astype(np.uint8)
    block_yzx = block_xyz.transpose(1, 2, 0)
    block_dict = {}
    for i, cy in enumerate(range(cy_min, cy_max + 1)):
        block_dict[cy] = block_yzx[i * 16:(i + 1) * 16]
    chunk.misc["block_light"] = block_dict

    chunk.misc["isLightOn"] = True


# ==================== 主流程 ====================


def convert(args, progress_callback=None, log=None):
    """执行转换。

    参数：
        args: 需含 source / platform / version / output / only_overworld /
              fix_lighting / overwrite 属性（argparse.Namespace 或任意等价对象）。
        progress_callback: 可选，签名 progress_callback(i, n)，主转换阶段每完成
              i/n 个区块时回调（约 1% 粒度）。
        log: 可选，签名 log(msg)，日志输出；默认打印到 stdout。

    返回：输出目录绝对路径。
    """
    if log is None:
        def log(msg):
            print(msg, flush=True)

    src = os.path.abspath(args.source)
    dst = os.path.abspath(args.output)
    if not os.path.isdir(src):
        raise FileNotFoundError(f"源世界不存在: {src}")

    log(f"== 加载源世界: {src}")
    level = amulet.load_level(src)
    info = detect_source(src, level)
    log(f"  平台: {info['platform']}  版本: {info['version']}  名称: {info['name']}")
    log(f"  超平坦: {'是' if info['is_flat'] else '否'}  "
        f"种子: {info['seed']}  出生点: {info['spawn']}  模式: {info['gametype']}")

    # 解析目标版本
    tm = level.translation_manager
    target_version = resolve_version(tm, args.platform, parse_version(args.version))
    if target_version != tuple(parse_version(args.version)):
        log(f"  [提示] 目标版本 {args.version} 映射到 amulet 支持的 {'.'.join(map(str, target_version))}")

    # 统计区块
    total = 0
    for d in level.dimensions:
        total += len(list(level.level_wrapper.all_chunk_coords(d)))
    log(f"== 总区块数: {total}")

    log(f"== 创建目标世界: {dst} (平台 {args.platform}, 版本 {'.'.join(map(str, target_version))})")
    out = create_target_world(dst, level, info, args.platform, target_version, args.overwrite)
    if args.platform == "java":
        log(f"  目标维度: {list(out.dimensions)}")

    log("== 开始转换（大世界可能耗时较长） ==")
    t0 = time.time()
    last_pct = [-1]

    def progress(i, n):
        if n == 0:
            return
        pct = int(i * 100 / n)
        if progress_callback is not None:
            # Web 模式：1% 粒度，进度条更平滑
            if pct >= last_pct[0] + 1:
                last_pct[0] = pct
                progress_callback(i, n)
        else:
            # CLI 模式：5% 粒度
            if pct >= last_pct[0] + 5:
                last_pct[0] = pct
                log(f"  进度 {pct}% ({i}/{n})")

    level.save(out, progress)

    log("== 保存并关闭 ==")
    out.save()
    out.close()

    # 可选：补全高度图/光照
    if args.fix_lighting:
        log("== 补全高度图/光照（此步骤较慢） ==")
        out2 = amulet.load_level(dst)
        for d in out2.dimensions:
            coords = list(out2.level_wrapper.all_chunk_coords(d))
            for i, (cx, cz) in enumerate(coords):
                try:
                    chunk = out2.level_wrapper.load_chunk(cx, cz, d)
                    fix_chunk_lighting(chunk)
                    out2.level_wrapper.commit_chunk(chunk, d)
                except Exception:
                    pass
                if (i + 1) % 2000 == 0:
                    log(f"  [{d}] {i+1}/{len(coords)}")
        out2.save()
        out2.close()

    # 可选：只保留主世界
    if args.only_overworld and args.platform == "java":
        # 旧格式: region/ + DIM-1 + DIM1；新格式: dimensions/minecraft/<dim>
        for p in ("DIM-1", "DIM1"):
            pth = os.path.join(dst, p)
            if os.path.isdir(pth):
                shutil.rmtree(pth)
                log(f"  已移除维度目录 {p}")
        for dim in ("the_nether", "the_end"):
            pth = os.path.join(dst, "dimensions", "minecraft", dim)
            if os.path.isdir(pth):
                shutil.rmtree(pth)
                log(f"  已移除维度目录 {dim}")

    level.close()
    log(f"\n转换完成，耗时 {time.time() - t0:.0f} 秒")
    log(f"输出目录: {dst}")
    return dst


def main():
    parser = argparse.ArgumentParser(
        description="Minecraft 世界转换器（Java ↔ 基岩版，基于 Amulet）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "示例:\n"
            "  python converter.py 存档 bedrock 1.21.1 输出目录\n"
            "  python converter.py 存档 bedrock 26.3.0 输出目录\n"
            "  python converter.py 存档 java 1.21.90 输出目录\n"
            "  python converter.py 存档 bedrock 1.21.1 输出目录 --only-overworld --fix-lighting\n"
        ),
    )
    parser.add_argument("source", help="源世界目录路径")
    parser.add_argument("platform", choices=["java", "bedrock"], help="目标平台")
    parser.add_argument("version", help="目标版本号，如 1.21.1 / 26.3.0 / 1.21.90")
    parser.add_argument("output", help="输出目录路径")
    parser.add_argument("--only-overworld", action="store_true", help="只保留主世界（移除下界/末地，仅 Java 目标）")
    parser.add_argument("--fix-lighting", action="store_true", help="转换后补全高度图/光照（较慢）")
    parser.add_argument("--overwrite", action="store_true", help="覆盖已存在的输出目录")
    args = parser.parse_args()
    convert(args)


if __name__ == "__main__":
    main()
