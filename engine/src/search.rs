//! 探索：αβ探索（ネガマックス法）＋反復深化。
//!
//! 「必須」の工夫：αβ・反復深化・置換表・静止探索・手の並べ替え・千日手・1手詰め・入玉宣言・時間管理。
//! 「推奨」の工夫：PVS・王手延長・ヌルムーブ枝刈り・LMR・Futility 枝刈り。
//! 枝刈りの数字（マージンなど）は Stockfish 系の典型的な値から始めた仮の値で、
//! 対局で強さを測りながら調整していく前提。

use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::time::Instant;

use crate::eval::Evaluator;
use crate::material::*;
use crate::movegen::*;
use crate::position::{Position, Repetition};
use crate::timeman::{self, Limits};
use crate::tt::{Bound, TranspositionTable};
use crate::types::*;

#[derive(Clone, Debug)]
pub struct RootMove {
    pub mv: Move,
    pub score: Value,
    pub prev_score: Value,
    pub pv: Vec<Move>,
    pub sel_depth: usize,
}

#[derive(Clone, Debug, Default)]
pub struct SearchResult {
    pub best: Move,
    pub ponder: Option<Move>,
    pub score: Value,
    pub depth: i32,
    pub nodes: u64,
    pub pv: Vec<Move>,
    /// 入玉宣言で勝ち（USI では bestmove win）
    pub declare_win: bool,
    /// 合法手がない（bestmove resign）
    pub resign: bool,
}

#[derive(Clone, Debug)]
pub struct SearchOptions {
    pub multipv: usize,
    pub network_delay: u64,
    /// info を標準出力に出すか（教師データ作りでは出さない）
    pub verbose: bool,
    /// 中間ノードで 1手詰めを調べるか
    pub mate1_in_search: bool,
}

impl Default for SearchOptions {
    fn default() -> Self {
        SearchOptions { multipv: 1, network_delay: 100, verbose: true, mate1_in_search: true }
    }
}

const HISTORY_MAX: i32 = 16384;

pub struct Searcher {
    pub tt: TranspositionTable,
    pub eval: Evaluator,
    pub stop: Arc<AtomicBool>,
    nodes: u64,
    node_limit: u64,
    sel_depth: usize,
    start: Instant,
    use_time: bool,
    opt_time: u64,
    max_time: u64,
    stopped: bool,
    root_depth: i32,
    pv_idx: usize,
    root_moves: Vec<RootMove>,
    killers: Vec<[Move; 2]>,
    /// [駒打ちか][駒][移動先]
    history: Vec<[[i32; 81]; 32]>,
    pv_table: Vec<[Move; MAX_PLY + 1]>,
    pv_len: [usize; MAX_PLY + 1],
    lmr: [[u8; 64]; 64],
    opts: SearchOptions,
}

/// 評価値を USI の score 表記にする（cp か mate）
pub fn score_to_usi(v: Value) -> String {
    if v >= VALUE_MATE_IN_MAX_PLY {
        format!("mate {}", VALUE_MATE - v)
    } else if v <= VALUE_MATED_IN_MAX_PLY {
        format!("mate -{}", VALUE_MATE + v)
    } else {
        format!("cp {}", v)
    }
}

impl Searcher {
    pub fn new(hash_mb: usize, eval: Evaluator) -> Searcher {
        let mut lmr = [[0u8; 64]; 64];
        for (d, row) in lmr.iter_mut().enumerate().skip(1) {
            for (m, r) in row.iter_mut().enumerate().skip(1) {
                // 深く、後ろの手ほど浅く読む。対数を掛け合わせる形は Stockfish 由来
                *r = (0.5 + (d as f64).ln() * (m as f64).ln() / 2.2) as u8;
            }
        }
        Searcher {
            tt: TranspositionTable::new(hash_mb),
            eval,
            stop: Arc::new(AtomicBool::new(false)),
            nodes: 0,
            node_limit: u64::MAX,
            sel_depth: 0,
            start: Instant::now(),
            use_time: false,
            opt_time: 0,
            max_time: 0,
            stopped: false,
            root_depth: 0,
            pv_idx: 0,
            root_moves: Vec::new(),
            killers: vec![[Move::NONE; 2]; MAX_PLY + 2],
            history: vec![[[0; 81]; 32]; 2],
            pv_table: vec![[Move::NONE; MAX_PLY + 1]; MAX_PLY + 1],
            pv_len: [0; MAX_PLY + 1],
            lmr,
            opts: SearchOptions::default(),
        }
    }

