@echo off
chcp 65001 >nul
rem 放心预 v2 构建：目录模式（onedir），不要把 exe 单独拿出来
pyinstaller --noconfirm --clean --windowed --onedir ^
  --name presale-desktop ^
  --icon assets/icon.ico ^
  --version-file assets/version_info.txt ^
  --add-data "web;web" ^
  --add-data "assets;assets" ^
  --hidden-import webview.platforms.edgechromium ^
  --hidden-import docx ^
  main_web.py
echo.
echo 构建完成：dist\presale-desktop\presale-desktop.exe
