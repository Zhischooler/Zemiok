@echo off
chcp 65001 >nul
rem ===================================================================
rem  Zemiok 壁纸轮换工具 - 启动器
rem  优先使用 pythonw.exe（无控制台窗口），找不到时退回 python.exe
rem ===================================================================
setlocal
cd /d "%~dp0"

set "PYW="
where pythonw.exe >nul 2>nul && set "PYW=pythonw.exe"
if not defined PYW (
    if exist "%LOCALAPPDATA%\Programs\Python\Python314\pythonw.exe" set "PYW=%LOCALAPPDATA%\Programs\Python\Python314\pythonw.exe"
)
if not defined PYW (
    if exist "%LOCALAPPDATA%\Programs\Python\Python313\pythonw.exe" set "PYW=%LOCALAPPDATA%\Programs\Python\Python313\pythonw.exe"
)
if not defined PYW (
    if exist "%LOCALAPPDATA%\Programs\Python\Python312\pythonw.exe" set "PYW=%LOCALAPPDATA%\Programs\Python\Python312\pythonw.exe"
)

if defined PYW (
    start "" "%PYW%" "%~dp0main.pyw" %*
    exit /b 0
)

where python.exe >nul 2>nul
if errorlevel 1 (
    echo.
    echo  [错误] 没有找到 Python。请先安装 Python 3.9+ 并勾选 "Add Python to PATH"。
    echo         下载地址： https://www.python.org/downloads/windows/
    echo.
    pause
    exit /b 1
)

python.exe "%~dp0main.pyw" %*
if errorlevel 1 pause
exit /b %errorlevel%
