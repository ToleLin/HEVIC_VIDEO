"""打包後的命令列進入點（iphone-convert.exe）。"""

import sys

from iphone_converter.cli import main

if __name__ == "__main__":
    sys.exit(main())
