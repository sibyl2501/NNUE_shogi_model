"""学習したモデル（小数）を整数にして、エンジン用の評価関数ファイルに書き出す。

    python -m nnue.export --model runs/gen1/best.pt --out models/nnue/gen1.bin

整数化のきまり（engine/src/nnue.rs の説明と同じ）
- 特徴変換層：重み・バイアス × 127 → 16 ビット
- 隠れ層：重み × 64 → 8 ビット、バイアス × 127 × 64 → 32 ビット
- 出力層：重み × 1024、バイアス × 1024 × 127 → 32 ビット
- 評価値 = 出力 × 600 // (1024 × 127)

ファイルの形
  "SHOGINNU" | 形式の版 | 構造名 | 説明（学習データの識別子など） | 整数化のきまり 4 つ | 層の大きさ 4 つ
  | 重み（整数） | チェックサム（CRC-32）
先頭に形と版を書くのは、形の違うファイルを誤って読まないようにするため（アプリの FORMAT_VERSION と同じ考え方）。
"""

import argparse
import datetime
import os
import struct
import sys
import zlib
from pathlib import Path

import numpy as np

from . import constants as C
from .features import halfkp_batch


def checksum(data: bytes) -> int:
    """エンジンと同じ CRC-32（zlib と同じ多項式）。ファイルが途中で切れたり壊れたりしていないかの確認用。"""
    return zlib.crc32(data) & 0xFFFFFFFF


def quantize(model):
    """PyTorch のモデル → 整数の重み一式（dict）。"""
    import torch
    with torch.no_grad():
        ft_w = model.merged_ft_weight().cpu().numpy().astype(np.float64)
        ft_b = model.ft_bias.detach().cpu().numpy().astype(np.float64)
        l1_w = model.l1.weight.detach().cpu().numpy().astype(np.float64)
        l1_b = model.l1.bias.detach().cpu().numpy().astype(np.float64)
        l2_w = model.l2.weight.detach().cpu().numpy().astype(np.float64)
        l2_b = model.l2.bias.detach().cpu().numpy().astype(np.float64)
        o_w = model.out.weight.detach().cpu().numpy().astype(np.float64).reshape(-1)
        o_b = float(model.out.bias.detach().cpu().numpy().reshape(-1)[0])
    s = 1 << C.WEIGHT_SHIFT

    def rint(x, lo, hi, dtype):
        return np.clip(np.rint(x), lo, hi).astype(dtype)

    return {
        "ft_bias": rint(ft_b * C.FT_SCALE, -32768, 32767, np.int16),
        "ft_weight": rint(ft_w * C.FT_SCALE, -32768, 32767, np.int16),
        "l1_bias": rint(l1_b * C.FT_SCALE * s, -2**31, 2**31 - 1, np.int32),
        "l1_weight": rint(l1_w * s, -127, 127, np.int8),
        "l2_bias": rint(l2_b * C.FT_SCALE * s, -2**31, 2**31 - 1, np.int32),
        "l2_weight": rint(l2_w * s, -127, 127, np.int8),
        "out_bias": int(np.clip(np.rint(o_b * C.OUT_WEIGHT_SCALE * C.FT_SCALE), -2**31, 2**31 - 1)),
        "out_weight": rint(o_w * C.OUT_WEIGHT_SCALE, -2**31, 2**31 - 1, np.int32),
    }


def to_bytes(q, description):
    def s(x):
        b = x.encode("utf-8")
        return struct.pack("<I", len(b)) + b

    head = C.MAGIC + struct.pack("<I", C.FORMAT_VERSION) + s(C.ARCH_NAME) + s(description)
    head += struct.pack("<4i", C.FT_SCALE, C.WEIGHT_SHIFT, C.OUT_WEIGHT_SCALE, C.EVAL_SCALE)
    head += struct.pack("<4I", C.HALFKP_DIMS, C.FT_OUT, C.L1_OUT, C.L2_OUT)
    parts = [head,
             q["ft_bias"].astype("<i2").tobytes(), q["ft_weight"].astype("<i2").tobytes(),
             q["l1_bias"].astype("<i4").tobytes(), q["l1_weight"].astype("i1").tobytes(),
             q["l2_bias"].astype("<i4").tobytes(), q["l2_weight"].astype("i1").tobytes(),
             struct.pack("<i", q["out_bias"]), q["out_weight"].astype("<i4").tobytes()]
    body = b"".join(parts)
    return body + struct.pack("<I", checksum(body))


def write_bin(path, q, description):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = to_bytes(q, description)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    return len(data)


