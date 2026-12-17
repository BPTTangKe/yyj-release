@echo off
chcp 936 >nul
setlocal enabledelayedexpansion
set "DIR=%~dp0"
rem 强制版本: 本目录=VIP版(vip), 双副本各自固化
set YYJ_FORCE_VERSION=vip
rem 软件版本号: 以 version.txt 为准(更新成功后自动跟随), 文件缺失时回落到 4.2.5
rem 与渠道开关 YYJ_FORCE_VERSION 无关; 本目录含 updater.py, 具备静默更新能力(清单无 vip 渠道时回落 normal)
set YYJ_VERSION=4.2.5
if exist "%DIR%version.txt" set /p YYJ_VERSION=<"%DIR%version.txt"

rem ---------- 选定 Python: 首次安装写入的路径 > 内置 3.13 > 系统 python ----------
set "PY="
if exist "%DIR%python_path.txt" set /p PY=<"%DIR%python_path.txt"
if defined PY if exist "%PY%" goto py_ready
set "PY=%LOCALAPPDATA%\Programs\Python\Python313\python.exe"
if exist "%PY%" goto py_ready
set "PY=python"

:py_ready
echo 使用 Python: %PY%

rem ---------- 环境自检: 缺环境则自动安装(必须带 /auto, 否则会卡在等待按键) ----------
"%PY%" --version >nul 2>&1
if errorlevel 1 goto need_install
"%PY%" -c "import fastapi, uvicorn, playwright, websockets, httpx, multipart, webview" >nul 2>&1
if errorlevel 1 goto need_install
if exist "%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe" goto env_ok
if exist "C:\Program Files\Google\Chrome\Application\chrome.exe" goto env_ok
if exist "C:\Program Files (x86)\Google\Chrome\Application\chrome.exe" goto env_ok
if exist "C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe" goto env_ok
if exist "C:\Program Files\Microsoft\Edge\Application\msedge.exe" goto env_ok
goto need_install

:need_install
echo 检测到环境未就绪, 正在自动执行首次安装(离线, 需1-3分钟)...
call "%DIR%首次安装.bat" /auto
if errorlevel 1 goto install_fail
set "PY="
if exist "%DIR%python_path.txt" set /p PY=<"%DIR%python_path.txt"
if defined PY if exist "%PY%" goto after_install
set "PY=%LOCALAPPDATA%\Programs\Python\Python313\python.exe"
if exist "%PY%" goto after_install
set "PY=python"
:after_install
echo 安装后使用 Python: %PY%

:env_ok
rem ---------- 端口 8900 已被占用 = 服务已在运行 ----------
netstat -ano | findstr /R /C:":8900 .*LISTENING" >nul 2>&1
if errorlevel 1 goto start_new
echo 摇摇机服务已在运行, 直接打开面板
rem ---------- 外部看门狗(方案B): 后端崩溃/卡死时自动重启, 与后端互相独立 ----------
set "PYW=%PY:python.exe=pythonw.exe%"
if /i not exist "%PYW%" set "PYW=%PY%"
if exist "%DIR%watchdog_pk.py" (
  echo 正在确保外部看门狗已运行, 每 40 秒体检一次
  start "" /min "%PYW%" "%DIR%watchdog_pk.py"
)
if "%~1"=="" start "" http://127.0.0.1:8900/
echo.
echo 面板地址: http://127.0.0.1:8900/
echo 如果浏览器没自动打开, 请手动复制上面地址
echo 本窗口可以直接关闭(服务在另一个窗口里运行)
timeout /t 6 /nobreak >nul 2>&1
exit /b 0

:start_new
rem ---------- 静默更新(2026-12-07 起 VIP 同样具备): 服务未运行时应用已下载的增量包, 失败静默不打扰 ----------
if exist "%DIR%updater.py" (
  "%PY%" "%DIR%updater.py" --apply >nul 2>&1
)
rem ---------- 外部看门狗(方案B): 后端崩溃/卡死时自动重启, 与后端互相独立 ----------
set "PYW=%PY:python.exe=pythonw.exe%"
if /i not exist "%PYW%" set "PYW=%PY%"
if exist "%DIR%watchdog_pk.py" (
  echo 正在确保外部看门狗已运行, 每 40 秒体检一次
  start "" /min "%PYW%" "%DIR%watchdog_pk.py"
)
echo 正在启动摇摇机服务
echo 面板地址: http://127.0.0.1:8900/
echo 服务启动后浏览器会自动打开面板
echo Python: %PY% > "%DIR%启动日志.txt"
echo ============================================ >> "%DIR%启动日志.txt"
rem 另起一个轻量窗口, 等 9 秒后自动打开面板, 不阻塞服务
if "%~1"=="" start "" /min cmd /c "ping -n 10 127.0.0.1 >nul & start http://127.0.0.1:8900/"
"%PY%" "%DIR%app.py" >> "%DIR%启动日志.txt" 2>&1
echo.
echo ============================================
echo  服务已退出
echo  如果刚才不是你手动关的, 下面是日志内容
echo --------------------------------------------
type "%DIR%启动日志.txt"
echo --------------------------------------------
echo  完整日志见「启动日志.txt」, 发给我即可定位问题
echo ============================================
pause
exit /b 0

:install_fail
echo.
echo ============================================
echo  自动安装未成功完成
echo  请右键本文件, 选「以管理员身份运行」再试一次
echo  或双击「一键修复.bat」看详细体检报告
echo ============================================
pause
exit /b 1
