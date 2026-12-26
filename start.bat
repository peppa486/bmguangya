@echo off
chcp 65001 >nul
cd /d "%~dp0"
set "PY=python"
where py >nul 2>nul && set "PY=py -3"
if exist ".venv\installed.txt" goto run
echo 第一次启动，正在准备，大约一分钟...
%PY% -m venv .venv
if errorlevel 1 goto nopython
".venv\Scripts\python.exe" -m pip install -q --disable-pip-version-check -r requirements.txt
if errorlevel 1 goto failed
echo ok> ".venv\installed.txt"
:run
".venv\Scripts\python.exe" bmguangya.py %*
if errorlevel 1 pause
exit /b
:nopython
echo 没有找到 Python。先到 https://www.python.org/downloads/ 安装 Python 3.11 或更新的版本。
pause
exit /b 1
:failed
echo 依赖没有装好，检查网络后重新打开这个文件。
pause
exit /b 1
