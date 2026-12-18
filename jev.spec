# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 打包定义，CI（.github/workflows/release.yml）和 build.bat 共用这一份。
onedir 而不是 onefile：onefile 每次启动都要解压，慢且占临时盘。
只在 Windows 上跑；运行时读取本机 WeFlow CLI，不打包截图/OCR 组件。"""
from PyInstaller.utils.hooks import collect_all

NAME = "wechat-wingman"

hiddenimports = [
    # spawn 出来的只读数据子进程按名字 import app.worker；
    # 父进程这边 engine 也是运行时才走到，一并钉死，别指望静态分析都能扫出来
    "app.worker", "app.overlay", "app.settings", "app.message_store",
    "app.version", "app.update", "app.wechat_data", "sqlite3",
    "core.engine", "core.draft", "core.jev_client", "core.questions", "core.providers",
    "core.llm", "core.vision", "core.relationship", "core.keyinfo", "core.style_distill",
]
datas, binaries = [], []
for pkg in (
    "qfluentwidgets",        # qss / 图标资源
    # 模型 SDK：core/llm.py 和 jev_client 里是函数内 import，静态分析扫不到，必须显式收
    "openai",
    "typesafe_sdk",
    "anthropic",
    "google.genai",
    "certifi",               # httpx 的 CA 证书包；certifi 的官方 hook 通常收得到，这里写明白省得漏
):
    d, b, h = collect_all(pkg)
    datas += d
    binaries += b
    hiddenimports += h

excludes = [
    # 确认没人用；PIL 仍用于界面小图标和视觉测试
    "tkinter", "matplotlib", "scipy", "pandas",
] + ["PySide6." + m for m in (
    # 留着 QtCore / QtGui / QtWidgets / QtSvg / QtSvgWidgets / QtXml —— import qfluentwidgets 实测就这六个
    "QtWebEngineCore", "QtWebEngineWidgets", "QtWebEngineQuick", "QtWebChannel",
    "QtMultimedia", "QtMultimediaWidgets", "QtCharts", "QtDataVisualization",
    "QtQuick", "QtQuick3D", "QtQuickControls2", "QtQuickWidgets", "QtQuickTest", "QtQml",
    "QtPdf", "QtPdfWidgets", "QtBluetooth", "QtNfc", "QtSensors", "QtSerialPort",
    "QtTest", "QtDesigner", "QtHelp", "QtRemoteObjects", "QtScxml", "QtStateMachine",
    "QtTextToSpeech", "QtPositioning", "QtLocation", "QtSql",
    "Qt3DCore", "Qt3DRender", "Qt3DInput", "Qt3DLogic", "Qt3DAnimation", "Qt3DExtras",
)]

a = Analysis(
    ["main.py"],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name=NAME,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,  # runner 上本来就没 upx，压缩 Qt 的 DLL 也不稳
    console=False,  # 不要黑框；print 也就跟着没了，状态界面上都有，聊天内容本来就不许落日志
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon="docs/icon.ico",
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name=NAME,
)
