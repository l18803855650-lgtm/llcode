# -*- mode: python ; coding: utf-8 -*-
"""
LLCode PyInstaller 打包配置。
打包命令: pyinstaller llcode.spec
产出: dist/llcode.exe
"""

block_cipher = None

a = Analysis(
    ['src/llcode/launcher.py'],
    pathex=['src'],
    binaries=[],
    datas=[
        ('config/config.example.yaml', 'config'),
    ],
    hiddenimports=[
        'openai',
        'flask',
        'yaml',
        'rich',
        'lark_oapi',
        'qrcode',
        'tiktoken',
        'jinja2',
        'llcode.orchestrator.main_agent',
        'llcode.orchestrator.dag',
        'llcode.orchestrator.planner',
        'llcode.orchestrator.approval',
        'llcode.orchestrator.runlog',
        'llcode.agents.runner',
        'llcode.agents.profiles',
        'llcode.agents.detector',
        'llcode.memory.store',
        'llcode.memory.embedder',
        'llcode.memory.procedure',
        'llcode.feishu.bridge',
        'llcode.feishu.state',
        'llcode.ui.server',
        'llcode.ui.runtime',
        'llcode.ui.execution',
        'llcode.ui.web_approval',
        'llcode.ui.routes',
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        'tkinter',
        'unittest',
        'pytest',
        'pip',
        'setuptools',
    ],
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='llcode',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)