# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_all

datas = [('c:/vide/planning/state.md', 'planning'), ('c:/vide/planning/contract.md', 'planning'), ('c:/vide/tests/contract/api_config.json', 'tests/contract'), ('c:/vide/tests/contract/story_bible.json', 'tests/contract'), ('c:/vide/tests/contract/project_state.json', 'tests/contract'), ('c:/vide/tests/contract/chat_intent_payload.json', 'tests/contract')]
datas += [(f'c:/vide/src/agents/writer/genres/presets/{name}.json', 'src/agents/writer/genres/presets') for name in ('_default', 'kinh_di', 'trinh_tham', 'tinh_cam', 'hai_huoc', 'khoa_hoc_vien_tuong', 'phieu_luu')]
binaries = []
hiddenimports = ['src.backend', 'src.backend.no_code_service', 'src.frontend']
tmp_ret = collect_all('customtkinter')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]


a = Analysis(
    ['c:/vide/src/frontend/main.py'],
    pathex=['c:/vide'],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='VideDesktopApp',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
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
    upx=True,
    upx_exclude=[],
    name='VideDesktopApp',
)
