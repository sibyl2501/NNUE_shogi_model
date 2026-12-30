"""NNUE の学習（F-10）。Google Colab の GPU で動かす前提だが、CPU・Mac の MPS でも動く。

    python -m nnue.train --train data/nnue/kifu1/train.bin --val data/nnue/kifu1/val.bin --out runs/gen1

- 途中状態（モデル・最適化の状態・何周目の何バッチ目か）を一定の間隔で <out>/checkpoint.pt に保存する。
  同じコマンドをもう一度実行すると続きから再開する（Colab の 12 時間制限・切断への対策、N-08）。
  学習の結果に関わる設定が前と違うときは、記録と中身が食い違わないように再開を断る（--epochs などは変えてよい）
- <out>/STOP というファイルを作ると、途中状態を保存して止まる（停止ファイル）
- 確認用の誤差がいちばん小さかった回を <out>/best.pt に残す（最後の回ではない）
- 各回の誤差を <out>/log.csv に、使った設定を <out>/config.json に書く（あとで学習どうしを比べられるように）
- 誤差は、予想した勝率と正解のクロスエントロピー
"""

import argparse
import csv
import json
import math
import os
import sys
import time
from pathlib import Path

import numpy as np
import torch
import torch.nn.functional as F

from . import constants as C
from .dataset import RecordSet, material_eval, prefetch
from .model import NNUE


def pick_device(name):
    if name != "auto":
        return torch.device(name)
    if torch.cuda.is_available():
        return torch.device("cuda")
    if getattr(torch.backends, "mps", None) and torch.backends.mps.is_available():
        return torch.device("mps")
    return torch.device("cpu")


def atomic_save(obj, path):
    """仮ファイルに書いてから名前を変える（保存中に切れても、前の保存が壊れない）。"""
    path = Path(path)
    tmp = path.with_name(path.name + ".tmp")
    torch.save(obj, tmp)
    os.replace(tmp, path)


def write_json(path, obj):
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


# 再開するときに前と同じでなければならない設定。学習率や ft_lr_scale は、保存した最適化の状態が使われて
# 新しい値が反映されない。データや lambda を変えると、確認用の誤差を前の回と比べられなくなる。
RESUME_KEYS = ("train", "val", "val_size", "batch_size", "epoch_size", "lr", "min_lr", "lr_patience", "lam",
               "no_factorize", "ft_lr_scale", "ft_weight_decay", "seed", "skip_captures")


def changed_settings(saved, now):
    """再開のときに、前の設定と違うものを「名前: 前の値 → 今の値」の一覧で返す。"""
    def norm(k, v):
        if k in ("train", "val"):
            # Colab と Mac でフォルダの場所が変わってもよいように、「データの名前/ファイル名」だけで比べる
            return ["/".join(Path(p).parts[-2:]) for p in ([v] if isinstance(v, str) else v)]
        return v

    saved = {"skip_captures": False, **saved}  # この設定がなかった頃の途中状態は「除かない」で学習している
    out = []
    for k in RESUME_KEYS:
        if k in saved and norm(k, saved[k]) != norm(k, now[k]):
            out.append(f"{k}: {saved[k]} → {now[k]}")
    return out


@torch.no_grad()
def evaluate(model, data, device, batch_size, lam):
    """確認用の誤差と、「評価値がプラスだった側が実際に勝った割合」。"""
    model.eval()
    total, n, hit, decisive = 0.0, 0, 0, 0
    for _, batch in prefetch(data.batches(batch_size, shuffle=False), device, lam):
        logit = model(batch)
        total += F.binary_cross_entropy_with_logits(logit, batch["target"], reduction="sum").item()
        n += logit.numel()
        dec = batch["result"] != 0
        hit += ((logit > 0) == (batch["result"] > 0))[dec].sum().item()
        decisive += dec.sum().item()
    model.train()
    return total / max(n, 1), hit / max(decisive, 1)


def material_accuracy(data):
    """駒の点数で同じ割合を出す（NNUE の方が高ければ、形勢判断を置き換える意味がある）。"""
    recs = data.recs[data.index]
    v = material_eval(recs)
    r = np.asarray(recs["result"])
    dec = (r != 0) & (v != 0)
    return float(((v > 0) == (r > 0))[dec].mean()) if dec.any() else float("nan")