    /// 新しい対局：置換表と手の並べ替えの記憶を消す（結果を再現できるようにする）
    pub fn new_game(&mut self) {
        self.tt.clear();
        for h in self.history.iter_mut() {
            *h = [[0; 81]; 32];
        }
        for k in self.killers.iter_mut() {
            *k = [Move::NONE; 2];
        }
    }

    pub fn nodes(&self) -> u64 {
        self.nodes
    }

    fn elapsed_ms(&self) -> u64 {
        self.start.elapsed().as_millis() as u64
    }

    #[inline(always)]
    fn check_limits(&mut self) {
        if self.nodes >= self.node_limit {
            self.stopped = true;
            return;
        }
        if self.nodes & 1023 == 0 {
            if self.stop.load(Ordering::Relaxed) {
                self.stopped = true;
            } else if self.use_time && self.elapsed_ms() >= self.max_time {
                self.stopped = true;
            }
        }
    }

    /// 局面 pos で探索して、最善手を返す。pos は探索後に元に戻っている。
    pub fn go(&mut self, pos: &mut Position, limits: &Limits, opts: &SearchOptions) -> SearchResult {
        self.start = Instant::now();
        self.opts = opts.clone();
        self.nodes = 0;
        self.stopped = false;
        self.node_limit = limits.nodes.unwrap_or(u64::MAX).max(1);
        self.use_time = limits.uses_time();
        let (opt, max) = timeman::allocate(limits, pos.side_to_move(), pos.game_ply(), opts.network_delay);
        self.opt_time = opt;
        self.max_time = max;
        self.tt.new_search();
        self.eval.reset();
        for k in self.killers.iter_mut() {
            *k = [Move::NONE; 2];
        }

        let mut result = SearchResult::default();
        if pos.can_declare_win() {
            result.declare_win = true;
            result.score = VALUE_MATE;
            return result;
        }
        let moves = pos.legal_moves(GenType::Search);
        if moves.is_empty() {
            result.resign = true;
            result.score = -VALUE_MATE;
            return result;
        }
        self.root_moves = moves
            .iter()
            .map(|&mv| RootMove { mv, score: -VALUE_INFINITE, prev_score: -VALUE_INFINITE, pv: vec![mv], sel_depth: 0 })
            .collect();
        // 最初の並びは置換表の手と駒取りを前にしておく
        if let Some(e) = self.tt.probe(pos.key()) {
            if let Some(i) = self.root_moves.iter().position(|r| r.mv == e.mv()) {
                self.root_moves.swap(0, i);
            }
        }

        let multipv = opts.multipv.clamp(1, self.root_moves.len());
        let max_depth = limits.depth.unwrap_or(MAX_PLY as i32 - 4).clamp(1, MAX_PLY as i32 - 4);
        // 指せる手が 1 つしかなく時間で動くときは、深く読まずにすぐ返す
        let single_reply = self.root_moves.len() == 1 && self.use_time && limits.depth.is_none() && !limits.infinite;
        let mut completed_depth = 0;

        for depth in 1..=max_depth {
            self.root_depth = depth;
            for rm in self.root_moves.iter_mut() {
                rm.prev_score = rm.score;
                rm.score = -VALUE_INFINITE;
            }
            for pv_idx in 0..multipv {
                self.pv_idx = pv_idx;
                self.sel_depth = 0;
                self.search_root(pos, depth);
                // 良い順に並べ替える（読み切れなかった手は -∞ のまま後ろへ。安定ソートなので順位は崩れない）
                self.root_moves[pv_idx..].sort_by(|a, b| b.score.cmp(&a.score));
                if self.stopped {
                    break;
                }
            }
            if self.stopped {
                break;
            }
            if opts.verbose {
                self.print_info(depth, multipv, multipv - 1);
            }
            completed_depth = depth;
            if single_reply && depth >= 4 {
                break;
            }
            let best = self.root_moves[0].score;
            // 詰みを読み切ったら、それ以上深く読む意味がない
            if best.abs() >= VALUE_MATE_IN_MAX_PLY && depth >= 2 * (VALUE_MATE - best.abs()) + 2 && limits.depth.is_none() && !limits.infinite {
                break;
            }
            // 次の段を読み切れそうにないなら始めない
            if self.use_time && self.elapsed_ms() as f64 > self.opt_time as f64 * 0.55 {
                break;
            }
        }
        // infinite のときは stop が来るまで bestmove を返さない（USI の決まり）
        if limits.infinite {
            while !self.stop.load(Ordering::Relaxed) {
                std::thread::sleep(std::time::Duration::from_millis(1));
            }
        }

        let best = &self.root_moves[0];
        result.best = best.mv;
        result.score = if best.score == -VALUE_INFINITE { best.prev_score } else { best.score };
        result.pv = best.pv.clone();
        result.ponder = best.pv.get(1).copied();
        result.depth = completed_depth;
        result.nodes = self.nodes;
        if opts.verbose && (completed_depth == 0 || self.stopped) {
            // 途中で止めたときも、最後に分かっている読み筋を伝える
            self.print_info(completed_depth.max(1), multipv, 0);
        }
        result
    }

