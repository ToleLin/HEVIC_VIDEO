#!/bin/bash
# macOS：在 Finder 雙擊這個檔案開啟視窗版
cd "$(dirname "$0")" || exit 1
exec python3 -m iphone_converter --gui
