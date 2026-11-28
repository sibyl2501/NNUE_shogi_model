//! USI プロトコル（将棋エンジンと GUI の会話の決まり）。
//!
//! 探索は別のスレッドで動かし、こちらのスレッドはいつでも stop / quit を受け取れるようにする。
//! 探索に使う `Searcher`（置換表を含む）はスレッドに渡し、終わったら返してもらう。
//! こうすると置換表を毎手作り直さずに済み、ロックも要らない。

use std::io::BufRead;
use std::path::Path;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::thread::JoinHandle;

use crate::eval::Evaluator;
use crate::movegen::GenType;
use crate::nnue::{self, Network, NnueEval};
use crate::position::Position;
use crate::search::{score_to_usi, SearchOptions, SearchResult, Searcher};
use crate::timeman::Limits;
use crate::types::*;

pub const ENGINE_NAME: &str = "ShogiNNUE";
pub const ENGINE_AUTHOR: &str = "ShogiAI Studio";
/// 探索スレッドのスタックの大きさ（深い再帰で溢れないように大きめにとる）
pub const SEARCH_STACK_SIZE: usize = 256 * 1024 * 1024;

#[derive(Clone, Debug)]
pub struct EngineOptions {
    pub hash_mb: usize,
    pub threads: usize,
    pub eval_file: String,
    pub multipv: usize,
    pub network_delay: u64,
    pub mate1_in_search: bool,
}

impl Default for EngineOptions {
    fn default() -> Self {
        EngineOptions { hash_mb: 256, threads: 1, eval_file: String::new(), multipv: 1, network_delay: 100, mate1_in_search: true }
    }
}

pub struct UsiEngine {
    pos: Position,
    opts: EngineOptions,
    searcher: Option<Searcher>,
    thread: Option<JoinHandle<Searcher>>,
    stop: Arc<AtomicBool>,
    net: Option<Arc<Network>>,
    /// 読み込み済みの評価関数ファイル（同じなら読み直さない）
    loaded_eval: Option<String>,
    hash_dirty: bool,
}

impl Default for UsiEngine {
    fn default() -> Self {
        Self::new()
    }
}

impl UsiEngine {
    pub fn new() -> UsiEngine {
        let opts = EngineOptions::default();
        let stop = Arc::new(AtomicBool::new(false));
        let mut s = Searcher::new(opts.hash_mb, Evaluator::Material);
        s.stop = stop.clone();
        UsiEngine {
            pos: Position::startpos(),
            opts,
            searcher: Some(s),
            thread: None,
            stop,
            net: None,
            loaded_eval: None,
            hash_dirty: false,
        }
    }

