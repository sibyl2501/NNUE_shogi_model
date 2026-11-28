//! 実行ファイルの入口。
//!
//! 引数なし            … USI エンジンとして動く（GUI・アプリから使う）
//! bench [深さ] [評価関数ファイル]   … 速さを測る
//! perft 深さ [SFEN]   … 局面数を数える（合法手生成の検査）
//! gensfen ...         … 自己対局で教師データを作る（--help で説明）
//! 以下は Python 側のテストが使う確認用のコマンド（標準入力から SFEN を 1 行ずつ読む）
//! movelist            … 合法手の一覧
//! features            … HalfKP の特徴量の番号
//! evalsfen ファイル    … 評価値（ファイルを省略すると駒の点数）

use std::io::BufRead;
use std::path::Path;
use std::sync::Arc;

use shogi_nnue_engine::eval::Evaluator;
use shogi_nnue_engine::gensfen;
use shogi_nnue_engine::movegen::GenType;
use shogi_nnue_engine::nnue::{active_features, Network};
use shogi_nnue_engine::position::{Position, SFEN_HIRATE};
use shogi_nnue_engine::types::*;
use shogi_nnue_engine::usi::{bench, UsiEngine, SEARCH_STACK_SIZE};

fn for_each_sfen(mut f: impl FnMut(Result<Position, String>)) {
    for line in std::io::stdin().lock().lines() {
        let Ok(line) = line else { break };
        let line = line.trim();
        if line.is_empty() {
            continue;
        }
        let sfen = line.strip_prefix("sfen ").unwrap_or(line);
        f(Position::from_sfen(sfen));
    }
}

fn main() {
    let args: Vec<String> = std::env::args().collect();
    let sub = args.get(1).cloned().unwrap_or_default();
    match sub.as_str() {
        "" | "usi" => {
            // USI のコマンドも探索と同じく深い再帰を使う（perft など）ので、大きなスタックで動かす
            let h = std::thread::Builder::new()
                .stack_size(SEARCH_STACK_SIZE)
                .spawn(move || {
                    let mut e = UsiEngine::new();
                    if sub == "usi" {
                        e.handle("usi");
                    }
                    e.run();
                })
                .unwrap();
            let _ = h.join();
        }
        "bench" => {
            let depth = args.get(2).and_then(|s| s.parse().ok()).unwrap_or(8);
            let eval = args.get(3).map(|s| s.as_str()).filter(|s| *s != "-");
            let mate1 = args.get(4).map(|s| s != "nomate1").unwrap_or(true);
            bench(depth, eval, 64, mate1);
        }
        "perft" => {
            let depth: u32 = args.get(2).and_then(|s| s.parse().ok()).unwrap_or(4);
            let sfen = if args.len() >= 4 { args[3..].join(" ") } else { SFEN_HIRATE.to_string() };
            match Position::from_sfen(&sfen) {
                Ok(mut pos) => {
                    let t = std::time::Instant::now();
                    let n = pos.perft(depth);
                    println!("{} ({} ms)", n, t.elapsed().as_millis());
                }
                Err(e) => {
                    eprintln!("error: {}", e);
                    std::process::exit(1);
                }
            }
        }
        "movelist" => for_each_sfen(|p| match p {
            Ok(mut pos) => {
                let mut v: Vec<String> = pos.legal_moves(GenType::All).iter().map(|m| m.to_usi()).collect();
                v.sort();
                println!("{} | {} | {}", v.join(" "), pos.in_check() as u8, pos.can_declare_win() as u8);
            }
            Err(e) => println!("ERR {}", e),
        }),
        "features" => for_each_sfen(|p| match p {
            Ok(pos) => {
                let b: Vec<String> = active_features(&pos, BLACK).iter().map(|x| x.to_string()).collect();
                let w: Vec<String> = active_features(&pos, WHITE).iter().map(|x| x.to_string()).collect();
                println!("{} | {}", b.join(" "), w.join(" "));
            }
            Err(e) => println!("ERR {}", e),
        }),
        "evalsfen" => {
            let net = match args.get(2) {
                Some(path) => match Network::load(Path::new(path)) {
                    Ok(n) => Some(Arc::new(n)),
                    Err(e) => {
                        eprintln!("error: {}", e);
                        std::process::exit(1);
                    }
                },
                None => None,
            };
            let mut ev = Evaluator::new(net);
            for_each_sfen(|p| match p {
                Ok(pos) => {
                    ev.reset();
                    println!("{}", ev.evaluate(&pos));
                }
                Err(e) => println!("ERR {}", e),
            });
        }
        "randomnet" => {
            // テスト用：乱数の重みで評価関数ファイルを作る
            let out = args.get(2).expect("出力ファイル名が必要");
            let seed = args.get(3).and_then(|s| s.parse().ok()).unwrap_or(1);
            std::fs::write(out, Network::random(seed).to_bytes()).expect("書き込めません");
        }
        "gensfen" => {
            let rest: Vec<String> = args[2..].to_vec();
            let h = std::thread::Builder::new()
                .stack_size(SEARCH_STACK_SIZE)
                .spawn(move || gensfen::main(&rest))
                .unwrap();
            let code = h.join().unwrap_or(1);
            std::process::exit(code);
        }
        _ => {
            eprintln!("unknown subcommand '{}'. usage: shogi-nnue-engine [bench|perft|gensfen|movelist|features|evalsfen]", sub);
            std::process::exit(2);
        }
    }
}
