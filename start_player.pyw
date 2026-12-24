"""雙擊這個檔案開啟 iPhone 影片播放器（Windows 上不會跳出黑色命令視窗）。"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from iphone_converter.player import main  # noqa: E402

sys.exit(main(sys.argv[1:]))
