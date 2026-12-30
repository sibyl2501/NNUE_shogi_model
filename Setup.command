#!/bin/bash
# NNUE 将棋エンジンの準備（最初に 1 回だけ。コードを更新したときももう一度実行してよい）
#  0. Apple のコマンドラインツール（コンパイラ）があるか確かめる
#  1. Python の作業用の環境（.venv）を、このフォルダの中に作る
#  2. 棋譜の変換に使う cshogi・numpy を入れる
#  3. Rust がなければ入れてよいか聞く
#  4. エンジン（Rust）をビルドし、アプリ（Swift）をデスクトップに作る
# 画面に出したものは logs/setup.log にも残る（うまくいかないときはこれを見る）。
cd "$(dirname "$0")" || exit 1
mkdir -p logs
exec > >(tee -a logs/setup.log) 2>&1
echo "=== NNUE 将棋エンジン：準備（$(date '+%Y-%m-%d %H:%M:%S')）==="
echo "フォルダ：$(pwd)"
echo

finish() {
  echo
  if [ "$1" != 0 ]; then echo "記録：$(pwd)/logs/setup.log"; fi
  read -r -p "Enter キーで閉じます" _; exit "$1"
}

# --- 0. Apple のコマンドラインツール（cshogi とエンジンのビルドに必要）---
if ! xcode-select -p >/dev/null 2>&1; then
  echo "ビルドに Apple のコマンドラインツールが必要です。いまから入れる画面を出します。"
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
.venv/bin/python3 -m pip install --upgrade pip >/dev/null
echo "部品を入れています（初回は数分かかります）…"
# cshogi は Mac 用のビルド済みのものがなく、その場でビルドされる。
# python.org の Python は Intel 用と Apple Silicon 用を同時にビルドしようとするが、
# cshogi の setup.py は「今の CPU」向けの指定しか付けないので、もう一方の CPU 向けが失敗する
# （Apple Silicon では Intel 用に -mcpu=apple-m1 が付き、Intel 専用の命令が使えず止まる）。
# そこで、Python が動いている CPU 向けだけをビルドさせる。
ARCH="$(.venv/bin/python3 -c 'import platform; print(platform.machine())')"
export ARCHFLAGS="-arch $ARCH"
echo "ビルドする CPU：$ARCH"
.venv/bin/python3 -m pip install -e . || { echo "部品を入れられませんでした"; finish 1; }
.venv/bin/python3 -c "import cshogi, numpy; cshogi.Board()" \
  || { echo "部品を読み込めませんでした"; finish 1; }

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
if [ "$(sw_vers -productVersion | cut -d. -f1)" -ge 27 ] && [ "$(uname -m)" = arm64 ]; then
  echo "アプリを作っています（1 分ほど）…"
  sh scripts/bundle.sh || { echo "アプリを作れませんでした"; finish 1; }
  echo "準備ができました。デスクトップの ShogiNNUE.app をダブルクリックして起動してください。"
else
  echo "エンジンの準備ができました。アプリの画面には macOS 27 以降と Apple シリコンが必要です。"
  echo "前の版の画面なら使えます：.venv/bin/python3 -m pip install -e \".[app]\" の後、.venv/bin/python3 -m shogi_app"
fi
echo "（Colab で学習したい場合だけ：.venv/bin/python3 -m pip install -e \".[train]\" で PyTorch も入ります）"
finish 0
