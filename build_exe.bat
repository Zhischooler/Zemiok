@echo off
cmd /k
chcp 65001 >nul
rem ===================================================================
rem  把 Zemiok 打包成单文件 exe（需要 PyInstaller）
rem  产物：dist\Zemiok.exe
rem ===================================================================
setlocal
cd /d "%~dp0"

where pyinstaller >nul 2>nul
if errorlevel 1 (
    echo 正在安装 PyInstaller ...
    python -m pip install --upgrade pyinstaller || goto :fail
)

echo.
echo 正在打包 ...
python -m PyInstaller ^
    --noconfirm --clean --onefile --windowed ^
    --name Zemiok ^
    --add-data "zemiok;zemiok" ^
    --hidden-import PIL._tkinter_finder ^
    main.pyw || goto :fail

echo.
echo 打包完成： %~dp0dist\Zemiok.exe
echo 提示：exe 的数据目录在 %%APPDATA%%\Zemiok；如果想做绿色版，
echo       请在 exe 同目录新建一个空的 portable 文件。
pause
exit /b 0

:fail
echo.
echo 打包失败，请检查上面的错误信息。
pause
exit /b 1