    /// 標準入力から 1 行ずつ読んで処理する。quit で終わる。
    pub fn run(&mut self) {
        let stdin = std::io::stdin();
        for line in stdin.lock().lines() {
            let Ok(line) = line else { break };
            // 万一どこかで落ちても、エンジンごと止まらずにエラーを返す（N-05）
            let r = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| self.handle(&line)));
            match r {
                Ok(true) => {}
                Ok(false) => break,
                Err(_) => {
                    println!("info string error: internal error while handling '{}'", line.trim());
                    self.recover();
                }
            }
        }
        self.wait_search();
    }

    fn recover(&mut self) {
        self.wait_search();
        if self.searcher.is_none() {
            let mut s = Searcher::new(self.opts.hash_mb, self.make_evaluator());
            s.stop = self.stop.clone();
            self.searcher = Some(s);
        }
    }

    fn make_evaluator(&self) -> Evaluator {
        match &self.net {
            Some(n) => Evaluator::Nnue(NnueEval::new(n.clone())),
            None => Evaluator::Material,
        }
    }

    /// 探索中なら終わるのを待って、Searcher を取り戻す
    fn wait_search(&mut self) {
        if let Some(h) = self.thread.take() {
            match h.join() {
                Ok(s) => self.searcher = Some(s),
                Err(_) => {
                    println!("info string error: search thread crashed; resetting");
                    let mut s = Searcher::new(self.opts.hash_mb, self.make_evaluator());
                    s.stop = self.stop.clone();
                    self.searcher = Some(s);
                }
            }
        }
    }

    fn is_searching(&self) -> bool {
        self.thread.as_ref().map(|h| !h.is_finished()).unwrap_or(false)
    }

    /// 1 行のコマンドを処理する。false を返したら終了。
    pub fn handle(&mut self, line: &str) -> bool {
        let tokens: Vec<&str> = line.split_whitespace().collect();
        let Some(&cmd) = tokens.first() else { return true };
        match cmd {
            "usi" => {
                println!("id name {}", ENGINE_NAME);
                println!("id author {}", ENGINE_AUTHOR);
                println!("option name USI_Hash type spin default 256 min 1 max 4096");
                println!("option name Threads type spin default 1 min 1 max 64");
                println!("option name EvalFile type string default <empty>");
                println!("option name MultiPV type spin default 1 min 1 max 32");
                println!("option name NetworkDelay type spin default 100 min 0 max 10000");
                println!("option name Mate1InSearch type check default true");
                println!("usiok");
            }
            "isready" => {
                if !self.is_searching() {
                    self.wait_search();
                    self.prepare();
                }
                println!("readyok");
            }
            "setoption" => self.setoption(&tokens),
            "usinewgame" => {
                self.wait_search();
                self.prepare();
                if let Some(s) = self.searcher.as_mut() {
                    s.new_game();
                }
            }
            "position" => {
                self.wait_search();
                self.position(&tokens);
            }
            "go" => {
                self.wait_search();
                self.go(&tokens);
            }
            "stop" | "gameover" => {
                self.stop.store(true, Ordering::Relaxed);
                self.wait_search();
            }
            "ponderhit" => {} // 先読み（ponder）はまだ対応していない。USI_Ponder を出していないので来ないはず
            "quit" => {
                self.stop.store(true, Ordering::Relaxed);
                self.wait_search();
                return false;
            }
            // ---- ここから先は人や確認用ツールが使う独自のコマンド ----
            "d" => print!("{}", self.pos.display()),
            "eval" => {
                self.wait_search();
                self.prepare();
                let s = self.searcher.as_mut().unwrap();
                s.eval.reset();
                let v = s.eval.evaluate(&self.pos);
                println!("info string eval {} ({}) material {}", v, s.eval.name(), self.pos.material());
            }
            "moves" => {
                let mut v: Vec<String> = self.pos.legal_moves(GenType::All).iter().map(|m| m.to_usi()).collect();
                v.sort();
                println!("info string moves {}", v.join(" "));
            }
            "perft" => {
                let d = tokens.get(1).and_then(|s| s.parse().ok()).unwrap_or(3);
                let t = std::time::Instant::now();
                let n = self.pos.perft(d);
                println!("info string perft {} nodes {} time {}", d, n, t.elapsed().as_millis());
            }
            _ => println!("info string unknown command: {}", line.trim()),
        }
        true
    }

    /// isready で行う重い準備：評価関数ファイルの読み込みと置換表の確保
    fn prepare(&mut self) {
        let want = self.opts.eval_file.trim().to_string();
        let want_opt = if want.is_empty() || want == "<empty>" { None } else { Some(want.clone()) };
        if want_opt != self.loaded_eval {
            self.net = None;
            if let Some(path) = &want_opt {
                match Network::load(Path::new(path)) {
                    Ok(n) => {
                        println!("info string loaded {} ({})", path, n.description);
                        self.net = Some(Arc::new(n));
                    }
                    Err(e) => {
                        // 読めないときは理由を伝えて、駒の点数で動く（F-06・F-07）
                        println!("info string error: EvalFile '{}' could not be loaded: {}", path, e);
                        println!("info string falling back to material evaluation");
                    }
                }
            }
            self.loaded_eval = want_opt;
            if let Some(s) = self.searcher.as_mut() {
                s.eval = match &self.net {
                    Some(n) => Evaluator::Nnue(NnueEval::new(n.clone())),
                    None => Evaluator::Material,
                };
            }
        }
        if self.hash_dirty {
            if let Some(s) = self.searcher.as_mut() {
                s.tt.resize(self.opts.hash_mb);
            }
            self.hash_dirty = false;
        }
    }

    fn setoption(&mut self, t: &[&str]) {
        // setoption name <名前> [value <値>]
        let ni = t.iter().position(|&x| x == "name");
        let vi = t.iter().position(|&x| x == "value");
        let Some(ni) = ni else {
            println!("info string error: setoption without name");
            return;
        };
        let name_end = vi.unwrap_or(t.len());
        let name = t[ni + 1..name_end.max(ni + 1)].join(" ");
        let value = vi.map(|v| t[v + 1..].join(" ")).unwrap_or_default();
        let num = || value.parse::<u64>().ok();
        match name.as_str() {
            "USI_Hash" | "Hash" => {
                if let Some(v) = num() {
                    self.opts.hash_mb = (v as usize).clamp(1, 4096);
                    self.hash_dirty = true;
                }
            }
            "Threads" => {
                if let Some(v) = num() {
                    self.opts.threads = (v as usize).max(1);
                    if self.opts.threads > 1 {
                        println!("info string note: parallel search is not implemented yet; using 1 thread");
                    }
                }
            }
            "EvalFile" => self.opts.eval_file = value,
            "MultiPV" => {
                if let Some(v) = num() {
                    self.opts.multipv = (v as usize).clamp(1, 32);
                }
            }
            "NetworkDelay" => {
                if let Some(v) = num() {
                    self.opts.network_delay = v;
                }
            }
            "Mate1InSearch" => self.opts.mate1_in_search = value != "false",
            "USI_Ponder" | "USI_OwnBook" => {}
            _ => println!("info string unknown option: {}", name),
        }
    }

    fn position(&mut self, t: &[&str]) {
        match parse_position_command_lenient(t) {
            (Some(p), None) => self.pos = p,
            (Some(p), Some(e)) => {
                println!("info string error: {}", e);
                self.pos = p;
            }
            (None, Some(e)) => println!("info string error: {}", e),
            (None, None) => {}
        }
    }

    fn go(&mut self, t: &[&str]) {
        let mut l = Limits::default();
        let mut i = 1;
        let num = |i: usize| t.get(i).and_then(|s| s.parse::<i64>().ok()).unwrap_or(0).max(0) as u64;
        while i < t.len() {
            match t[i] {
                "btime" => { l.time[BLACK] = num(i + 1); i += 1; }
                "wtime" => { l.time[WHITE] = num(i + 1); i += 1; }
                "binc" => { l.inc[BLACK] = num(i + 1); i += 1; }
                "winc" => { l.inc[WHITE] = num(i + 1); i += 1; }
                "byoyomi" => { l.byoyomi = num(i + 1); i += 1; }
                "movetime" => { l.movetime = num(i + 1); i += 1; }
                "depth" => { l.depth = Some(num(i + 1).max(1) as i32); i += 1; }
                "nodes" => { l.nodes = Some(num(i + 1).max(1)); i += 1; }
                "infinite" => l.infinite = true,
                "ponder" => l.infinite = true,
                "mate" => {
                    println!("checkmate notimplemented");
                    return;
                }
                _ => {}
            }
            i += 1;
        }
        self.prepare();
        let mut searcher = self.searcher.take().unwrap();
        self.stop.store(false, Ordering::Relaxed);
        searcher.stop = self.stop.clone();
        let mut pos = self.pos.clone();
        let opts = SearchOptions {
            multipv: self.opts.multipv,
            network_delay: self.opts.network_delay,
            verbose: true,
            mate1_in_search: self.opts.mate1_in_search,
        };
        let h = std::thread::Builder::new()
            .stack_size(SEARCH_STACK_SIZE)
            .spawn(move || {
                let r = searcher.go(&mut pos, &l, &opts);
                println!("{}", bestmove_line(&r));
                searcher
            })
            .expect("探索スレッドを作れません");
        self.thread = Some(h);
    }
}

