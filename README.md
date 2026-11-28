# NNUE 将棋エンジン（HalfKP 256x2-32-32）

将棋AI Studio に追加する「浅く速い評価関数（NNUE）で大量に先を読む」タイプの将棋エンジンです。

- **エンジン本体（Rust、`engine/`）**：合法手生成・αβ探索・NNUE の整数推論・USI・教師データ生成。外部クレートなし。
- **学習（Python、`src/nnue/`）**：棋譜の変換・PyTorch での学習・整数化・確認・対局での強さの比較。画面部品（PySide6）に依存しないので Google Colab でそのまま動きます。
- **Colab 用ノートブック（`notebooks/train_nnue_colab.ipynb`）**：学習を Colab の GPU で行い、途中保存を Google ドライブに置きます。

借りた構造と「なぜそうなっているか」は [`docs/設計メモ.md`](docs/設計メモ.md)、出どころは [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md) にあります。

## 今回の方針（決めたこと）

| 項目 | 決めたこと |
| --- | --- |
| 実装言語 | Rust |
| どこまで自作するか | 番号の並び・計算の決まりなど「形」は、理由を説明できるものだけ借りる。コードは自分で書く |
| 学習データ | 棋譜の勝敗だけ（プランA）。評価値つきの公開データは混ぜない |
| 教師データ作り（段階3） | Mac はいつでも使える前提（夜間に限らない） |
| 優先 | 新しい NNUE を先に進める（方策モデルの改善は後） |

## フォルダ

| 場所 | 中身 |
| --- | --- |
| `engine/` | エンジン本体（Rust）。`src/` の各ファイルの先頭に役割の説明があります |
| `src/nnue/` | 学習とデータの準備（Python） |
| `notebooks/` | Colab 用ノートブック |
| `models/nnue/` | 評価関数ファイル（世代ごと。Git には入れない） |
| `data/nnue/` | 学習用の局面ファイル（Git には入れない） |
| `tests/` | Python 側のテスト（エンジンとの照合を含む）。エンジン単体のテストは `engine/src/` の中 |
| `docs/` | 設計メモ |

## 準備

```bash
cd engine && cargo build --release
```

できたエンジンは `engine/target/release/shogi-nnue-engine` です。`engine/.cargo/config.toml` で「このマシンの CPU 向け」に最適化しているので（Apple Silicon なら NEON の拡張命令を使う）、作った実行ファイルは別の種類の CPU では動かないことがあります。

Python 側（3.10 以上）：

```bash
pip install -e ".[train,test]"
```

## エンジンの使い方

USI エンジンなので、ShogiHome や将棋所に `engine/target/release/shogi-nnue-engine` を登録すればそのまま使えます。

| 設定（setoption） | 既定 | 意味 |
| --- | --- | --- |
| `USI_Hash` | 256 | 置換表の大きさ（MB）。メモリ 8GB の Mac では 256〜1024 |
| `EvalFile` | （空） | 評価関数ファイル。空・読めないときは駒の点数で動く（読めない理由は `info string` で表示） |
| `MultiPV` | 1 | 候補手をいくつ表示するか |
| `Threads` | 1 | 今は 1 スレッドで探索する（並列探索は後回しの工夫） |
| `NetworkDelay` | 100 | 秒読み・持ち時間から差し引く通信の余裕（ミリ秒） |
| `Mate1InSearch` | true | 探索中に 1手詰めを調べるか |

`go` は `btime / wtime / byoyomi / binc / winc / movetime / depth / nodes / infinite` に対応しています。
入玉宣言できるときは `bestmove win`、指す手がないときは `bestmove resign` を返します。

確認用の独自コマンド：`d`（盤の表示）、`eval`（評価値）、`moves`（合法手）、`perft 深さ`。

コマンドラインから使う機能：

```bash
shogi-nnue-engine bench 8 models/nnue/gen1.bin    # 速さを測る（評価関数を省略すると駒の点数、- で駒の点数）
shogi-nnue-engine perft 5                          # 局面数を数える（合法手生成の検査）
shogi-nnue-engine gensfen --help                   # 教師データ生成（段階3）
```

## 段階ごとの手順

### 段階1：駒の点数＋探索

評価関数ファイルなしで動かすと段階1のエンジンです。今の方策モデルとの対局は、アプリの比較タブから
`src/nnue/engine_player.py` の `EnginePlayer` を使って行います（下の「アプリへの組み込み」）。

### 段階2：棋譜の勝敗で学習した NNUE

1. 棋譜を局面ファイルに変換（Colab のノートブックでも同じことをします）

   ```bash
   python -m nnue.convert --input 棋譜のフォルダ --out data/nnue/kifu1
   ```

   平手・勝敗がはっきりした対局（投了・詰み・入玉宣言）だけを使い、16 手目まで・王手・駒の取り合いの途中・重複した局面を除きます。
   対局単位で学習用 90%・確認用 5%・テスト用 5% に分け、除いた対局と理由は `excluded.csv` に残ります。

