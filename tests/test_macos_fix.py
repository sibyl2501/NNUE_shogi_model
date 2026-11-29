"""Mac：Qt の部品（plugins）に付いた「隠し」印を、起動の前に外せるか。"""

import os
import stat
import sys

import pytest

from shogi_app.macos_fix import unhide_tree

pytestmark = pytest.mark.skipif(sys.platform != "darwin", reason="隠し印（UF_HIDDEN）は Mac だけ")


def is_hidden(path):
    return bool(os.lstat(path).st_flags & stat.UF_HIDDEN)


def hide(path):
    os.lchflags(path, os.lstat(path).st_flags | stat.UF_HIDDEN)


def test_unhide_tree_clears_hidden_flag_everywhere(tmp_path):
    root = tmp_path / "plugins"
    (root / "platforms").mkdir(parents=True)
    lib = root / "platforms" / "libqcocoa.dylib"
    lib.write_bytes(b"x")
    for p in (root, root / "platforms", lib):
        hide(p)

    count = unhide_tree(root)

    assert count == 3
    for p in (root, root / "platforms", lib):
        assert not is_hidden(p)
    assert unhide_tree(root) == 0


def test_unhide_tree_ignores_missing_folder(tmp_path):
    assert unhide_tree(tmp_path / "none") == 0