    fn print_info(&self, depth: i32, multipv: usize, upto: usize) {
        let t = self.elapsed_ms();
        let nps = if t > 0 { self.nodes * 1000 / t } else { 0 };
        for i in 0..=upto {
            let rm = &self.root_moves[i];
            let v = if rm.score == -VALUE_INFINITE { rm.prev_score } else { rm.score };
            if v == -VALUE_INFINITE {
                continue;
            }
            let pv: Vec<String> = rm.pv.iter().map(|m| m.to_usi()).collect();
            let mpv = if multipv > 1 { format!(" multipv {}", i + 1) } else { String::new() };
            println!(
                "info depth {} seldepth {}{} score {} nodes {} nps {} time {} hashfull {} pv {}",
                depth.max(1),
                rm.sel_depth.max(depth.max(1) as usize),
                mpv,
                score_to_usi(v),
                self.nodes,
                nps,
                t,
                self.tt.hashfull(),
                pv.join(" ")
            );
        }
    }

    fn search_root(&mut self, pos: &mut Position, depth: i32) {
        let mut alpha = -VALUE_INFINITE;
        let beta = VALUE_INFINITE;
        for i in self.pv_idx..self.root_moves.len() {
            let m = self.root_moves[i].mv;
            let gives_check = pos.gives_check(m);
            pos.do_move(m);
            let new_depth = depth - 1 + gives_check as i32;
            let mut v;
            if i == self.pv_idx {
                v = -self.search(pos, -beta, -alpha, new_depth, 1, true);
            } else {
                v = -self.search(pos, -alpha - 1, -alpha, new_depth, 1, false);
                if v > alpha && !self.stopped {
                    v = -self.search(pos, -beta, -alpha, new_depth, 1, true);
                }
            }
            pos.undo_move(m);
            if self.stopped {
                return;
            }
            let rm = &mut self.root_moves[i];
            if i == self.pv_idx || v > alpha {
                rm.score = v;
                rm.sel_depth = self.sel_depth;
                rm.pv.clear();
                rm.pv.push(m);
                for k in 1..self.pv_len[1] {
                    rm.pv.push(self.pv_table[1][k]);
                }
                if v > alpha {
                    alpha = v;
                }
            }
        }
    }

