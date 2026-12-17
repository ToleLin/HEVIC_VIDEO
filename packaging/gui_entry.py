"""打包後的視窗版進入點（iPhone影片轉檔.exe）。把影片拖到 exe 上會自動加入清單。"""

import sys

from iphone_converter.gui import main

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
