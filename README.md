# NNUE 将棋エンジン（HalfKP 256x2-32-32）

将棋AI Studio に追加する「浅く速い評価関数（NNUE）で大量に先を読む」タイプの将棋エンジンです。

- **エンジン本体（Rust、`engine/`）**：合法手生成・αβ探索・NNUE の整数推論・USI・教師データ生成。外部クレートなし。
- **学習（Python、`src/nnue/`）**：棋譜の変換・PyTorch での学習・整数化・確認・対局での強さの比較。画面部品（PySide6）に依存しないので Google Colab でそのまま動きます。
- **Colab 用ノートブック（`notebooks/train_nnue_colab.ipynb`）**：学習を Colab の GPU で行い、途中保存を Google ドライブに置きます。

- **デスクトップアプリ（`ShogiNNUE.app`、画面は Swift で `native/`）**：対局・棋譜解析・学習と教師データ作り。

借りた構造と「なぜそうなっているか」は [`docs/設計メモ.md`](docs/設計メモ.md)、出どころは [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md) にあります。

## デスクトップアプリ（Mac）

`scripts/bundle.sh` を実行すると、デスクトップに `ShogiNNUE.app` ができます（macOS 27 以降、Apple シリコン）。
エンジンはアプリの中に入っていて、モデル・データ・棋譜はこのフォルダに普通のフォルダとして置きます。
アプリは、作ったときのこのフォルダの場所を使います。フォルダを動かしたときは、
メニューの「ShogiNNUE」→「データのフォルダを選ぶ…」で選び直してください。

```
NNUE_shogi_model/
├── Setup.command        ← 最初に 1 回ダブルクリック（準備）
├── engine/              ← エンジン（Rust）。ビルドすると engine/target/release/ にできる
├── models/nnue/         ← モデル（評価関数ファイル .bin）。Colab で学習したものがここに入る
├── data/nnue/           ← 教師データ・変換した棋譜
├── kifu/                ← 対局で保存した棋譜
├── native/              ← アプリの画面（Swift）
├── scripts/bundle.sh    ← アプリを作ってデスクトップに置く
├── src/shogi_app/       ← 前の版の画面（Python・PySide6）
├── src/nnue/            ← 学習のコード（Colab に送るのはここ）
├── notebooks/           ← Colab 用ノートブック
└── settings.json        ← アプリの設定（使うと作られる）
```

**準備（最初に 1 回）**

1. `Setup.command` をダブルクリックします。ターミナルが開き、次を順に行います。
   - このフォルダの中に Python の作業用の環境（`.venv/`）を作る
   - 棋譜の変換に使う部品（cshogi・numpy）を入れる
   - Rust がなければ入れてよいか聞く
   - エンジンをビルドし、`ShogiNNUE.app` をデスクトップに作る
2. Python 3.9 以上が必要です（なければ python.org から入れてください）。
3. 初回だけ「開発元を確認できません」と出たら、右クリック →「開く」で開いてください。zip で受け取った場合に出ることがあります。

**起動**：デスクトップの `ShogiNNUE.app` をダブルクリック。右上の「評価関数」で、使うモデルを選びます。何も選ばなければ駒の点数で動きます。

| タブ | できること |
| --- | --- |
| 対局 | 先手・後手と 1手 1秒／3秒／10秒 を選んでエンジンと指す。駒はクリックでもドラッグでも動かせる。考えている間の評価値（先手から見た値と勝率）・深さ・読み筋を表示。待った・投了・入玉宣言・棋譜の保存（`kifu/`）・棋譜解析へ送る |
| 棋譜解析 | KIF・CSA を開き、各局面をエンジンに決まった時間ずつ読ませて形勢グラフを描く（青＝エンジン、灰＝駒の点数）。グラフや指し手のクリック、左右の矢印キーで局面を選ぶと、その読み筋を表示。勝率が 15 ポイント以上下がった手に印を付ける |
| 学習 | モデルの一覧と追加、Colab との受け渡し（下）、自己対局での教師データ作り（開始・停止・進み具合）、棋譜の変換 |

## Colab で学習して、モデルだけを受け取る

動くのは「学習したパラメーターだけのモデル」（評価関数ファイル `.bin`、約64MB）だけです。
エンジンのコードは Colab に送りません。Colab では Python の学習コードだけが動きます。

```
Mac（このアプリ）                     Google ドライブ / マイドライブ / shogi_nnue/       Colab
① 学習コードを書き出す   ───────→  code/（src/nnue・ノートブック）  ──→ ノートブックが読み込む
② 教師データを送る       ───────→  data/<名前>/                      ──→ 学習に使う（段階3）
③ モデルを取り込む       ←───────  models/<名前>.bin                 ←── 学習して書き出す
```

