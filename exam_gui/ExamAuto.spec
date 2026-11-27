# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 打包配置：onefile + 无控制台。

注意三点：
1. 数据文件用相对 SPECPATH 的路径，换机器/换目录都能直接构建（旧版写死了绝对路径）。
2. **OCR 默认打进去**。学习通的答题页整页在 WebView 里，无障碍树只有
   「上一题/下一题」，题干和选项只能靠截图识别；少了 rapidocr，程序不会报错，
   只会一路「题干 0 字 → HOLD」，看起来像识别算法失灵。代价是 onefile 从
   110MB 涨到 ~300MB，确实不要时用 `set EXAMAUTO_NO_OCR=1` 再打包。
3. rapidocr 的 .onnx 模型和 onnxruntime 的 DLL 不会自动进包，必须显式 collect，
   否则运行时才抛「找不到模型文件」。
"""
import os

from pathlib import Path

HERE = Path(SPECPATH)
WITH_OCR = os.environ.get('EXAMAUTO_NO_OCR') != '1'

datas = [
    (str(HERE / 'assets' / 'scrcpy-server-v2.7.jar'), 'assets'),
    (str(HERE / 'config.defaults.json'), '.'),
]

EXTRACT = HERE.parent / 'extract'
for relative in (
    'exam.py', 'answer.py', 'ocr_exam.py', 'export_bank.py', 'build_overrides.py',
    'overrides.json', 'out/bank.json', 'out/overrides_build.json',
    'out/official_answers.json', 'out/daan.txt', 'out/doc_answers.txt', 'out/tiku.txt', 'out/haolan.txt',
):
    path = Path(relative)
    datas.append((str(EXTRACT / path), str(Path('extract_defaults') / path.parent)))

# cv2 不能排：rapidocr_onnxruntime 的 main.py 里是无条件 import cv2，
# 排掉它整条 OCR 链路在打包版里直接 ImportError（实测：exe 里一读题就
# 「No module named 'cv2'」→ 一路 HOLD）。
excludes = ['pandas', 'matplotlib', 'torch']
hiddenimports = ['av']
if not WITH_OCR:
    excludes += ['onnxruntime', 'rapidocr_onnxruntime', 'cv2']
    binaries = []
else:
    from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs

    hiddenimports += ['rapidocr_onnxruntime', 'onnxruntime',
                      # card_bands / preprocess 里是函数内 import，静态分析扫不到
                      'PIL', 'PIL.Image', 'yaml', 'cv2',
                      # numpy 2 把 multiarray 挪进 _core，老的 cv2/ort 仍按旧路径导入
                      'numpy.core.multiarray']
    # 检测/识别/方向三个 .onnx 共 16MB，漏了会在第一次读题时抛 OSError
    datas += collect_data_files('rapidocr_onnxruntime')
    datas += collect_data_files('onnxruntime')
    # onnxruntime 的 provider DLL 是二进制，得走 dynamic libs 才能落到 _MEIPASS 根下
    binaries = collect_dynamic_libs('onnxruntime')

a = Analysis(
    ['main.py'],
    pathex=[str(HERE)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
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
    name='ExamAuto',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
