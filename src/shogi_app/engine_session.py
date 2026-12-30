"""エンジンを裏のスレッドで動かし、結果を Qt のシグナルで画面に返す。

- エンジンは毎手起動し直さず、ずっと動かし続ける（評価関数の読み込みに時間がかかるため）
- 評価関数（モデル）が変わったときだけ起動し直す
- go は待ち時間が長いので裏のスレッドで行い、画面を固まらせない
- 1 回ごとに番号（request id）を付け、新しい対局を始めた後に古い結果が届いても無視できるようにする
"""

import threading

from PySide6.QtCore import QObject, Signal

from nnue.usi_client import EngineError, UsiEngine

from .settings import ENGINE


class EngineSession(QObject):
    info = Signal(int, dict)        # (request id, info の中身)
    finished = Signal(int, object)  # (request id, GoResult)
    failed = Signal(int, str)       # (request id, 理由)
    status = Signal(str)            # 画面の下に出す一言

    def __init__(self, hash_mb=256, parent=None):
        super().__init__(parent)
        self.hash_mb = hash_mb
        self.eval_file = ""
        self._engine = None
        self._engine_key = None
        self._lock = threading.Lock()
        self._busy = False
        self._next_id = 0
        self.warnings = []

    @property
    def busy(self):
        return self._busy

    def set_eval_file(self, path):
        """使うモデル（評価関数ファイル）を変える。次に考えるときに起動し直す。"""
        self.eval_file = str(path or "")

    def _ensure(self):
        key = (self.eval_file, self.hash_mb)
        if self._engine is not None and self._engine_key == key:
            return
        if self._engine is not None:
            self._engine.quit()
            self._engine = None
        if not ENGINE.exists():
            raise EngineError(f"エンジンがありません（{ENGINE}）。Setup.command でビルドしてください")
        opts = {"USI_Hash": self.hash_mb, "EvalFile": self.eval_file or "<empty>"}
        self._engine = UsiEngine(str(ENGINE), opts)
        self._engine_key = key
        self.warnings = [ln for ln in self._engine.log if "error" in ln or "falling back" in ln]
        loaded = [ln for ln in self._engine.log if "loaded" in ln]
        if self.warnings:
            self.status.emit("評価関数を読めなかったので駒の点数で動きます：" + " / ".join(self.warnings))
        elif loaded:
            self.status.emit("評価関数を読み込みました：" + loaded[-1].split("loaded", 1)[1].strip())
        else:
            self.status.emit("駒の点数で動いています（評価関数なし）")

    def go(self, position, **kw):
        """考え始める。考え中なら何もせず -1 を返す。返り値の番号で結果を見分ける。"""
        with self._lock:
            if self._busy:
                return -1
            self._busy = True
            self._next_id += 1
            rid = self._next_id

        def run():
            try:
                with self._lock:
                    self._ensure()
                    eng = self._engine
                r = eng.go(position, on_info=lambda d: self.info.emit(rid, d), **kw)
                self._busy = False
                self.finished.emit(rid, r)
            except Exception as e:  # エンジンが落ちても画面は止めない
                self._busy = False
                self._engine = None
                self.failed.emit(rid, str(e))

        threading.Thread(target=run, daemon=True).start()
        return rid

    def new_game(self):
        if self._engine is not None and not self._busy:
            try:
                self._engine.new_game()
            except EngineError:
                self._engine = None

    def stop(self):
        """考え中なら、すぐ bestmove を返させる。"""
        if self._busy and self._engine is not None:
            try:
                self._engine.stop()
            except EngineError:
                pass

    def close(self):
        self.stop()
        if self._engine is not None:
            self._engine.quit()
            self._engine = None