1. Mac に「パソコン版 Google ドライブ」を入れてログインする（ドライブが Finder に出ます）。
2. アプリの「学習」→「Colab で学習」で「自動で探す」を押し、ドライブの `shogi_nnue` フォルダを設定する。
3. 手順 1 の「書き出す」を押す（初回と、コードを更新したとき）。ドライブに `shogi_nnue/train_nnue_colab.ipynb` ができる。
4. 段階3なら手順 2 の「送る」で、Mac で作った教師データを送る（段階2は不要。Colab の中で棋譜を取得する）。
5. ドライブの `train_nnue_colab.ipynb` を Colab で開き、上から順に実行する。最後に `shogi_nnue/models/<名前>.bin` ができる。
6. アプリが 1 分ごとにドライブを見て、新しいモデルを `models/nnue/` に取り込む（手順 4 の「取り込む」を押してもよい）。
   取り込む前に、形式・構造・大きさ・チェックサムを確かめる。同期の途中で壊れているものは取り込まない。
7. 右上の「評価関数」で新しいモデルを選ぶと、対局・解析に使われる。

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
| `models/nnue/` | 評価関数ファイル（世代ごと。Git には入れない。フォルダは `Setup.command` かアプリの起動時に作られる） |
| `data/nnue/` | 学習用の局面ファイル（Git には入れない） |
| `native/` | デスクトップアプリ（Swift）。`Shogi.swift` が盤と棋譜、`Engine.swift` がエンジンとの通信、`Model.swift` が状態、`PieceArt.swift` が駒と盤の絵 |
| `src/shogi_app/` | 前の版のデスクトップアプリ（PySide6）。`pip install -e ".[app]"` の後、`python -m shogi_app` で動く |
| `scripts/`・`Setup.command` | アプリの作成と、最初の準備 |
| `tests/` | Python 側のテスト（エンジンとの照合・アプリの動作を含む）。エンジン単体のテストは `engine/src/` の中 |
| `docs/` | 設計メモ |

評価関数ファイル（約64MB）の扱い：

- 名前の例：`gen1.bin`（段階2：棋譜の勝敗だけ）、`gen2.bin`（段階3の1世代目）…
- 中身の説明（学習データの識別子・何周目・確認用の誤差）はファイルの先頭に書いてあり、
  エンジンに読ませると `info string loaded ... (説明)` と表示されます。
- 整数化の確認結果は、`<ファイル名>.quant.json` として隣に置かれます。
- 採用しなかった世代は、ディスクの節約のために消してかまいません（学習の途中状態は Colab 側のドライブに残っています）。

## 準備

```bash
cd engine && cargo build --release
```

できたエンジンは `engine/target/release/shogi-nnue-engine` です。`engine/.cargo/config.toml` で「このマシンの CPU 向け」に最適化しているので（Apple Silicon なら NEON の拡張命令を使う）、作った実行ファイルは別の種類の CPU では動かないことがあります。

Python 側（3.9 以上）：

```bash
pip install -e ".[app,train,test]"
```

Mac でアプリとして使うだけなら、`Setup.command` をダブルクリックすれば、ここまでを自動で行います。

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
`src/nnue/usi_client.py` の `EnginePlayer` を使って行います（下の「アプリへの組み込み」）。

### 段階2：棋譜の勝敗で学習した NNUE

1. 棋譜を局面ファイルに変換（Colab のノートブックでも同じことをします）

   ```bash
   python -m nnue.convert --input 棋譜のフォルダ --out data/nnue/kifu1
   ```

   平手・勝敗がはっきりした対局（投了・詰み・入玉宣言）だけを使い、16 手目まで・王手・駒の取り合いの途中・重複した局面を除きます。
   同じ局面が何局かに出たときは、勝敗を平均して 1 つにまとめます。
   対局単位で学習用 90%・確認用 5%・テスト用 5% に分け、除いた対局と理由は `excluded.csv` に残ります。

2. 学習（Colab では `notebooks/train_nnue_colab.ipynb`）

   ```bash
   python -m nnue.train --train data/nnue/kifu1/train.bin --val data/nnue/kifu1/val.bin --out runs/gen1
   ```

   10 分ごとに途中保存し、同じコマンドで続きから再開します。`runs/gen1/STOP` を作ると保存して止まります。
   確認用の誤差がいちばん小さかった回が `best.pt` に、使った設定が `config.json` に残ります。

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
- できた局面ファイルを Google ドライブに置き、ノートブックの 4-B から学習します（`--lambda 0.7` 前後から。`--skip-captures` で駒の取り合いの途中を除く）。
- 新しい世代は、前の世代と対局させて強くなったときだけ採用します。

### 段階4：棋譜解析の形勢グラフ

`EnginePlayer.analyze(board, movetime_ms=500)` が先手から見た評価値と読み筋を返します。
エンジンがないときは今の駒の点数のまま使えます。

## アプリへの組み込み

```python
from nnue.usi_client import EnginePlayer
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
- デスクトップアプリの棋譜の読み込みは、駒落ちの KIF と、途中の局面から始まる KIF に対応していません。

## ライセンス

GPL v3（`LICENSE`）。