/// 「position startpos moves ...」「position sfen ... moves ...」を読む。
/// 不正な手があれば、そこまでの局面とエラーの両方を返す（落ちずに続けられるように、N-05）。
pub fn parse_position_command_lenient(t: &[&str]) -> (Option<Position>, Option<String>) {
    let mi = t.iter().position(|&x| x == "moves");
    let head_end = mi.unwrap_or(t.len());
    let base = if t.get(1) == Some(&"startpos") {
        Ok(Position::startpos())
    } else if t.get(1) == Some(&"sfen") {
        Position::from_sfen(&t[2..head_end].join(" "))
    } else {
        Err("position の後は startpos か sfen".to_string())
    };
    let mut pos = match base {
        Ok(p) => p,
        Err(e) => return (None, Some(e)),
    };
    if let Some(mi) = mi {
        for (k, s) in t[mi + 1..].iter().enumerate() {
            match pos.parse_usi_move(s) {
                Some(m) => pos.do_move(m),
                None => return (Some(pos), Some(format!("illegal move '{}' at move {}", s, k + 1))),
            }
        }
    }
    (Some(pos), None)
}

/// 厳しい版：不正な手があればエラー
pub fn parse_position_command(t: &[&str]) -> Result<Position, String> {
    match parse_position_command_lenient(t) {
        (Some(p), None) => Ok(p),
        (_, Some(e)) => Err(e),
        (None, None) => Err("局面がありません".into()),
    }
}

