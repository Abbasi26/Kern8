@echo off
setlocal
cd /d "%~dp0"
set "FLAGS=/nologo /O2 /std:c17 /W4 /Iinclude /utf-8"
cl %FLAGS% src\plan.c src\main.c /Fe:k8.exe || exit /b 1
cl %FLAGS% src\queue.c src\demo.c /Fe:k8demo.exe || exit /b 1
cl %FLAGS% src\probe.c src\plan.c /Fe:k8probe.exe || exit /b 1
cl %FLAGS% /LD src\queue.c src\plan.c /Fe:kern8.dll /link /EXPORT:k8_schedule /EXPORT:k8_plan || exit /b 1
cl %FLAGS% src\queue.c tests\test_queue.c /Fe:test_queue.exe || exit /b 1
cl %FLAGS% src\plan.c tests\test_plan.c /Fe:test_plan.exe || exit /b 1
cl %FLAGS% src\queue.c tests\test_robust.c /Fe:test_robust.exe || exit /b 1
test_robust.exe || exit /b 1
test_queue.exe || exit /b 1
test_plan.exe || exit /b 1
k8demo.exe || exit /b 1
if /I not "%~1"=="local" exit /b 0
if not defined VCPKG_ROOT (
  echo Set VCPKG_ROOT to your vcpkg folder first.
  exit /b 1
)
set "DEP=%VCPKG_ROOT%\installed\x64-windows"
cl %FLAGS% /MD /I"%DEP%\include" /I"%DEP%\include\cjson" src\queue.c src\local.c /Fe:k8local.exe /link /LIBPATH:"%DEP%\lib" libcurl.lib cjson.lib || exit /b 1
echo For k8local.exe add "%DEP%\bin" to PATH in this terminal.
