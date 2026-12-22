@echo off
setlocal
cd /d "%~dp0"
title ISXPro Data Updater

echo ================================================
echo ISXPro DATA UPDATE
echo ================================================

where python >nul 2>nul
if errorlevel 1 goto no_python
if not exist "%~dp0update_data.py" goto no_script

python -c "import requests, PIL, numpy; from playwright.async_api import async_playwright" >nul 2>nul
if errorlevel 1 goto missing_deps

echo.
echo Starting update...
echo Existing records will be preserved. New or missing records will be added only.
echo.
python -u "%~dp0update_data.py"
set "RESULT=%ERRORLEVEL%"
if not "%RESULT%"=="0" goto failed

echo.
echo Update completed successfully.
echo Press F5 in the app to reload the data.
goto finish

:no_python
echo Python 3 was not found in PATH.
echo Run run.bat once or install Python 3, then retry.
set "RESULT=1"
goto finish

:no_script
echo update_data.py was not found in this folder.
echo Extract the update kit directly into the ISXPro folder.
set "RESULT=1"
goto finish

:missing_deps
echo Required Python packages are missing.
echo Run run.bat once to install dependencies, then retry.
set "RESULT=1"
goto finish

:failed
echo.
echo Update failed with exit code %RESULT%.
echo Review the error messages above.

:finish
echo.
pause
endlocal & exit /b %RESULT%
