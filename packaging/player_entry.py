"""打包後的播放器進入點（iPhone影片播放器.exe）。把影片拖到 exe 上，或設成 .MOV 的開啟方式都可以直接播放。"""

import sys

from iphone_converter.player import main

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
