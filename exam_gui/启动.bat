@echo off
REM 双击启动（源码版，依赖已装在本机 Python）
REM 找不到 Python 时把下面这行改成你的 python.exe 绝对路径
cd /d "%~dp0"

set PYTHONUTF8=1
python main.py

if errorlevel 1 (
  echo.
  echo 启动失败，错误码 %errorlevel%
  echo 常见原因：
  echo   1. 没有装依赖：python -m pip install -r requirements.txt
  echo   2. adb 不在 PATH
  pause
)
