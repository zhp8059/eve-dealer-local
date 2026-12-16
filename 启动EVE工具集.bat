@echo off
chcp 65001 >nul
setlocal EnableExtensions
cd /d "%~dp0"

title EVE工具集 - 欧服本地版

set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
set "PYTHONNOUSERSITE=1"

rem ============================================================
rem  优先使用随包附带的运行时；没有时才找系统 Python。
rem ============================================================
set "PY=%~dp0runtime\python.exe"
set "PYW=%~dp0runtime\pythonw.exe"

if exist "runtime\tcl\tcl8.6\init.tcl" set "TCL_LIBRARY=runtime/tcl/tcl8.6"
if exist "runtime\tcl\tk8.6\tk.tcl" set "TK_LIBRARY=runtime/tcl/tk8.6"

if not exist "%PY%" (
  set "PY=python.exe"
  set "PYW=pythonw.exe"
)

"%PY%" -c "import tkinter" >nul 2>nul
if errorlevel 1 (
  echo.
  echo   [错误] 没有找到可用的 Python 和 Tkinter。
  echo.
  echo   请确认本目录下的 runtime 文件夹完整，或安装 Python 3.10 以上版本
  echo   并在安装时勾选 Tcl/Tk。
  echo.
  pause
  exit /b 1
)

rem 用 pythonw 启动，不保留黑色控制台窗口。日志写入 logs 目录。
start "" "%PYW%" -m desktop.main
endlocal