pub fn bestmove_line(r: &SearchResult) -> String {
    if r.declare_win {
        "bestmove win".to_string()
    } else if r.resign || !r.best.is_some() {
        "bestmove resign".to_string()
    } else if let Some(p) = r.ponder {
        format!("bestmove {} ponder {}", r.best.to_usi(), p.to_usi())
    } else {
        format!("bestmove {}", r.best.to_usi())
    }
}

/// ベンチマーク：決まった局面を決まった深さで読み、局面数と速さを出す（N-01 の測定用）
pub fn bench(depth: i32, eval_file: Option<&str>, hash_mb: usize, mate1: bool) {
    let net = eval_file.map(|p| Arc::new(Network::load(Path::new(p)).unwrap_or_else(|e| panic!("{}", e))));
    let positions = [
        crate::position::SFEN_HIRATE,
        "lnsgkgsnl/1r5b1/pppppp1pp/6p2/9/2P6/PP1PPPPPP/1B5R1/LNSGKGSNL b - 3",
        "ln1g3nl/1r1sk1gb1/p1ppppspp/1p4p2/7P1/2P6/PPSPPPP1P/1B3S1R1/LN1GKG1NL b - 15",
        "l6nl/1r2g1gk1/2n1spsp1/p1pp2p1p/1p2P2P1/P1PS1PP1P/1PSG2N2/2GB5/LN1K4L w BPp 51",
        "lnsg1g1nl/1r3k1b1/pppp1pppp/4s4/9/2P1P4/PP1P1PPPP/1BK2S1R1/LNSG1G1NL b - 9",
        "8l/1l+R2P3/p2pBG1pp/kps1p4/Nn1P2G2/P1P1P2PP/1PS6/1KSG3+r1/LN2+p3L w Sbgn3p 124",
    ];
    let mut total = 0u64;
    let t = std::time::Instant::now();
    for (k, sfen) in positions.iter().enumerate() {
        let mut pos = Position::from_sfen(sfen).unwrap();
        let mut s = Searcher::new(hash_mb, Evaluator::new(net.clone()));
        let opts = SearchOptions { verbose: false, mate1_in_search: mate1, ..Default::default() };
        let t0 = std::time::Instant::now();
        let r = s.go(&mut pos, &Limits { depth: Some(depth), ..Default::default() }, &opts);
        let ms = t0.elapsed().as_millis().max(1) as u64;
        println!(
            "position {}: depth {} best {} score {} nodes {} time {} ms nps {}",
            k + 1,
            r.depth,
            r.best.to_usi(),
            score_to_usi(r.score),
            r.nodes,
            ms,
            r.nodes * 1000 / ms
        );
        total += r.nodes;
    }
    let ms = t.elapsed().as_millis().max(1) as u64;
    println!("total nodes {} time {} ms nps {}", total, ms, total * 1000 / ms);
    let _ = nnue::ARCH_NAME;
}
