# -*- mode: python ; coding: utf-8 -*-
import pathlib
import json
import subprocess
import sys

from PyInstaller.utils.hooks import collect_all

# VERSION is the single source of truth: it is bundled so the running app can
# report itself, and stamped into the plist so Finder's Get Info agrees.
ROOT = pathlib.Path(SPECPATH).resolve()
VERSION = (ROOT / 'VERSION').read_text(encoding='utf-8').strip() or 'dev'
UPDATE_CONFIG = json.loads((ROOT / 'services/update_config.json').read_text(encoding='utf-8'))

datas = [('templates', 'templates'), ('static', 'static'), ('VERSION', '.'),
         # llama.cpp's server travels in the bundle; the weights do not and
         # are fetched on first use. scripts/fetch_runtime.sh puts it here.
         ('vendor/llama', 'vendor/llama'),
         # Apache 2.0 asks that its terms and the attribution travel with
         # the model, so they ship and are copied beside the weights.
         ('licences', 'licences'),
         ('services/update_config.json', 'services'),
         ('services/portfolio_seed.json', 'services'),
         ('services/portfolio_sources.json', 'services'),
         ('services/cpi_mapping.json', 'services'),
         # Unsigned iOS Shortcut recipe — sign on a Mac with iCloud, or build
         # by hand from the in-app guide. iOS refuses unsigned imports.
         ('shortcuts', 'shortcuts')]
binaries = []
hiddenimports = ['webview', 'webview.platforms.cocoa', 'flask', 'flask_limiter',
                 'dateutil', 'openpyxl', 'numpy', 'scipy', 'scipy.optimize',
                 # main.py reaches into AppKit for the frameless window: the
                 # drag strip, the window buttons' actions, the appearance.
                 # All three are imported inside functions, and a miss shows
                 # up only in the packaged app.
                 'AppKit', 'PyObjCTools', 'PyObjCTools.AppHelper', 'objc',
                 # Receipt OCR imports these inside functions.
                 'Vision', 'Quartz', 'Foundation']
# The app's own code lives in four packages. PyInstaller does follow the static
# imports in each __init__.py, but a miss here only shows up in the packaged
# app — never in the tests, never in a run from source — so every module is
# named outright. A new module in any of these lists belongs here too.
hiddenimports += ['core', 'config', 'ai', 'data', 'services', 'routes'] + [
    'routes.' + m for m in (
        'bank_import', 'categories', 'cpi', 'csv_import', 'dashboard', 'merchant_rules',
        'chat', 'net_worth', 'notes', 'planning', 'receipts', 'subscriptions',
        'system', 'transactions', 'portfolio',
    )
] + [
    'ai.' + m for m in ('backends', 'chat', 'tools', 'runtime', 'icon_suggest', 'memory')
] + [
    'data.' + m for m in ('db', 'sqlite', 'schema')
] + [
    'services.' + m for m in (
        'category_icons', 'networth', 'planning', 'recurring', 'investment_import', 'enable_banking',
        'exchange_rates', 'receipt_ocr', 'receipt_parse', 'receipt_match',
        'receipt_ingest', 'receipt_inbox', 'receipt_shortcut', 'receipt_store',
        'receipt_engines', 'receipt_engines.registry', 'receipt_engines.vision',
        'receipt_engines.tesseract', 'receipt_engines.rapidocr',
        'receipt_engines.easyocr_engine', 'receipt_engines.orient',
        'portfolio', 'portfolio_catalog', 'portfolio_market', 'portfolio_math',
        'cpi', 'cpi_math', 'cpi_products', 'cpi_statfin',
        'updates', 'update_session',
    )
]
tmp_ret = collect_all('webview')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]


a = Analysis(
    ['main.py'],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['psycopg', 'psycopg_pool', 'authlib'],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='Balance',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    disable_windowed_traceback=False,
    # Turn Open Document Apple Events into argv so AirDrop / "Open with"
    # Balance feeds the receipt inbox on a cold start.
    argv_emulation=True,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=['static/icon.icns'],
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='Balance',
)
app = BUNDLE(
    coll,
    name='Balance.app',
    icon='static/icon.icns',
    bundle_identifier='com.juliuspaulin.balance',
    version=VERSION,
    info_plist={
        'CFBundleShortVersionString': VERSION,
        'CFBundleVersion': VERSION,
        'NSHighResolutionCapable': True,
        'LSMinimumSystemVersion': '12.0.0',
        'SUFeedURL': UPDATE_CONFIG['feed_url'],
        'SUPublicEDKey': UPDATE_CONFIG['public_key'],
        'SUEnableAutomaticChecks': True,
        'SUAutomaticallyUpdate': False,
        'SUVerifyUpdateBeforeExtraction': True,
        'SURequireSignedFeed': True,
        'SUEnableSystemProfiling': False,
        # AirDrop / Finder "Open With" → receipt inbox pipeline.
        'CFBundleDocumentTypes': [
            {
                'CFBundleTypeName': 'Image',
                'CFBundleTypeRole': 'Viewer',
                'LSHandlerRank': 'Alternate',
                'LSItemContentTypes': [
                    'public.image', 'public.jpeg', 'public.png',
                    'public.heic', 'public.heif', 'public.tiff', 'com.compuserve.gif',
                ],
            },
            {
                'CFBundleTypeName': 'PDF',
                'CFBundleTypeRole': 'Viewer',
                'LSHandlerRank': 'Alternate',
                'LSItemContentTypes': ['com.adobe.pdf'],
            },
        ],
    },
)

# Sparkle contains signed XPC helpers and nested binaries. Copy the framework
# only after PyInstaller has finished processing and signing the other binaries.
subprocess.run([
    sys.executable,
    str(ROOT / 'scripts/bundle_sparkle.py'),
    '--app',
    str(app.name),
], check=True)
