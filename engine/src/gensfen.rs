//! 教師データ生成モード（段階3、F-08）：自分のエンジンどうしで対局し、
//! 「局面・探索の評価値・最善手・その対局の勝敗」を局面ファイルに書く。
//!
//! - 開始局面：開始局面ファイル（なければ平手）から選び、最初の数手をランダムに指す
//!   （毎回同じ展開にならないようにするため）
//! - 各局面で決めた深さ（または局面数）まで読み、その手を指す
//! - 評価値が ±eval_limit を超えたら、勝敗はほぼ決まっているとして打ち切り、優勢な側の勝ちにする
//! - 1局終わるたびにまとめて書き、進み具合を `<out>.progress.json` に保存する。
//!   止めても（`<out>.stop` を作る・強制終了する）、同じコマンドで続きから再開できる。
//!   データの中身に関わる設定が前と違うときは、混ざらないように再開を断る（局面数とスレッド数は変えてよい）
//!
//! 1局ごとに「対局番号から作った乱数の種」と「空の置換表」で始めるので、
//! 同じ対局番号の対局は、何スレッドで動かしても同じ内容になる。

use std::fs::{self, File, OpenOptions};
use std::io::{BufRead, BufReader, Write};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{Arc, Mutex};
use std::time::Instant;

use crate::eval::Evaluator;
use crate::movegen::GenType;
use crate::nnue::{crc32, Network};
use crate::position::{Position, Repetition};
use crate::record::{Record, RECORD_SIZE};
use crate::rng::Rng;
use crate::search::{SearchOptions, Searcher};
use crate::timeman::Limits;
use crate::types::*;
use crate::usi::parse_position_command;

#[derive(Clone, Debug)]
pub struct GenConfig {
    pub out: PathBuf,
    pub count: u64,
    pub depth: i32,
    pub nodes: Option<u64>,
    pub threads: usize,
    pub seed: u64,
    pub eval: Option<String>,
    pub book: Option<String>,
    pub random_moves: u32,
    pub eval_limit: Value,
    pub hash_mb: usize,
    pub max_ply: u32,
}

const HELP: &str = "\
usage: shogi-nnue-engine gensfen --out FILE [options]
  --out FILE           書き出す局面ファイル（すでにあれば続きから再開）
  --count N            作る局面数（既定 1000000）
  --depth D            1手ごとの探索の深さ（既定 6）
  --nodes N            1手ごとの探索局面数の上限（深さより先に来たら止める）
  --threads T          同時に動かす対局の数（既定 1）
  --seed S             乱数の種（既定 1）
  --eval FILE          評価関数ファイル（省略すると駒の点数）
  --book FILE          開始局面ファイル（1行に1局面。SFEN か「startpos moves ...」）
  --random-moves K     最初にランダムに指す手数（既定 8）
  --eval-limit V       この評価値を超えたら打ち切る（既定 3000）
  --hash MB            スレッドごとの置換表（既定 16）
  --max-ply N          この手数を超えたら引き分け（既定 320）
止めるには <out>.stop というファイルを作る（今の対局を終えてから止まる）";

pub fn parse_args(args: &[String]) -> Result<GenConfig, String> {
    let mut c = GenConfig {
        out: PathBuf::new(),
        count: 1_000_000,
        depth: 6,
        nodes: None,
        threads: 1,
        seed: 1,
        eval: None,
        book: None,
        random_moves: 8,
        eval_limit: 3000,
        hash_mb: 16,
        max_ply: 320,
    };
    let mut i = 0;
    while i < args.len() {
        let key = args[i].as_str();
        if key == "--help" || key == "-h" {
            return Err(HELP.to_string());
        }
        let val = args.get(i + 1).ok_or_else(|| format!("{} の値がありません\n{}", key, HELP))?;
        let num = || val.parse::<u64>().map_err(|_| format!("{} の値 '{}' が数字ではありません", key, val));
        match key {
            "--out" => c.out = PathBuf::from(val),
            "--count" => c.count = num()?,
            "--depth" => c.depth = num()?.clamp(1, 60) as i32,
            "--nodes" => c.nodes = Some(num()?.max(1)),
            "--threads" => c.threads = num()?.clamp(1, 256) as usize,
            "--seed" => c.seed = num()?,
            "--eval" => c.eval = Some(val.clone()),
            "--book" => c.book = Some(val.clone()),
            "--random-moves" => c.random_moves = num()? as u32,
            "--eval-limit" => c.eval_limit = num()?.clamp(100, 30000) as Value,
            "--hash" => c.hash_mb = num()?.clamp(1, 4096) as usize,
            "--max-ply" => c.max_ply = num()?.clamp(10, 10000) as u32,
            _ => return Err(format!("知らないオプション {}\n{}", key, HELP)),
        }
        i += 2;
    }
    if c.out.as_os_str().is_empty() {
        return Err(format!("--out が必要です\n{}", HELP));
    }
    Ok(c)
}