def main(argv=None):
    ap = argparse.ArgumentParser(description="HalfKP 256x2-32-32 の NNUE を学習する")
    ap.add_argument("--train", nargs="+", required=True, help="学習用の局面ファイル（複数可）")
    ap.add_argument("--val", required=True, help="確認用の局面ファイル")
    ap.add_argument("--out", required=True, help="途中状態・最良のモデル・記録を置くフォルダ")
    ap.add_argument("--epochs", type=int, default=30)
    ap.add_argument("--epoch-size", type=int, default=0, help="1 周の局面数（0 なら全部）。大きなデータを区切って確認するため")
    ap.add_argument("--batch-size", type=int, default=8192)
    ap.add_argument("--lr", type=float, default=1e-3)
    ap.add_argument("--min-lr", type=float, default=1e-5)
    ap.add_argument("--lr-patience", type=int, default=2, help="確認用の誤差がこの回数よくならなければ学習率を半分に")
    ap.add_argument("--lambda", dest="lam", type=float, default=0.0,
                    help="評価値をどれだけ信用するか（段階2は 0、段階3は 0.7 前後から）")
    ap.add_argument("--val-size", type=int, default=200000, help="確認に使う局面数の上限")
    ap.add_argument("--skip-captures", action="store_true",
                    help="直前の手か最善手が駒取りの局面を使わない（自己対局のデータ用。棋譜は変換のときに除いてある）")
    ap.add_argument("--no-factorize", action="store_true", help="factorizer（駒だけの重み）を使わない")
    ap.add_argument("--ft-lr-scale", type=float, default=1.0,
                    help="玉の位置ごとの重みの学習率の倍率。データが少ないときに小さくすると覚えすぎを防げる（0 で固定）")
    ap.add_argument("--ft-weight-decay", type=float, default=0.0,
                    help="玉の位置ごとの重みを毎回この割合（×学習率）で 0 に近づける。データが少ないときの覚えすぎ対策")
    ap.add_argument("--checkpoint-minutes", type=float, default=10.0)
    ap.add_argument("--device", default="auto")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--restart", action="store_true", help="途中状態があっても最初からやり直す")
    ap.add_argument("--data-id", default=None, help="学習データの識別子（評価関数ファイルの見出しに書く）")
    args = ap.parse_args(argv)

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    stop_file = out / "STOP"
    if stop_file.exists():
        stop_file.unlink()
    device = pick_device(args.device)
    torch.manual_seed(args.seed)

    train = RecordSet(args.train, skip_captures=args.skip_captures)
    val = RecordSet([args.val], skip_captures=args.skip_captures, limit=args.val_size)
    print(f"学習用 {len(train):,} 局面 / 確認用 {len(val):,} 局面 / 装置 {device}"
          + (f"（{torch.cuda.get_device_name(0)}）" if device.type == "cuda" else ""), flush=True)
    if len(train) == 0 or len(val) == 0:
        print("局面がありません", file=sys.stderr)
        return 1

    model = NNUE(factorize=not args.no_factorize).to(device)
    # 玉の位置ごとの重み（ft.weight）だけ学習率と減衰を別にできるようにする。
    # データが少ないと、この 3,200 万個の重みが局面を丸暗記してしまい（過学習）、
    # 玉の位置によらない「駒だけ」の重み（factorizer）で学べることまで学ばなくなるため。
    ft_params = [model.ft.weight]
    other = [p for n, p in model.named_parameters() if n != "ft.weight"]
    opt = torch.optim.AdamW([
        {"params": ft_params, "lr_scale": args.ft_lr_scale, "weight_decay": args.ft_weight_decay},
        {"params": other, "lr_scale": 1.0, "weight_decay": 0.0},
    ], lr=args.lr)

    def set_lr(lr):
        for g in opt.param_groups:
            g["lr"] = lr * g["lr_scale"]

    set_lr(args.lr)
    state = {"epoch": 0, "batch": 0, "best_val": math.inf, "bad_epochs": 0, "lr": args.lr, "history": [],
             "args": vars(args), "elapsed": 0.0}
    ckpt_path = out / "checkpoint.pt"
    if ckpt_path.exists() and not args.restart:
        ck = torch.load(ckpt_path, map_location=device, weights_only=False)
        changed = changed_settings(ck["state"].get("args", {}), vars(args))
        if changed:
            print(f"{ckpt_path} を作ったときと設定が違うので、再開しません（{'、'.join(changed)}）。\n"
                  "前と同じ設定にするか、--out を別の名前にするか、--restart で最初からやり直してください", file=sys.stderr)
            return 1
        model.load_state_dict(ck["model"])
        opt.load_state_dict(ck["optimizer"])
        state.update(ck["state"])
        set_lr(state["lr"])
        print(f"続きから再開します：{state['epoch'] + 1} 周目の {state['batch']} バッチ目から", flush=True)

    def save_checkpoint():
        atomic_save({"model": model.state_dict(), "optimizer": opt.state_dict(), "state": state}, ckpt_path)

    data_id = args.data_id or ",".join(Path(p).name for p in args.train)
    config = {"data_id": data_id, "train_positions": len(train), "val_positions": len(val),
              "device": str(device), "torch": torch.__version__, "args": vars(args)}
    write_json(out / "config.json", config)
    log_path = out / "log.csv"
    if not log_path.exists():
        with open(log_path, "w", newline="") as f:
            csv.writer(f).writerow(["epoch", "train_loss", "val_loss", "val_sign_accuracy", "lr", "seconds"])
    if state["epoch"] == 0 and state["batch"] == 0:
        acc = material_accuracy(val)
        print(f"参考：駒の点数で「評価値がプラスの側が勝った割合」 = {acc:.4f}", flush=True)
        state["material_sign_accuracy"] = acc

    last_save = time.time()
    t_start = time.time() - state["elapsed"]
    epoch_size = args.epoch_size or None
    while state["epoch"] < args.epochs:
        ep = state["epoch"]
        t0 = time.time()
        run_loss, run_n = 0.0, 0
        stopped = False
        for b, batch in prefetch(train.batches(args.batch_size, True, args.seed, ep, state["batch"], epoch_size), device, args.lam):
            logit = model(batch)
            loss = F.binary_cross_entropy_with_logits(logit, batch["target"])
            opt.zero_grad(set_to_none=True)
            loss.backward()
            opt.step()
            model.clip_weights()
            run_loss += loss.item() * logit.numel()
            run_n += logit.numel()
            state["batch"] = b + 1
            if time.time() - last_save > args.checkpoint_minutes * 60:
                state["elapsed"] = time.time() - t_start
                save_checkpoint()
                last_save = time.time()
                print(f"  途中保存（{ep + 1} 周目 {b + 1} バッチ、誤差 {run_loss / max(run_n, 1):.5f}）", flush=True)
            if stop_file.exists():
                stopped = True
                break
        if stopped:
            state["elapsed"] = time.time() - t_start
            save_checkpoint()
            stop_file.unlink(missing_ok=True)
            print("停止ファイルがあったので、途中状態を保存して止めました。同じコマンドで再開できます。", flush=True)
            return 0

        val_loss, val_acc = evaluate(model, val, device, args.batch_size, args.lam)
        train_loss = run_loss / max(run_n, 1)
        secs = time.time() - t0
        improved = val_loss < state["best_val"]
        if improved:
            state["best_val"] = val_loss
            state["bad_epochs"] = 0
            atomic_save({"model": model.state_dict(), "factorize": model.factorize, "epoch": ep + 1,
                         "val_loss": val_loss, "val_sign_accuracy": val_acc, "data_id": data_id,
                         "lambda": args.lam, "train_positions": len(train)}, out / "best.pt")
        else:
            state["bad_epochs"] += 1
            if state["bad_epochs"] >= args.lr_patience and state["lr"] > args.min_lr:
                state["lr"] = max(state["lr"] * 0.5, args.min_lr)
                state["bad_epochs"] = 0
                set_lr(state["lr"])
        rec = {"epoch": ep + 1, "train_loss": round(train_loss, 6), "val_loss": round(val_loss, 6),
               "val_sign_accuracy": round(val_acc, 4), "lr": state["lr"], "seconds": round(secs, 1)}
        state["history"].append(rec)
        with open(log_path, "a", newline="") as f:
            csv.writer(f).writerow(list(rec.values()))
        print(f"{ep + 1} 周目：学習 {train_loss:.5f} / 確認 {val_loss:.5f}（符号の一致 {val_acc:.4f}）"
              f"{' ★最良' if improved else ''}  学習率 {state['lr']:.2e}  {secs:.0f} 秒", flush=True)
        state["epoch"] = ep + 1
        state["batch"] = 0
        state["elapsed"] = time.time() - t_start
        save_checkpoint()
        last_save = time.time()

    summary = {"best_val_loss": state["best_val"], "epochs": state["epoch"], "seconds": round(state["elapsed"], 1),
               "material_sign_accuracy": state.get("material_sign_accuracy"), "config": config, "history": state["history"]}
    write_json(out / "summary.json", summary)
    print(f"終わりました。最良のモデル：{out / 'best.pt'}（確認用の誤差 {state['best_val']:.5f}）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
