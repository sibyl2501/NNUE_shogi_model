"""Mac で Qt が起動できなくなるのを防ぐ。

デスクトップが iCloud Drive と同期していると、.venv の中のファイルに「隠し」印（UF_HIDDEN）が付く。
Qt は印の付いた部品（plugins）を読み飛ばすので、画面用の部品（cocoa）が見つからず、
"Could not find the Qt platform plugin \"cocoa\"" で起動できなくなる。
QApplication を作る前に、PySide6 の部品フォルダから印を外しておく。

起動用の .app（シェル）からはデスクトップのフォルダを読めない（macOS に拒否される）ので、Python 側で行う。
"""

import os
import stat
import sys


def unhide_tree(root):
    """root とその中のすべてから隠し印を外し、外した数を返す。外せないものは飛ばす。"""
    root = os.fspath(root)
    if not os.path.isdir(root):
        return 0
    paths = [root]
    for dirpath, dirnames, filenames in os.walk(root):
        paths += [os.path.join(dirpath, n) for n in dirnames + filenames]
    count = 0
    for p in paths:
        try:
            flags = os.lstat(p).st_flags
            if flags & stat.UF_HIDDEN:
                os.lchflags(p, flags & ~stat.UF_HIDDEN)
                count += 1
        except OSError:
            pass
    return count


def unhide_qt_plugins():
    """Mac なら、PySide6 の Qt/plugins から隠し印を外す。"""
    if sys.platform != "darwin":
        return 0
    import PySide6

    return unhide_tree(os.path.join(os.path.dirname(PySide6.__file__), "Qt", "plugins"))