def read_bin(path):
    """評価関数ファイルを読む（確認用）。形の確認はエンジンと同じ。"""
    data = Path(path).read_bytes()
    if data[:8] != C.MAGIC:
        raise ValueError("先頭の印が違います")
    pos = 8
    (ver,) = struct.unpack_from("<I", data, pos)
    pos += 4
    if ver != C.FORMAT_VERSION:
        raise ValueError(f"形式の版が違います: {ver}")

    def rs():
        nonlocal pos
        (n,) = struct.unpack_from("<I", data, pos)
        pos += 4
        s = data[pos:pos + n].decode("utf-8")
        pos += n
        return s

    arch, desc = rs(), rs()
    if arch != C.ARCH_NAME:
        raise ValueError(f"構造が違います: {arch}")
    quant = struct.unpack_from("<4i", data, pos)
    pos += 16
    dims = struct.unpack_from("<4I", data, pos)
    pos += 16
    if quant != (C.FT_SCALE, C.WEIGHT_SHIFT, C.OUT_WEIGHT_SCALE, C.EVAL_SCALE) or dims != (C.HALFKP_DIMS, C.FT_OUT, C.L1_OUT, C.L2_OUT):
        raise ValueError("整数化のきまりか層の大きさが違います")

    def take(dtype, count):
        nonlocal pos
        a = np.frombuffer(data, dtype=dtype, count=count, offset=pos)
        pos += a.nbytes
        return a

    q = {"ft_bias": take("<i2", C.FT_OUT), "ft_weight": take("<i2", C.HALFKP_DIMS * C.FT_OUT).reshape(C.HALFKP_DIMS, C.FT_OUT),
         "l1_bias": take("<i4", C.L1_OUT), "l1_weight": take("i1", C.L1_OUT * C.L1_IN).reshape(C.L1_OUT, C.L1_IN),
         "l2_bias": take("<i4", C.L2_OUT), "l2_weight": take("i1", C.L2_OUT * C.L1_OUT).reshape(C.L2_OUT, C.L1_OUT)}
    q["out_bias"] = int(take("<i4", 1)[0])
    q["out_weight"] = take("<i4", C.L2_OUT)
    if pos + 4 != len(data):
        raise ValueError("ファイルの大きさが違います")
    if struct.unpack_from("<I", data, pos)[0] != checksum(data[:pos]):
        raise ValueError("チェックサムが合いません（ファイルが壊れています）")
    return q, desc


def eval_int(q, recs, check_overflow=False):
    """整数の評価値を numpy で計算する。エンジンと 1 の位まで同じ値になる（テストで確かめている）。"""
    f = halfkp_batch(recs)
    n = len(recs)
    seg = np.repeat(np.arange(n), f["counts"])
    w = q["ft_weight"]
    accs = []
    overflow = False
    for key in ("us", "them"):
        a = np.zeros((n, C.FT_OUT), dtype=np.int64)
        np.add.at(a, seg, w[f[key]].astype(np.int64))
        a += q["ft_bias"].astype(np.int64)
        if check_overflow and (np.abs(a) > 32767).any():
            overflow = True
        # エンジンは 16 ビットで足していく（桁あふれは巻き戻る）。同じ結果にする
        a = ((a + 32768) % 65536) - 32768
        accs.append(np.clip(a, 0, 127))
    x = np.concatenate(accs, axis=1)
    h1 = np.clip((x @ q["l1_weight"].astype(np.int64).T + q["l1_bias"]) >> C.WEIGHT_SHIFT, 0, 127)
    h2 = np.clip((h1 @ q["l2_weight"].astype(np.int64).T + q["l2_bias"]) >> C.WEIGHT_SHIFT, 0, 127)
    out = h2 @ q["out_weight"].astype(np.int64) + q["out_bias"]
    v = np.clip((out * C.EVAL_SCALE) // (C.OUT_WEIGHT_SCALE * C.FT_SCALE), -20000, 20000)
    return (v, overflow) if check_overflow else v


def load_model(path, device="cpu"):
    import torch
    from .model import NNUE
    ck = torch.load(path, map_location=device, weights_only=False)
    state = ck["model"] if "model" in ck else ck
    factorize = ck.get("factorize", any(k.startswith("fp.") for k in state))
    m = NNUE(factorize=factorize)
    m.load_state_dict(state)
    m.eval()
    return m, ck


def main(argv=None):
    ap = argparse.ArgumentParser(description="学習したモデルを整数にしてエンジン用の評価関数ファイルにする")
    ap.add_argument("--model", required=True, help="train.py が作った best.pt（または checkpoint.pt）")
    ap.add_argument("--out", required=True, help="書き出す評価関数ファイル（.bin）")
    ap.add_argument("--description", default=None, help="見出しに書く説明（省略すると学習データの識別子など）")
    args = ap.parse_args(argv)
    model, ck = load_model(args.model)
    desc = args.description or "data={} epoch={} val_loss={} lambda={} exported={}".format(
        ck.get("data_id", "?"), ck.get("epoch", "?"),
        f"{ck['val_loss']:.5f}" if "val_loss" in ck else "?", ck.get("lambda", "?"),
        datetime.datetime.now().strftime("%Y-%m-%d"))
    q = quantize(model)
    size = write_bin(args.out, q, desc)
    print(f"{args.out} に書きました（{size / 1e6:.1f} MB）：{desc}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
