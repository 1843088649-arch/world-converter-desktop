# -*- mode: python ; coding: utf-8 -*-
# PyInstaller 打包配置 —— macOS（生成 .app）
# 用法：pyinstaller build_macos.spec
import os

from PyInstaller.utils.hooks import collect_data_files

HERE = os.path.dirname(os.path.abspath(SPEC))

# 数据文件作为 binaries 收集（进 Frameworks/_MEIPASS），
# 避免 BUNDLE 模式把 datas 放到 Contents/Resources 导致路径不匹配。
_extra_binaries = []
_extra_binaries += collect_data_files(
    "PyMCTranslate", includes=["build_number.json", "min_json/**/*.json.gz"]
)
_extra_binaries.append(
    (os.path.join(HERE, "web", "templates", "index.html"), "templates")
)
# 工作室 logo 图片（前端 /logo/<name> 路由引用）
_extra_binaries.append(
    (os.path.join(HERE, "web", "templates", "logo_ns.png"), "templates")
)
_extra_binaries.append(
    (os.path.join(HERE, "web", "templates", "logo_zl.png"), "templates")
)
# 方块颜色表（地图预览真实地形颜色渲染用）
_extra_binaries.append(
    (os.path.join(HERE, "web", "templates", "block_colors.json"), "templates")
)

a = Analysis(
    [os.path.join(HERE, "app.py")],
    pathex=[HERE],
    binaries=_extra_binaries,
    datas=[],
    hiddenimports=["leveldb", "leveldb._leveldb", "PIL.Image"],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Minecraft世界转换器",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="Minecraft世界转换器",
)

app = BUNDLE(
    coll,
    name="Minecraft世界转换器.app",
    icon=os.path.join(HERE, "app_icon", "icon.icns"),
    bundle_identifier="com.minecraft.converter",
    info_plist={
        "NSHighResolutionCapable": True,
        "CFBundleDisplayName": "Minecraft 世界转换器",
        "CFBundleShortVersionString": "2.2.1",
    },
)