fn progress_path(out: &Path) -> PathBuf {
    PathBuf::from(format!("{}.progress.json", out.display()))
}
fn stop_path(out: &Path) -> PathBuf {
    PathBuf::from(format!("{}.stop", out.display()))
}

/// 進み具合。JSON に書くが、外部クレートを使わないので決まった形の簡単な書き出し・読み込みにしている。
#[derive(Clone, Copy, Debug, Default)]
struct Progress {
    records: u64,
    games: u64,
    next_game: u64,
}

/// 進み具合ファイルから、名前 k の値（数字か文字列）を取り出す。
fn json_value<'a>(s: &'a str, k: &str) -> Option<&'a str> {
    let i = s.find(&format!("\"{}\":", k))?;
    let rest = s[i + k.len() + 3..].trim_start();
    match rest.strip_prefix('"') {
        Some(r) => r.find('"').map(|end| &r[..end]),
        None => Some(&rest[..rest.find(|c: char| !c.is_ascii_digit()).unwrap_or(rest.len())]),
    }
}

fn read_progress(s: &str) -> Option<Progress> {
    let get = |k: &str| json_value(s, k)?.parse().ok();
    Some(Progress { records: get("records")?, games: get("games")?, next_game: get("next_game")? })
}

/// データの中身を決める設定（名前と値）。進み具合ファイルに書き、再開するときに照合する。
/// 評価関数と開始局面は、置き場所が変わっても同じものと分かるように、中身のチェックサムで見分ける。
fn data_settings(cfg: &GenConfig, eval_crc: u32, book_crc: u32) -> Vec<(&'static str, u64)> {
    vec![
        ("seed", cfg.seed),
        ("depth", cfg.depth as u64),
        ("nodes", cfg.nodes.unwrap_or(0)),
        ("random_moves", cfg.random_moves as u64),
        ("eval_limit", cfg.eval_limit as u64),
        ("max_ply", cfg.max_ply as u64),
        ("hash_mb", cfg.hash_mb as u64),
        ("eval_crc", eval_crc as u64),
        ("book_crc", book_crc as u64),
    ]
}