    /// 手に並べ替え用の点数をつける
    fn score_moves(&self, pos: &Position, list: &mut MoveList, tt_move: Move, ply: usize) {
        let killers = self.killers[ply];
        for e in list.as_mut_slice().iter_mut() {
            let m = e.mv;
            e.score = if m == tt_move {
                10_000_000
            } else if pos.is_capture(m) {
                let victim = type_of(pos.piece_on(m.to()));
                let attacker = type_of(pos.piece_on(m.from()));
                // MVV-LVA：価値の高い駒を、安い駒で取る手を先に
                let mvv = CAPTURE_VALUE[victim as usize] * 8 - PIECE_VALUE[attacker as usize] / 16;
                // 取る駒が取られる駒より高ければ、取り返されても損はしないので SEE を計算しない
                if CAPTURE_VALUE[victim as usize] >= CAPTURE_VALUE[attacker as usize] || pos.see(m) >= 0 {
                    2_000_000 + mvv
                } else {
                    -1_000_000 + mvv
                }
            } else if m.is_promote() {
                1_500_000 + PROMOTE_GAIN[type_of(pos.piece_on(m.from())) as usize]
            } else if m == killers[0] {
                1_000_002
            } else if m == killers[1] {
                1_000_001
            } else {
                self.history_of(pos, m)
            };
        }
    }

    #[inline(always)]
    fn history_of(&self, pos: &Position, m: Move) -> i32 {
        self.history[m.is_drop() as usize][pos.moved_piece(m) as usize][m.to()]
    }

    fn update_history(&mut self, pos: &Position, m: Move, bonus: i32) {
        let h = &mut self.history[m.is_drop() as usize][pos.moved_piece(m) as usize][m.to()];
        *h += bonus - *h * bonus.abs() / HISTORY_MAX;
    }

    /// i 番目以降でいちばん点数の高い手を i 番目に持ってくる（全部並べ替えるより速い）。
    /// ただし将棋は駒打ちで手が 100 を超えることが多く、毎回探すと手の数の 2 乗かかる。
    /// そこで最初の数手だけこの方法で選び、残りは 1 回で並べ替える（PICK_SORT_AT 番目で）。
    #[inline(always)]
    fn pick_best(list: &mut MoveList, i: usize) -> ExtMove {
        const PICK_SORT_AT: usize = 6;
        let s = list.as_mut_slice();
        if i > PICK_SORT_AT {
            return s[i];
        }
        if i == PICK_SORT_AT {
            s[i..].sort_unstable_by(|a, b| b.score.cmp(&a.score));
            return s[i];
        }
        let mut best = i;
        for j in i + 1..s.len() {
            if s[j].score > s[best].score {
                best = j;
            }
        }
        s.swap(i, best);
        s[i]
    }

