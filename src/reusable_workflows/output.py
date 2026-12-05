"""利用者に見せる行の出力。"""

import sys


def say(text: str = "", *, end: str = "\n", error: bool = False) -> None:
    """利用者に見せる行を出す。error なら標準エラーへ。"""
    stream = sys.stderr if error else sys.stdout
    stream.write(text + end)
