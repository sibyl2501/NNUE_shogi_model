"""整数化の確認ツール（F-11）。

    python -m nnue.quant_check --model runs/gen1/best.pt --bin models/nnue/gen1.bin --records data/nnue/kifu1/val.bin

3 つの評価値を同じ局面で比べる。
1. 小数（学習した PyTorch のモデル）           … 学習で狙った値
2. 整数（numpy でエンジンと同じ計算をしたもの） … 1 と比べて、整数化でどれだけずれたか
3. エンジン（Rust の shogi-nnue-engine）       … 2 と 1 の位まで一致するか（ずれたらどちらかの計算が間違い）

ズレの平均・最大・99% 点と、16 ビットの桁あふれがないかを記録する。
合格ラインは最初の結果を見て決める（設計案のとおり）。
"""

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

import numpy as np

from . import constants as C
from .dataset import RecordSet, to_torch
from .export import eval_int, load_model, read_bin
from .records import record_to_sfen
from .usi_client import DEFAULT_ENGINE


def float_eval(model, recs, batch=4096):
    import torch
    out = []
    with torch.no_grad():
        for i in range(0, len(recs), batch):
            b = to_torch(recs[i:i + batch], "cpu")
            out.append(model(b).numpy() * C.EVAL_SCALE)
    return np.concatenate(out)


def engine_eval(engine, bin_path, recs):
    sfens = [record_to_sfen(r) for r in recs]
    p = subprocess.run([engine, "evalsfen", str(bin_path)], input="\n".join(sfens) + "\n",
                       capture_output=True, text=True, timeout=3600)
    if p.returncode != 0:
        raise RuntimeError(p.stderr)
    return np.array([int(x) for x in p.stdout.split()], dtype=np.int64)


def main(argv=None):
    ap = argparse.ArgumentParser(description="小数と整数の評価値のズレを測る")
    ap.add_argument("--model", required=True)
    ap.add_argument("--bin", required=True)
    ap.add_argument("--records", required=True, help="比べる局面（確認用の局面ファイルなど）")
    ap.add_argument("-n", "--num", type=int, default=10000)
    ap.add_argument("--engine", default=DEFAULT_ENGINE, help="エンジンとの一致も調べる（none で調べない）")
    ap.add_argument("--report", default=None, help="結果の JSON（省略すると <bin>.quant.json）")
    args = ap.parse_args(argv)

    data = RecordSet([args.records], limit=args.num)
    recs = data.recs[data.index]
    model, _ = load_model(args.model)
    q, desc = read_bin(args.bin)
    fv = float_eval(model, recs)
    iv, overflow = eval_int(q, recs, check_overflow=True)
    diff = np.abs(fv - iv)
    rep = {
        "bin": str(args.bin), "description": desc, "positions": int(len(recs)),
        "float_vs_int": {"mean_abs": round(float(diff.mean()), 2), "p99_abs": round(float(np.percentile(diff, 99)), 2),
                         "max_abs": round(float(diff.max()), 2),
                         "correlation": round(float(np.corrcoef(fv, iv)[0, 1]), 5) if len(recs) > 1 else None},
        "accumulator_overflow": bool(overflow),
        "eval_range": [int(iv.min()), int(iv.max())],
    }
    if args.engine != "none" and Path(args.engine).exists():
        ev = engine_eval(args.engine, args.bin, recs)
        mism = int((ev != iv).sum())
        rep["engine_vs_numpy_mismatch"] = mism
        if mism:
            i = int(np.nonzero(ev != iv)[0][0])
            rep["first_mismatch"] = {"sfen": record_to_sfen(recs[i]), "engine": int(ev[i]), "numpy": int(iv[i])}
    out = Path(args.report or (str(args.bin) + ".quant.json"))
    tmp = out.with_name(out.name + ".tmp")
    tmp.write_text(json.dumps(rep, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, out)
    print(json.dumps(rep, ensure_ascii=False, indent=2))
    return 1 if rep.get("engine_vs_numpy_mismatch") else 0


if __name__ == "__main__":
    sys.exit(main())