    fn search(&mut self, pos: &mut Position, mut alpha: Value, mut beta: Value, depth: i32, ply: usize, pv_node: bool) -> Value {
        if pv_node {
            self.pv_len[ply] = ply;
        }
        if depth <= 0 {
            return self.qsearch(pos, alpha, beta, ply, 0, pv_node);
        }
        self.nodes += 1;
        self.check_limits();
        if self.stopped {
            return VALUE_ZERO;
        }
        if ply > self.sel_depth {
            self.sel_depth = ply;
        }
        let in_check = pos.in_check();
        if ply >= MAX_PLY - 2 {
            return if in_check { VALUE_DRAW } else { self.eval.evaluate(pos) };
        }

        // 千日手（探索中は 1 回のくり返しで判定）
        match pos.repetition(32) {
            Repetition::Draw => return VALUE_DRAW,
            Repetition::Win => return mate_in(ply),
            Repetition::Lose => return mated_in(ply),
            Repetition::None => {}
        }
        // 入玉宣言できる局面は勝ち
        if pos.can_declare_win() {
            return mate_in(ply);
        }
        // 詰みまでの距離で枝を刈る：これより早く詰ます／詰まされる値はもう出ない
        alpha = alpha.max(mated_in(ply));
        beta = beta.min(mate_in(ply + 1));
        if alpha >= beta {
            return alpha;
        }

        let key = pos.key();
        let tte = self.tt.probe(key);
        let tt_move = tte.map(|e| e.mv()).unwrap_or(Move::NONE);
        if !pv_node {
            if let Some(e) = tte {
                if e.depth() >= depth {
                    let v = e.value(ply);
                    let ok = match e.bound() {
                        Bound::Exact => true,
                        Bound::Lower => v >= beta,
                        Bound::Upper => v <= alpha,
                        Bound::None => false,
                    };
                    if ok {
                        return v;
                    }
                }
            }
        }

        // 置換表に静的評価が残っていれば、評価関数を呼ばずに使う
        let static_eval = if in_check {
            -VALUE_INFINITE
        } else if let Some(e) = tte.filter(|e| e.eval().abs() < VALUE_EVAL_MAX) {
            e.eval()
        } else {
            self.eval.evaluate(pos)
        };

        // 1手詰め：あればそれ以上読まない
        if !in_check && self.opts.mate1_in_search {
            if let Some(m) = pos.mate_in_1() {
                let v = mate_in(ply + 1);
                self.tt.store(key, v, Bound::Exact, depth.max(1) + 6, m, static_eval, ply);
                if pv_node {
                    self.pv_table[ply][ply] = m;
                    self.pv_len[ply] = ply + 1;
                }
                return v;
            }
        }

        if !in_check && !pv_node {
            // 静的評価がβを大きく上回っていれば、読まなくても β を超える（Reverse futility）
            if depth <= 6 && static_eval - 120 * depth >= beta && static_eval < VALUE_MATE_IN_MAX_PLY {
                return static_eval;
            }
            // ヌルムーブ枝刈り：パスしてもβを超えるなら、この局面は深く読まない。
            // 将棋は持ち駒があるので「パスした方が得」（ツークツワンク）がまずなく、安全に使える。
            if depth >= 2 && static_eval >= beta && pos.last_move() != Move::NULL && beta > VALUE_MATED_IN_MAX_PLY {
                let r = 3 + depth / 4 + ((static_eval - beta) / 200).min(3);
                pos.do_null_move();
                let v = -self.search(pos, -beta, -beta + 1, depth - r, ply + 1, false);
                pos.undo_null_move();
                if self.stopped {
                    return VALUE_ZERO;
                }
                if v >= beta {
                    return if v >= VALUE_MATE_IN_MAX_PLY { beta } else { v };
                }
            }
        }

        let mut list = MoveList::new();
        pos.generate(&mut list, GenType::Search);
        self.score_moves(pos, &mut list, tt_move, ply);

        let mut best = -VALUE_INFINITE;
        let mut best_move = Move::NONE;
        let mut legal = 0usize;
        let mut quiets = [Move::NONE; 64];
        let mut n_quiets = 0;

        for i in 0..list.len() {
            let m = Self::pick_best(&mut list, i).mv;
            if !pos.is_legal(m) {
                continue;
            }
            legal += 1;
            let capture = pos.is_capture(m);
            let quiet = !capture && !m.is_promote();
            let gives_check = pos.gives_check(m);

            // 浅い所での枝刈り（王手・駒取りは刈らない。少なくとも 1 手は読んでから）
            if !pv_node && !in_check && best > VALUE_MATED_IN_MAX_PLY && !gives_check {
                if quiet {
                    // 後ろの方の静かな手は読まない（Late move pruning）
                    if depth <= 4 && legal > (3 + depth * depth * 2) as usize {
                        continue;
                    }
                    // どうやっても α に届かない静かな手は読まない（Futility 枝刈り）
                    if depth <= 4 && static_eval + 100 + 120 * depth <= alpha {
                        continue;
                    }
                } else if capture && depth <= 3 && pos.see(m) < -100 * depth {
                    continue; // 大損の駒取り
                }
            }

            // 王手延長：王手をかける手は 1 手深く読む（読みが長くなりすぎないよう、深さに比例した上限つき）
            let ext = (gives_check && ply < 2 * self.root_depth as usize) as i32;
            let new_depth = depth - 1 + ext;

            pos.do_move(m);
            let mut v;
            if legal == 1 {
                v = -self.search(pos, -beta, -alpha, new_depth, ply + 1, pv_node);
            } else {
                // LMR：並べ替えで後ろの手は浅く読み、良さそうなら読み直す
                let mut r = 0;
                if depth >= 3 && legal > 3 && quiet && !in_check && !gives_check {
                    r = self.lmr[(depth as usize).min(63)][legal.min(63)] as i32;
                    if pv_node {
                        r -= 1;
                    }
                    if m == self.killers[ply][0] || m == self.killers[ply][1] {
                        r -= 1;
                    }
                    r = r.clamp(0, (new_depth - 1).max(0));
                }
                // PVS：まず「α より良いか」だけを幅ゼロの窓で調べる
                v = -self.search(pos, -alpha - 1, -alpha, new_depth - r, ply + 1, false);
                if v > alpha && r > 0 {
                    v = -self.search(pos, -alpha - 1, -alpha, new_depth, ply + 1, false);
                }
                if v > alpha && v < beta && pv_node {
                    v = -self.search(pos, -beta, -alpha, new_depth, ply + 1, true);
                }
            }
            pos.undo_move(m);
            if self.stopped {
                return VALUE_ZERO;
            }

            if v > best {
                best = v;
                if v > alpha {
                    best_move = m;
                    if pv_node {
                        self.pv_table[ply][ply] = m;
                        let len = self.pv_len[ply + 1].max(ply + 1);
                        for k in ply + 1..len {
                            self.pv_table[ply][k] = self.pv_table[ply + 1][k];
                        }
                        self.pv_len[ply] = len;
                    }
                    if v >= beta {
                        if quiet {
                            let bonus = (depth * depth).min(400) * 16;
                            if self.killers[ply][0] != m {
                                self.killers[ply][1] = self.killers[ply][0];
                                self.killers[ply][0] = m;
                            }
                            self.update_history(pos, m, bonus);
                            for &q in quiets[..n_quiets].iter() {
                                self.update_history(pos, q, -bonus);
                            }
                        }
                        break;
                    }
                    alpha = v;
                }
            }
            if quiet && n_quiets < quiets.len() {
                quiets[n_quiets] = m;
                n_quiets += 1;
            }
        }

        if legal == 0 {
            // 将棋では指す手がなければ負け（詰み）
            return mated_in(ply);
        }

        let bound = if best >= beta {
            Bound::Lower
        } else if pv_node && best_move.is_some() {
            Bound::Exact
        } else {
            Bound::Upper
        };
        self.tt.store(key, best, bound, depth, best_move, static_eval, ply);
        best
    }