/// 前に作ったときと違う設定を「名前: 前の値 → 今の値」の形で返す。
fn changed_settings(saved: &str, cfg: &GenConfig, settings: &[(&'static str, u64)]) -> Vec<String> {
    let mut out = Vec::new();
    for (k, now) in settings {
        // 古い進み具合ファイルにない項目は比べようがないので飛ばす
        if let Some(old) = json_value(saved, k) {
            if old != now.to_string() {
                out.push(format!("{}: {} → {}", k, old, now));
            }
        }
    }
    if json_value(saved, "eval_crc").is_none() {
        // 古い進み具合ファイルにはチェックサムがないので、ファイル名で比べる
        let name = |p: &str| p.rsplit('/').next().unwrap_or("").to_string();
        let old = name(json_value(saved, "eval").unwrap_or(""));
        let now = name(&eval_label(cfg));
        if old != now {
            out.push(format!("eval: '{}' → '{}'", old, now));
        }
    }
    out
}

fn eval_label(cfg: &GenConfig) -> String {
    cfg.eval.clone().unwrap_or_default().replace('\\', "/").replace('"', "'")
}

/// 仮ファイルに書いてから名前を変える（途中で止まっても壊れたファイルが残らない、N-08）
fn write_progress(path: &Path, p: &Progress, cfg: &GenConfig, settings: &[(&'static str, u64)]) -> std::io::Result<()> {
    let tmp = PathBuf::from(format!("{}.tmp", path.display()));
    let mut s = format!(
        "{{\n  \"format\": \"shogi-nnue-records-v1\",\n  \"record_size\": {},\n  \"records\": {},\n  \"games\": {},\n  \"next_game\": {},\n  \"eval\": \"{}\"",
        RECORD_SIZE,
        p.records,
        p.games,
        p.next_game,
        eval_label(cfg)
    );
    for (k, v) in settings {
        s.push_str(&format!(",\n  \"{}\": {}", k, v));
    }
    s.push_str("\n}\n");
    {
        let mut f = File::create(&tmp)?;
        f.write_all(s.as_bytes())?;
        f.sync_all()?;
    }
    fs::rename(&tmp, path)
}

fn load_book(path: &str) -> Result<Vec<Position>, String> {
    let f = File::open(path).map_err(|e| format!("開始局面ファイル {} を開けません: {}", path, e))?;
    let mut out = Vec::new();
    for (i, line) in BufReader::new(f).lines().enumerate() {
        let line = line.map_err(|e| e.to_string())?;
        let line = line.trim();
        if line.is_empty() || line.starts_with('#') {
            continue;
        }
        let mut tokens: Vec<&str> = vec!["position"];
        if !(line.starts_with("startpos") || line.starts_with("sfen")) {
            tokens.push("sfen");
        }
        tokens.extend(line.split_whitespace());
        match parse_position_command(&tokens) {
            Ok(p) => out.push(p),
            Err(e) => eprintln!("info: 開始局面ファイル {} 行目を飛ばしました: {}", i + 1, e),
        }
    }
    if out.is_empty() {
        return Err("開始局面ファイルに使える局面がありません".into());
    }
    Ok(out)
}

/// 1局指して、記録した局面を返す。
fn play_game(cfg: &GenConfig, book: &[Position], searcher: &mut Searcher, game_idx: u64) -> Vec<Record> {
    let mut rng = Rng::new(cfg.seed.wrapping_mul(0x9E37_79B9_7F4A_7C15) ^ game_idx);
    searcher.new_game();
    let mut pos = if book.is_empty() { Position::startpos() } else { book[rng.below(book.len() as u64) as usize].clone() };
    for _ in 0..cfg.random_moves {
        let moves = pos.legal_moves(GenType::Search);
        if moves.is_empty() {
            break;
        }
        pos.do_move(moves[rng.below(moves.len() as u64) as usize]);
    }
    let limits = Limits { depth: Some(cfg.depth), nodes: cfg.nodes, ..Default::default() };
    let opts = SearchOptions { verbose: false, ..Default::default() };
    let mut recs: Vec<Record> = Vec::with_capacity(256);
    // 先手から見た勝敗：1 = 先手勝ち、0 = 引き分け、-1 = 後手勝ち
    let result_black: i8;
    loop {
        let stm_sign: i8 = if pos.side_to_move() == BLACK { 1 } else { -1 };
        if pos.game_ply() > cfg.max_ply {
            result_black = 0;
            break;
        }
        if pos.repetition_count() >= 4 {
            result_black = match pos.repetition(10000) {
                Repetition::Win => stm_sign,
                Repetition::Lose => -stm_sign,
                _ => 0,
            };
            break;
        }
        let r = searcher.go(&mut pos, &limits, &opts);
        if r.declare_win {
            result_black = stm_sign;
            break;
        }
        if r.resign {
            result_black = -stm_sign;
            break;
        }
        if r.score.abs() >= cfg.eval_limit {
            result_black = if r.score > 0 { stm_sign } else { -stm_sign };
            break;
        }
        if !pos.in_check() {
            recs.push(Record::from_position(&pos, Some(r.score), r.best));
        }
        pos.do_move(r.best);
    }
    for rec in recs.iter_mut() {
        rec.result = if rec.stm == 0 { result_black } else { -result_black };
    }
    recs
}

pub fn main(args: &[String]) -> i32 {
    let cfg = match parse_args(args) {
        Ok(c) => c,
        Err(e) => {
            eprintln!("{}", e);
            return if args.iter().any(|a| a == "--help" || a == "-h") { 0 } else { 2 };
        }
    };
    match run(&cfg) {
        Ok(()) => 0,
        Err(e) => {
            eprintln!("error: {}", e);
            1
        }
    }
}

pub fn run(cfg: &GenConfig) -> Result<(), String> {
    let net = match &cfg.eval {
        Some(p) => Some(Arc::new(Network::load(Path::new(p))?)),
        None => None,
    };
    let book = match &cfg.book {
        Some(p) => load_book(p)?,
        None => Vec::new(),
    };

    let book_crc = match &cfg.book {
        Some(p) => crc32(&fs::read(p).map_err(|e| format!("開始局面ファイル {} を読めません: {}", p, e))?),
        None => 0,
    };
    let settings = data_settings(cfg, net.as_ref().map_or(0, |n| n.checksum), book_crc);

    // 再開：進み具合ファイルを読み、局面ファイルをそこまでに切り詰める（書きかけの対局を捨てる）
    let ppath = progress_path(&cfg.out);
    let mut progress = Progress::default();
    if cfg.out.exists() {
        let saved = fs::read_to_string(&ppath).unwrap_or_default();
        match read_progress(&saved) {
            Some(p) => {
                let changed = changed_settings(&saved, cfg, &settings);
                if !changed.is_empty() {
                    return Err(format!(
                        "{} を作ったときと設定が違うので、再開しません（{}）。前と同じ設定にするか、別の名前で始めてください",
                        cfg.out.display(),
                        changed.join("、")
                    ));
                }
                progress = p;
                let f = OpenOptions::new().write(true).open(&cfg.out).map_err(|e| e.to_string())?;
                f.set_len(p.records * RECORD_SIZE as u64).map_err(|e| e.to_string())?;
                eprintln!("info: 続きから再開します（{} 局面・{} 局まで作成済み）", p.records, p.games);
            }
            None => {
                return Err(format!(
                    "{} はすでにありますが、進み具合ファイル {} がありません。別の名前にするか、消してから始めてください",
                    cfg.out.display(),
                    ppath.display()
                ))
            }
        }
    }
    if let Some(dir) = cfg.out.parent() {
        if !dir.as_os_str().is_empty() {
            fs::create_dir_all(dir).map_err(|e| e.to_string())?;
        }
    }
    let _ = fs::remove_file(stop_path(&cfg.out));
    if progress.records >= cfg.count {
        eprintln!("info: もう {} 局面あります", progress.records);
        return Ok(());
    }
    let file = OpenOptions::new().create(true).append(true).open(&cfg.out).map_err(|e| e.to_string())?;
    let shared = Arc::new(Mutex::new((file, progress)));
    let next_game = Arc::new(AtomicU64::new(progress.next_game));
    let done = Arc::new(AtomicBool::new(false));
    let start = Instant::now();
    let start_records = progress.records;

    let mut handles = Vec::new();
    for _t in 0..cfg.threads {
        let cfg = cfg.clone();
        let net = net.clone();
        let book = book.clone();
        let shared = shared.clone();
        let next_game = next_game.clone();
        let done = done.clone();
        let settings = settings.clone();
        let h = std::thread::Builder::new()
            .stack_size(crate::usi::SEARCH_STACK_SIZE)
            .spawn(move || -> Result<(), String> {
                let mut searcher = Searcher::new(cfg.hash_mb, Evaluator::new(net));
                let stop_file = stop_path(&cfg.out);
                while !done.load(Ordering::Relaxed) {
                    if stop_file.exists() {
                        done.store(true, Ordering::Relaxed);
                        break;
                    }
                    let idx = next_game.fetch_add(1, Ordering::Relaxed);
                    let recs = play_game(&cfg, &book, &mut searcher, idx);
                    let mut g = shared.lock().unwrap();
                    let (file, prog) = &mut *g;
                    let remain = cfg.count.saturating_sub(prog.records) as usize;
                    let take = recs.len().min(remain);
                    let mut buf = Vec::with_capacity(take * RECORD_SIZE);
                    for r in &recs[..take] {
                        buf.extend_from_slice(&r.to_bytes());
                    }
                    file.write_all(&buf).map_err(|e| e.to_string())?;
                    file.flush().map_err(|e| e.to_string())?;
                    prog.records += take as u64;
                    prog.games += 1;
                    prog.next_game = prog.next_game.max(idx + 1);
                    write_progress(&progress_path(&cfg.out), prog, &cfg, &settings).map_err(|e| e.to_string())?;
                    if prog.games % 10 == 0 || prog.records >= cfg.count {
                        let secs = start.elapsed().as_secs_f64().max(1e-3);
                        eprintln!(
                            "info: {} 局 / {} 局面（{:.1} 局面/秒）",
                            prog.games,
                            prog.records,
                            (prog.records - start_records) as f64 / secs
                        );
                    }
                    if prog.records >= cfg.count {
                        done.store(true, Ordering::Relaxed);
                    }
                }
                Ok(())
            })
            .map_err(|e| e.to_string())?;
        handles.push(h);
    }
    let mut err = None;
    for h in handles {
        match h.join() {
            Ok(Ok(())) => {}
            Ok(Err(e)) => err = Some(e),
            Err(_) => err = Some("スレッドが異常終了しました".into()),
        }
    }
    if let Some(e) = err {
        return Err(e);
    }
    let g = shared.lock().unwrap();
    eprintln!("info: 終了 {} 局 / {} 局面 → {}", g.1.games, g.1.records, cfg.out.display());
    Ok(())
}
