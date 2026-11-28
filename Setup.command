#!/bin/bash
# NNUE 将棋エンジンの準備（最初に 1 回だけ。コードを更新したときももう一度実行してよい）
#  0. Apple のコマンドラインツール（コンパイラ）があるか確かめる
#  1. Python の作業用の環境（.venv）を、このフォルダの中に作る
#  2. 画面の部品（PySide6）・cshogi・numpy を入れる
#  3. Rust がなければ入れてよいか聞く
#  4. エンジン（Rust）をビルドする
cd "$(dirname "$0")" || exit 1
echo "=== NNUE 将棋エンジン：準備 ==="
echo "フォルダ：$(pwd)"
echo

finish() { echo; read -r -p "Enter キーで閉じます" _; exit "$1"; }

mkdir -p logs
LOG="$(pwd)/logs/setup.log"
echo "=== $(date) 準備 ===" >> "$LOG"

# --- 0. Apple のコマンドラインツール（cshogi とエンジンのビルドに使うコンパイラ） ---
if ! xcode-select -p >/dev/null 2>&1; then
  echo "部品のビルドに Apple のコマンドラインツールが必要です。いまから入れる画面を出します。"
  echo "入れ終わったら、もう一度この Setup.command を実行してください。"
  xcode-select --install
  finish 1
fi

# --- 1. Python ---
PY=""
for c in /opt/homebrew/bin/python3 /usr/local/bin/python3 /Library/Frameworks/Python.framework/Versions/Current/bin/python3 /usr/bin/python3; do
  if [ -x "$c" ] && "$c" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' 2>/dev/null; then PY="$c"; break; fi
done
if [ -z "$PY" ]; then
  echo "Python 3.9 以上が見つかりません。"
  echo "https://www.python.org/downloads/ から入れてから、もう一度これを実行してください。"
  finish 1
fi
echo "Python：$PY（$("$PY" --version)）"
if [ ! -x .venv/bin/python3 ]; then
  "$PY" -m venv .venv || { echo "作業用の環境を作れませんでした"; finish 1; }
fi
.venv/bin/python3 -m pip install --upgrade pip >> "$LOG" 2>&1

# cshogi には Mac 用のビルド済みのものがなく、ここでソースからビルドする。
# python.org の Python は「Intel 用と Apple Silicon 用の両方」を一度にビルドしようとするが、
# cshogi は Apple Silicon では -mcpu=apple-m1 を付けるため、Intel 用のビルドが失敗する。
# そこで、この Mac の CPU 向けだけにビルドするよう指定する。
# また cshogi は numpy の C の機能を使うので、実行時と同じ numpy でビルドしないと起動で落ちる
# （Python 3.12 では cshogi が numpy 1.26 でビルドするよう決めていて、numpy 2 と組み合わさるとこうなる）。
# そこで先に numpy などを入れ、その numpy に合わせて cshogi をビルドする（--no-build-isolation）。
export ARCHFLAGS="-arch $(uname -m)"
export MACOSX_DEPLOYMENT_TARGET=11.0
echo "部品を入れています（初回は cshogi のビルドで数分かかります）…"
ok=1
.venv/bin/python3 -m pip install --upgrade setuptools wheel cython numpy >> "$LOG" 2>&1 || ok=0
if [ $ok = 1 ] && ! .venv/bin/python3 -c "import cshogi, numpy" >/dev/null 2>&1; then
  .venv/bin/python3 -m pip install --force-reinstall --no-deps --no-cache-dir --no-build-isolation --no-binary cshogi cshogi >> "$LOG" 2>&1 || ok=0
fi
if [ $ok = 1 ]; then
  .venv/bin/python3 -m pip install -e ".[app]" >> "$LOG" 2>&1 || ok=0
fi
if [ $ok = 1 ]; then
  .venv/bin/python3 -c "import cshogi, numpy, PySide6; cshogi.Board()" >> "$LOG" 2>&1 || ok=0
fi
if [ $ok = 0 ]; then
  echo
  echo "部品を入れられませんでした。最後の部分："
  tail -n 25 "$LOG"
  echo
  echo "全体の記録：$LOG （このファイルを見せてもらえれば原因を調べられます）"
  finish 1
fi
echo "部品を入れました"

# --- 2. Rust ---
CARGO=""
for c in "$HOME/.cargo/bin/cargo" /opt/homebrew/bin/cargo /usr/local/bin/cargo; do
  if [ -x "$c" ]; then CARGO="$c"; break; fi
done
if [ -z "$CARGO" ]; then
  echo
  echo "エンジンのビルドに Rust が必要です（rustup の公式の入れ方で、ホームフォルダの .cargo に入ります）。"
  read -r -p "いまから入れますか？ [y/N] " ans
  if [ "$ans" = "y" ] || [ "$ans" = "Y" ]; then
    curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh -s -- -y || { echo "Rust を入れられませんでした"; finish 1; }
    CARGO="$HOME/.cargo/bin/cargo"
  else
    echo "Rust を入れずに終わります。エンジンなしでは対局・解析ができません。"
    finish 1
  fi
fi

# --- 3. エンジンのビルド ---
echo "エンジンをビルドしています（初回は 1 分ほど）…"
(cd engine && "$CARGO" build --release) || { echo "ビルドに失敗しました"; finish 1; }
./engine/target/release/shogi-nnue-engine bench 6 | tail -1

mkdir -p models/nnue data/nnue kifu
echo
echo "準備ができました。ShogiNNUE.app をダブルクリックして起動してください。"
echo "（Colab で学習したい場合だけ：.venv/bin/python3 -m pip install -e \".[train]\" で PyTorch も入ります）"
finish 0