    /// 静止探索：駒の取り合いが落ち着くまで、駒を取る手だけを読む。
    fn qsearch(&mut self, pos: &mut Position, mut alpha: Value, beta: Value, ply: usize, qply: usize, pv_node: bool) -> Value {
        if pv_node {
            self.pv_len[ply] = ply;
        }
        self.nodes += 1;
        self.check_limits();
        if self.stopped {
            return VALUE_ZERO;
        }
        if ply > self.sel_depth {
            self.sel_depth = ply;
        }
        let in_check = pos.in_check();
        if ply >= MAX_PLY - 2 || qply >= 16 {
            return if in_check { VALUE_DRAW } else { self.eval.evaluate(pos) };
        }

        let mut best;
        if in_check {
            best = -VALUE_INFINITE;
        } else {
            // 何もしない（取り合いをしない）ときの評価。これより悪くなる取り合いはしない
            let stand_pat = self.eval.evaluate(pos);
            if stand_pat >= beta {
                return stand_pat;
            }
            if stand_pat > alpha {
                alpha = stand_pat;
            }
            best = stand_pat;
        }

        let mut list = MoveList::new();
        // 王手されているときは、詰みを見落とさないように逃げる手をすべて読む
        pos.generate(&mut list, if in_check { GenType::Search } else { GenType::Captures });
        self.score_moves(pos, &mut list, Move::NONE, ply.min(MAX_PLY));
        let mut legal = 0;
        for i in 0..list.len() {
            let em = Self::pick_best(&mut list, i);
            let m = em.mv;
            if !in_check {
                // 取っても α に届かない駒取りは読まない（Delta 枝刈り）
                let victim = type_of(pos.piece_on(m.to()));
                let gain = CAPTURE_VALUE[victim as usize] + if m.is_promote() { PROMOTE_GAIN[type_of(pos.piece_on(m.from())) as usize] } else { 0 };
                if best + gain + 200 < alpha {
                    continue;
                }
                // 損な駒取り（SEE < 0）は読まない。並べ替えの点数を付けるときに SEE を計算済みで、
                // 損な駒取りの点数は負にしてある
                if em.score < 0 {
                    continue;
                }
            }
            if !pos.is_legal(m) {
                continue;
            }
            legal += 1;
            pos.do_move(m);
            let v = -self.qsearch(pos, -beta, -alpha, ply + 1, qply + 1, pv_node);
            pos.undo_move(m);
            if self.stopped {
                return VALUE_ZERO;
            }
            if v > best {
                best = v;
                if v > alpha {
                    if pv_node {
                        self.pv_table[ply][ply] = m;
                        let len = self.pv_len[ply + 1].max(ply + 1);
                        for k in ply + 1..len {
                            self.pv_table[ply][k] = self.pv_table[ply + 1][k];
                        }
                        self.pv_len[ply] = len;
                    }
                    if v >= beta {
                        break;
                    }
                    alpha = v;
                }
            }
        }
        if in_check && legal == 0 {
            return mated_in(ply);
        }
        best
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn quiet_opts() -> SearchOptions {
        SearchOptions { verbose: false, ..Default::default() }
    }

    #[test]
    fn finds_mate_in_1() {
        let mut pos = Position::from_sfen("7nk/9/7G1/9/9/9/9/9/K8 b G 1").unwrap();
        let mut s = Searcher::new(16, Evaluator::Material);
        let r = s.go(&mut pos, &Limits { depth: Some(3), ..Default::default() }, &quiet_opts());
        assert_eq!(r.score, mate_in(1));
        assert_eq!(r.best.to_usi(), "G*1b");
    }

    #[test]
    fn deterministic_with_node_limit() {
        let mut a = Searcher::new(16, Evaluator::Material);
        let mut b = Searcher::new(16, Evaluator::Material);
        let l = Limits { nodes: Some(20000), ..Default::default() };
        let mut p1 = Position::startpos();
        let mut p2 = Position::startpos();
        let r1 = a.go(&mut p1, &l, &quiet_opts());
        let r2 = b.go(&mut p2, &l, &quiet_opts());
        assert_eq!(r1.best, r2.best);
        assert_eq!(r1.nodes, r2.nodes);
        assert_eq!(p1.sfen(), Position::startpos().sfen());
    }

    #[test]
    fn takes_free_rook() {
        // 後手の飛車がタダで取れる
        let mut pos = Position::from_sfen("4k4/9/9/9/4r4/9/9/4R4/4K4 b - 1").unwrap();
        let mut s = Searcher::new(16, Evaluator::Material);
        let r = s.go(&mut pos, &Limits { depth: Some(4), ..Default::default() }, &quiet_opts());
        assert_eq!(r.best.to_usi(), "5h5e");
    }

    #[test]
    fn resign_and_declare() {
        // 後手玉が詰んでいる局面（後手番）：合法手なし → resign
        let mut mated = Position::from_sfen("7Gk/7G1/9/9/9/9/9/9/K8 w - 1").unwrap();
        let mut s = Searcher::new(16, Evaluator::Material);
        let r = s.go(&mut mated, &Limits { depth: Some(2), ..Default::default() }, &quiet_opts());
        assert!(r.resign);
        let mut nyu = Position::from_sfen("K+R+BGGSS2/LLPPPP3/NN7/9/9/9/9/9/4k4 b RBP 1").unwrap();
        let r = s.go(&mut nyu, &Limits { depth: Some(2), ..Default::default() }, &quiet_opts());
        assert!(r.declare_win);
    }
}