2. 学習（Colab では `notebooks/train_nnue_colab.ipynb`）

   ```bash
   python -m nnue.train --train data/nnue/kifu1/train.bin --val data/nnue/kifu1/val.bin --out runs/gen1
   ```

   10 分ごとに途中保存し、同じコマンドで続きから再開します。`runs/gen1/STOP` を作ると保存して止まります。
   確認用の誤差がいちばん小さかった回が `best.pt` に残ります。

3. 整数化して書き出し、ズレを確認

   ```bash
   python -m nnue.export --model runs/gen1/best.pt --out models/nnue/gen1.bin
   python -m nnue.quant_check --model runs/gen1/best.pt --bin models/nnue/gen1.bin --records data/nnue/kifu1/test.bin
   ```

4. 段階1のエンジンと対局（探索局面数をそろえる）

   ```bash
   python -m nnue.match --eval1 models/nnue/gen1.bin --eval2 none --games 400 --nodes 100000 --concurrency 4 --out runs/match_gen1
   ```

   勝率・レート差（Elo）・95% の範囲を出します。`--sprt 0 35` をつけると、差がはっきりした時点で打ち切ります。

### 段階3：自己対局で作った教師データで再学習（くり返し）

```bash
shogi-nnue-engine gensfen --out data/nnue/selfplay_gen1/g.bin --eval models/nnue/gen1.bin \
    --count 20000000 --depth 8 --threads 4 --seed 1
```

- 止めるには `data/nnue/selfplay_gen1/g.bin.stop` を作ります（今の対局を終えて止まる）。同じコマンドで続きから再開します。
- できた局面ファイルを Google ドライブに置き、ノートブックの 4-B から学習します（`--lambda 0.7` 前後から）。
- 新しい世代は、前の世代と対局させて強くなったときだけ採用します。

### 段階4：棋譜解析の形勢グラフ

`EnginePlayer.analyze(board, movetime_ms=500)` が先手から見た評価値と読み筋を返します。
エンジンがないときは今の駒の点数のまま使えます。

## アプリへの組み込み

```python
from nnue.engine_player import EnginePlayer
player = EnginePlayer(eval_file="models/nnue/gen1.bin", byoyomi=1000)   # 1手1秒
move = player.choose(board)      # cshogi.Board → cshogi の指し手（投了は None、入玉宣言は "win"）
player.last_result.score_cp      # 考えたときの評価値と読み筋（last_result.pv）
player.close()
```

今の `Player` と同じく `choose(盤面)` で手を返します。エンジンは毎手起動し直さず動かし続けます。
`choose` は応答を待つので、アプリでは今の AI 思考と同じく裏のスレッドから呼んでください。

## テスト

```bash
cd engine && cargo test --release        # エンジン単体（perft・差分計算・対称性・ファイル形式・千日手など）
python -m pytest                          # エンジンと cshogi・Python 側の照合、USI、変換、学習の通し確認
NNUE_FULL_TEST=1 python -m pytest         # 設計案どおりの量（10万局面の照合・1,000手の時間測定）
```

## 確認した結果（2026/11/28、クラウドの Linux（x86-64、4コア）で測定）

| 確認 | 結果 |
| --- | --- |
| 合法手の照合（cshogi） | ランダムな局面 約10万で完全一致（王手・入玉宣言の判定も一致） |
| perft | 平手 perft(5) = 19,861,490（既知の値と一致）、ランダムな局面の perft(3) も cshogi と一致 |
| 差分計算 | ランダムに指し進めながら毎手、一から計算した値と完全一致 |
| 対称性 | 先後を入れ替えた局面で評価値が完全一致 |
| 特徴量 | Python とエンジンの HalfKP の番号が完全一致 |
| 整数化 | エンジンと Python の整数計算が 3,000 局面で完全一致。小数との差は平均 6.6・最大 41（相関 0.9997） |
| 時間 | 秒読み 1 秒で、最も遅い応答が 1,050 ミリ秒以内 |
| 速さ（1スレッド） | 駒の点数で約 68 万局面/秒、NNUE で約 39 万局面/秒 |

速さは Mac（A18 Pro）では違うので、段階1で `bench` を測り直してください。

**学習の通し確認でわかったこと**：駒の点数のエンジンどうしの対局 40 万局面（深さ 3）で、
「駒の点数の探索の評価値をまねる」学習をしたところ、玉の位置ごとの重み（3,200 万個）がデータを丸暗記して
確認用の誤差が悪化しました（過学習）。玉の位置ごとの重みの学習率を 1/10（`--ft-lr-scale 0.1`）にすると改善しました。
データが少ない段階2の最初の学習では、`--ft-lr-scale` を 0.1〜0.3 で試すことを勧めます。
数字の詳細は `docs/学習の確認.md` にあります。

## 既知の制限

- 探索は 1 スレッド（Lazy SMP は後回し）。教師データ生成は対局ごとに並列。
- ponder（相手の手番中の先読み）、`go mate`（詰将棋）は未対応。
- 優等局面・劣等局面（同じ盤で持ち駒だけ違う千日手）は判定していません。
- floodgate の棋譜の置き場所（URL）は、この開発環境からはつながらず確認できていません。ノートブックの設定欄を確かめてから使ってください。

## ライセンス

GPL v3（`LICENSE`）。
