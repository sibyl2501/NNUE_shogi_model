# 借りたもの・参考にしたものの出どころ

このプロジェクトは GPL v3 です（`LICENSE`）。下のプロジェクトから、**コードではなく番号の並び・計算の決まり・工夫の考え方**を借りています。
コードを写した箇所はありません。借りた形と、その形になっている理由は `docs/設計メモ.md` にまとめています。

| 借りたもの | 出どころ | ライセンス | 使っている場所 |
| --- | --- | --- | --- |
| 升・駒の番号の付け方、BonaPiece の並び（1,548 通り、持ち駒の枚数ごとの番号、成った小駒を金にまとめる） | やねうら王（YaneuraOu）。BonaPiece は Bonanza 由来 | GPL v3 | engine/src/types.rs, bona.rs, src/nnue/constants.py |
| HalfKP 256x2-32-32 の形、整数化のきまり（16 ビット・8 ビット・64 で割る） | NNUE（那須悠、2018）／やねうら王・Stockfish の実装の考え方 | GPL v3 | engine/src/nnue.rs, src/nnue/model.py, export.py |
| factorizer（玉の位置によらない駒の重みを一緒に学ぶ） | やねうら王の学習部・nnue-pytorch の考え方 | GPL v3 | src/nnue/model.py |
| 駒の点数（歩 90 … 竜 1395） | やねうら王の駒得評価（Bonanza 由来の値） | GPL v3 | engine/src/material.rs |
| 探索の工夫（PVS、ヌルムーブ、LMR の対数の式、Futility、置換表の 3 項目 32 バイトの詰め方、MVV-LVA、SEE） | Stockfish ほか、チェス・将棋エンジンで広く使われている一般的な方法 | GPL v3（Stockfish） | engine/src/search.rs, tt.rs, see.rs |
| 連続王手の千日手の判定（連続王手の回数を局面ごとに持つ） | やねうら王の考え方 | GPL v3 | engine/src/position.rs |
| Zobrist ハッシュ、splitmix64、xorshift64* | 一般的な方法（公知） | — | engine/src/zobrist.rs, rng.rs |
| CRC-32（多項式 0xEDB88320） | zlib と同じ標準の CRC-32 | — | engine/src/nnue.rs |

## 使っているライブラリ

| ライブラリ | 用途 | ライセンス |
| --- | --- | --- |
| cshogi | 棋譜（KIF・CSA）の読み込み、合法手の答え合わせ、対局の勝敗判定 | GPL v3 |
| numpy | 局面ファイルの読み書き・特徴量の計算 | BSD |
| PyTorch | 学習 | BSD |

エンジン本体（Rust）は外部のクレートを使っていません。

## 学習データ

学習データは、データごとの利用条件に従います。使うデータを決めたら、ここに出どころと条件を書き足してください。

| データ | 出どころ | 利用条件 | 使った世代 |
| --- | --- | --- | --- |
| （例）floodgate の棋譜 | http://wdoor.c.u-tokyo.ac.jp/shogi/ | 使う前に運営元の案内を確認して記入 | — |
| 自己対局の教師データ | このエンジンの gensfen で作成 | 自作 | — |
