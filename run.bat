@echo off
chcp 65001 >nul
cd /d "%~dp0"
rem ===== افتح البرنامج فوراً بالبيانات المحفوظة، ثم حدّث البيانات في الخلفية =====
set FIRSTRUN=
if exist data.js (start "" "%~dp0index.html") else (set FIRSTRUN=1)
where python >nul 2>nul
if errorlevel 1 (
  echo Python غير مثبت - تم فتح البرنامج بالبيانات المحفوظة.
  if defined FIRSTRUN start "" "%~dp0index.html"
  pause
  exit /b
)
rem فحص المكتبات مرة واحدة فقط ^(كان يُنفَّذ في كل تشغيل^)
if not exist .deps_ok (
  python -c "import requests, PIL, numpy" >nul 2>nul || python -m pip install --quiet requests pillow numpy
  echo ok>.deps_ok
)
if not exist .pw_ok (
  echo تثبيت متصفح الاستخراج الآلي لأول مرة ^(حوالي 150 ميغابايت^)...
  python -m pip install --quiet playwright && python -m playwright install chromium && echo ok>.pw_ok
)
if not exist .cv_ok (
  echo تثبيت مكتبة تكبير اللوغوهات بالذكاء الاصطناعي لأول مرة...
  python -m pip install --quiet opencv-contrib-python-headless && echo ok>.cv_ok
)
echo.
echo البرنامج مفتوح الآن. جارٍ تحديث البيانات في الخلفية - عند انتهائه يظهر زر التحديث في أعلى الصفحة.
echo ^(يمكنك إغلاق هذه النافذة في أي وقت وسيبقى البرنامج يعمل بالبيانات المحفوظة^)
python update_data.py
if defined FIRSTRUN start "" "%~dp0index.html"
if errorlevel 1 (pause) else (timeout /t 6 >nul)
