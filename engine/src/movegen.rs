//! 指し手の生成と合法性の判定。
//!
//! 2段階で作る。
//! 1. `generate`：ルール上「指せそうな手」（王手放置の確認なし）を作る。
//!    行き所のない駒・二歩はここで除く。
//! 2. `is_legal`：自玉が取られる手（王手放置・ピンされた駒の移動）と打ち歩詰めを除く。
//!
//! 分けるのは速さのため。探索では「指す直前に」合法か確かめれば、
//! αβで打ち切られて読まれなかった手の確認を省ける。

use std::mem::MaybeUninit;

use crate::position::Position;
use crate::tables::*;
use crate::types::*;

/// 1局面の指し手の最大数（将棋では 593 手が知られている最大）
pub const MAX_MOVES: usize = 600;

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum GenType {
    /// ルール上指せるすべての手（perft・USI の手の確認に使う）
    All,
    /// 探索用。成れるのに成らない歩・角・飛と、香の2段目への不成は省く。
    /// これらは成った方が必ず得なので（不成が良いのは打ち歩詰めがからむ極めてまれな場合だけ）、
    /// 読む手を減らした方が強くなる。やねうら王の通常の生成と同じ考え方。
    Search,
    /// 駒を取る手だけ（静止探索用）。成り・不成の扱いは Search と同じ。
    Captures,
}

#[derive(Clone, Copy, Default, Debug)]
pub struct ExtMove {
    pub mv: Move,
    pub score: i32,
}

/// 指し手の一覧。探索の各局面で作るので、ヒープを使わない固定長の配列にしている。
pub struct MoveList {
    buf: [MaybeUninit<ExtMove>; MAX_MOVES],
    len: usize,
}

impl Default for MoveList {
    fn default() -> Self {
        Self::new()
    }
}

impl MoveList {
    #[inline(always)]
    pub fn new() -> Self {
        MoveList { buf: [const { MaybeUninit::uninit() }; MAX_MOVES], len: 0 }
    }
    #[inline(always)]
    pub fn push(&mut self, mv: Move) {
        self.buf[self.len].write(ExtMove { mv, score: 0 });
        self.len += 1;
    }
    #[inline(always)]
    pub fn len(&self) -> usize {
        self.len
    }
    #[inline(always)]
    pub fn is_empty(&self) -> bool {
        self.len == 0
    }
    #[inline(always)]
    pub fn as_slice(&self) -> &[ExtMove] {
        // 0..len は push で必ず書き込み済み
        unsafe { std::slice::from_raw_parts(self.buf.as_ptr() as *const ExtMove, self.len) }
    }
    #[inline(always)]
    pub fn as_mut_slice(&mut self) -> &mut [ExtMove] {
        unsafe { std::slice::from_raw_parts_mut(self.buf.as_mut_ptr() as *mut ExtMove, self.len) }
    }
    #[inline(always)]
    pub fn get(&self, i: usize) -> Move {
        self.as_slice()[i].mv
    }
    pub fn iter(&self) -> impl Iterator<Item = Move> + '_ {
        self.as_slice().iter().map(|e| e.mv)
    }
}

impl Position {
    /// 指せそうな手を作る（王手放置の確認はしない）。
    pub fn generate(&self, list: &mut MoveList, gt: GenType) {
        self.generate_board(list, gt);
        if gt != GenType::Captures {
            self.generate_drops(list);
        }
    }

    /// 盤上の駒を動かす手だけ。
    pub fn generate_board(&self, list: &mut MoveList, gt: GenType) {
        let us = self.side;
        for from in 0..81 {
            let pc = self.board[from];
            if pc == EMPTY || color_of(pc) != us {
                continue;
            }
            let pt = type_of(pc);
            let mut m = STEP_MASK[pc as usize];
            while m != 0 {
                let v = pop_lsb16(&mut m);
                let to = NEIGHBOR[from][v];
                if to == SQ_NONE {
                    continue;
                }
                let to = to as usize;
                let t = self.board[to];
                if t != EMPTY && color_of(t) == us {
                    continue;
                }
                if gt == GenType::Captures && t == EMPTY {
                    continue;
                }
                add_board_move(list, from, to, pt, us, gt);
            }
            let mut sm = SLIDE_MASK[pc as usize];
            while sm != 0 {
                let d = pop_lsb8(&mut sm);
                let ray = &RAY[from][d];
                for i in 0..RAY_LEN[from][d] as usize {
                    let to = ray[i] as usize;
                    let t = self.board[to];
                    if t == EMPTY {
                        if gt != GenType::Captures {
                            add_board_move(list, from, to, pt, us, gt);
                        }
                        continue;
                    }
                    if color_of(t) != us {
                        add_board_move(list, from, to, pt, us, gt);
                    }
                    break;
                }
            }
        }
    }

    /// 王手になる駒打ちだけを作る（1手詰めの判定用）。
    /// 打った駒が玉に利く升は「玉から逆向きにたどった升」なので、全部の空き升を調べなくてよい。
    fn generate_check_drops(&self, list: &mut MoveList) {
        let us = self.side;
        let ksq = self.king_sq[opp(us)];
        for &pt in [PAWN, LANCE, KNIGHT, SILVER, GOLD, BISHOP, ROOK].iter() {
            if self.hand[us][pt as usize] == 0 {
                continue;
            }
            let pc = make_piece(us, pt);
            let mut seen: u128 = 0;
            let mut push = |to: usize, list: &mut MoveList| {
                if seen & (1u128 << to) != 0 || self.board[to] != EMPTY {
                    return;
                }
                seen |= 1u128 << to;
                let rr = relative_rank(us, to);
                let ok = match pt {
                    PAWN => rr != 0 && self.pawn_files[us] & (1 << file_of(to)) == 0,
                    LANCE => rr != 0,
                    KNIGHT => rr >= 2,
                    _ => true,
                };
                if ok {
                    list.push(Move::drop(pt, to));
                }
            };
            let mut m = STEP_MASK[pc as usize];
            while m != 0 {
                let v = pop_lsb16(&mut m);
                let s = NEIGHBOR[ksq][OPP_VEC[v]];
                if s != SQ_NONE {
                    push(s as usize, list);
                }
            }
            let mut sm = SLIDE_MASK[pc as usize];
            while sm != 0 {
                let d = pop_lsb8(&mut sm);
                let od = OPP_VEC[d];
                let ray = &RAY[ksq][od];
                for i in 0..RAY_LEN[ksq][od] as usize {
                    let s = ray[i] as usize;
                    if self.board[s] != EMPTY {
                        break;
                    }
                    push(s, list);
                }
            }
        }
    }

    /// 駒打ち。王手がかかっているときは、合い駒になる升（玉と飛び駒の間）にだけ打つ。
    fn generate_drops(&self, list: &mut MoveList) {
        let us = self.side;
        let h = &self.hand[us];
        let mut types = [0u8; 7];
        let mut nt = 0;
        for &pt in [PAWN, LANCE, KNIGHT, SILVER, GOLD, BISHOP, ROOK].iter() {
            if h[pt as usize] > 0 {
                types[nt] = pt;
                nt += 1;
            }
        }
        if nt == 0 {
            return;
        }
        let mut targets = [0u8; 81];
        let n_targets;
        if self.in_check() {
            n_targets = self.block_squares(&mut targets);
        } else {
            let mut n = 0;
            for sq in 0..81 {
                if self.board[sq] == EMPTY {
                    targets[n] = sq as u8;
                    n += 1;
                }
            }
            n_targets = n;
        }
        for &t in targets[..n_targets].iter() {
            let to = t as usize;
            let rr = relative_rank(us, to);
            for &pt in types[..nt].iter() {
                let ok = match pt {
                    PAWN => rr != 0 && self.pawn_files[us] & (1 << file_of(to)) == 0,
                    LANCE => rr != 0,
                    KNIGHT => rr >= 2,
                    _ => true,
                };
                if ok {
                    list.push(Move::drop(pt, to));
                }
            }
        }
    }

    /// 王手をかけている駒が飛び駒 1 枚だけのとき、合い駒を打てる升を返す。
    /// 王手が 2 枚（両王手）や、接して王手されているときは合い駒できないので 0 個。
    fn block_squares(&self, out: &mut [u8; 81]) -> usize {
        let us = self.side;
        let them = opp(us);
        let ksq = self.king_sq[us];
        let mut checkers = 0;
        let nb = &NEIGHBOR[ksq];
        for v in 0..12 {
            let s = nb[OPP_VEC[v]];
            if s == SQ_NONE {
                continue;
            }
            let pc = self.board[s as usize];
            if pc != EMPTY && color_of(pc) == them && STEP_MASK[pc as usize] & (1 << v) != 0 {
                checkers += 1;
            }
        }
        let mut n = 0;
        for d in 0..8 {
            let ray = &RAY[ksq][d];
            for i in 0..RAY_LEN[ksq][d] as usize {
                let pc = self.board[ray[i] as usize];
                if pc != EMPTY {
                    if color_of(pc) == them && SLIDE_MASK[pc as usize] & (1 << OPP_VEC[d]) != 0 {
                        checkers += 1;
                        for j in 0..i {
                            out[n] = ray[j];
                            n += 1;
                        }
                    }
                    break;
                }
            }
        }
        if checkers == 1 {
            n
        } else {
            0
        }
    }

    /// 手を盤の上で仮に動かして、自玉に利きがないか調べる（どんな手にも使える確実な方法）。
    fn is_legal_full(&mut self, m: Move) -> bool {
        let us = self.side;
        let them = opp(us);
        let to = m.to();
        if m.is_drop() {
            self.board[to] = make_piece(us, m.drop_type());
            let ok = !self.is_attacked(self.king_sq[us], them);
            self.board[to] = EMPTY;
            return ok;
        }
        let from = m.from();
        let pc = self.board[from];
        let cap = self.board[to];
        self.board[from] = EMPTY;
        self.board[to] = pc;
        let ksq = if type_of(pc) == KING { to } else { self.king_sq[us] };
        let ok = !self.is_attacked(ksq, them);
        self.board[to] = cap;
        self.board[from] = pc;
        ok
    }

    /// generate で作った手が本当に合法か（王手放置・打ち歩詰めを除く）。
    pub fn is_legal(&mut self, m: Move) -> bool {
        let us = self.side;
        if m.is_drop() {
            if self.in_check() && !self.is_legal_full(m) {
                return false;
            }
            if m.drop_type() == PAWN && self.is_pawn_drop_mate(m) {
                return false;
            }
            return true;
        }
        let from = m.from();
        // 玉が動く・王手されている・動く駒が玉と同じ線上にある（ピンの可能性）ときだけ詳しく調べる。
        // それ以外の手で自玉が取られることはない。
        if type_of(self.board[from]) == KING || self.in_check() || DIRECTION[self.king_sq[us]][from] != 255 {
            return self.is_legal_full(m);
        }
        true
    }

    /// 打ち歩詰めか。歩を打って王手になり、相手に合法手がなければ打ち歩詰め（反則）。
    fn is_pawn_drop_mate(&mut self, m: Move) -> bool {
        let us = self.side;
        let ksq = self.king_sq[opp(us)];
        if NEIGHBOR[m.to()][forward_vec(us)] as usize != ksq {
            return false; // 王手になっていない
        }
        self.do_move(m);
        let mate = !self.has_legal_move();
        self.undo_move(m);
        mate
    }

    /// 合法手が 1 つでもあるか。逃げられる可能性が高い玉の移動から調べる。
    pub fn has_legal_move(&mut self) -> bool {
        let us = self.side;
        let ksq = self.king_sq[us];
        for v in 0..8 {
            let to = NEIGHBOR[ksq][v];
            if to == SQ_NONE {
                continue;
            }
            let t = self.board[to as usize];
            if t != EMPTY && color_of(t) == us {
                continue;
            }
            if self.is_legal_full(Move::normal(ksq, to as usize, false)) {
                return true;
            }
        }
        let mut list = MoveList::new();
        self.generate(&mut list, GenType::All);
        for i in 0..list.len() {
            let m = list.get(i);
            if !m.is_drop() && m.from() == ksq {
                continue; // 玉の移動はもう調べた
            }
            if self.is_legal(m) {
                return true;
            }
        }
        false
    }

    /// 合法手の一覧。
    pub fn legal_moves(&mut self, gt: GenType) -> Vec<Move> {
        let mut list = MoveList::new();
        self.generate(&mut list, gt);
        let mut out = Vec::with_capacity(list.len());
        for i in 0..list.len() {
            let m = list.get(i);
            if self.is_legal(m) {
                out.push(m);
            }
        }
        out
    }

    /// USI 形式の手を読み、合法ならその手を返す。
    pub fn parse_usi_move(&mut self, s: &str) -> Option<Move> {
        let b = s.as_bytes();
        let cand = if b.len() == 4 && b[1] == b'*' {
            let pt = char_to_piece_type(b[0] as char)?;
            if pt == KING || !b[0].is_ascii_uppercase() {
                return None;
            }
            Move::drop(pt, usi_to_sq(&b[2..4])?)
        } else if b.len() == 4 || (b.len() == 5 && b[4] == b'+') {
            Move::normal(usi_to_sq(&b[0..2])?, usi_to_sq(&b[2..4])?, b.len() == 5)
        } else {
            return None;
        };
        let mut list = MoveList::new();
        self.generate(&mut list, GenType::All);
        if list.iter().any(|m| m == cand) && self.is_legal(cand) {
            Some(cand)
        } else {
            None
        }
    }

    /// 1手詰めの手を探す（王手がかかっていないときだけ）。
    pub fn mate_in_1(&mut self) -> Option<Move> {
        if self.in_check() {
            return None;
        }
        let mut list = MoveList::new();
        self.generate_board(&mut list, GenType::Search);
        let n_board = list.len();
        self.generate_check_drops(&mut list);
        for i in 0..list.len() {
            let m = list.get(i);
            if (i < n_board && !self.gives_check(m)) || !self.is_legal(m) {
                continue;
            }
            self.do_move(m);
            let escape = self.has_legal_move();
            self.undo_move(m);
            if !escape {
                return Some(m);
            }
        }
        None
    }

    /// perft：決めた深さまでの局面の数を数える（合法手生成の検査）。
    pub fn perft(&mut self, depth: u32) -> u64 {
        if depth == 0 {
            return 1;
        }
        let mut list = MoveList::new();
        self.generate(&mut list, GenType::All);
        let mut n = 0;
        for i in 0..list.len() {
            let m = list.get(i);
            if !self.is_legal(m) {
                continue;
            }
            if depth == 1 {
                n += 1;
            } else {
                self.do_move(m);
                n += self.perft(depth - 1);
                self.undo_move(m);
            }
        }
        n
    }
}

#[inline(always)]
fn add_board_move(list: &mut MoveList, from: Square, to: Square, pt: PieceType, us: Color, gt: GenType) {
    if can_promote_type(pt) && (in_promotion_zone(us, from) || in_promotion_zone(us, to)) {
        list.push(Move::normal(from, to, true));
        let rr = relative_rank(us, to);
        let must_promote = match pt {
            PAWN | LANCE => rr == 0,
            KNIGHT => rr <= 1,
            _ => false,
        };
        if must_promote {
            return;
        }
        if gt != GenType::All && (pt == PAWN || pt == BISHOP || pt == ROOK || (pt == LANCE && rr == 1)) {
            return;
        }
        list.push(Move::normal(from, to, false));
    } else {
        list.push(Move::normal(from, to, false));
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn perft_startpos() {
        // 平手の perft はよく知られた値（30, 900, 25470, 719731）
        let mut pos = Position::startpos();
        assert_eq!(pos.perft(1), 30);
        assert_eq!(pos.perft(2), 900);
        assert_eq!(pos.perft(3), 25470);
        assert_eq!(pos.perft(4), 719731);
    }

    #[test]
    fn do_undo_restores() {
        let mut pos = Position::startpos();
        let before = pos.sfen();
        let key = pos.key();
        for m in pos.legal_moves(GenType::All) {
            pos.do_move(m);
            assert_eq!(pos.key(), pos.compute_key(), "差分で更新したハッシュが一致しない: {}", m.to_usi());
            pos.undo_move(m);
            assert_eq!(pos.sfen(), before);
            assert_eq!(pos.key(), key);
        }
    }

    #[test]
    fn pawn_drop_mate_is_illegal() {
        // 後手玉 1一、先手は 1三 に歩を打てば詰むが打ち歩詰めで反則。2一・2二 は金で塞ぐ
        // 盤：1一 後手玉、2一 後手香（逃げ道なし）、2二 後手銀... の代わりに分かりやすい形を使う
        // 後手玉 1一、後手の歩 2一? ではなく：先手の金 2三 が 1二・2二 に利き、後手玉は 1一 で 2一 に駒あり
        let mut pos = Position::from_sfen("7nk/9/7G1/9/9/9/9/9/K8 b P 1").unwrap();
        // 1二 に歩を打つと王手。玉は 1二の歩を取れない（2三の金が利いている）、2二 は金の利き、2一 は自分の桂
        let m = pos.parse_usi_move("P*1b");
        assert!(m.is_none(), "打ち歩詰めが合法と判定された");
        // 歩以外（金があれば金打ちで詰む）は合法
        let mut pos2 = Position::from_sfen("7nk/9/7G1/9/9/9/9/9/K8 b G 1").unwrap();
        assert!(pos2.parse_usi_move("G*1b").is_some());
        assert!(pos2.mate_in_1().is_some());
    }

    #[test]
    fn perpetual_check_repetition() {
        use crate::position::Repetition;
        // 先手の飛車が王手をくり返し、後手玉が逃げる。同じ局面に戻ったら、王手をかけ続けた先手の負け
        let mut pos = Position::from_sfen("4k4/9/9/9/9/9/9/9/K4R3 b - 1").unwrap();
        let cycle = ["4i5i", "5a4a", "5i4i", "4a5a"];
        for u in cycle.iter() {
            let m = pos.parse_usi_move(u).unwrap();
            pos.do_move(m);
        }
        // 4 手で元の局面（先手番）に戻った。先手が王手をかけ続けたので、手番の先手から見て Lose
        assert_eq!(pos.repetition(32), Repetition::Lose);
        let m = pos.parse_usi_move("4i5i").unwrap();
        pos.do_move(m);
        // 後手番の局面も前にあった。後手から見ると相手（先手）の連続王手なので Win
        assert_eq!(pos.repetition(32), Repetition::Win);
        // 王手のない千日手は引き分け
        let mut p2 = Position::from_sfen("4k4/9/9/9/9/9/9/9/4K4 b - 1").unwrap();
        for u in ["5i4i", "5a4a", "4i5i", "4a5a"].iter() {
            let m = p2.parse_usi_move(u).unwrap();
            p2.do_move(m);
        }
        assert_eq!(p2.repetition(32), Repetition::Draw);
        assert_eq!(p2.repetition_count(), 2);
    }

    #[test]
    fn check_drops_match_gives_check() {
        // 王手になる駒打ちの生成が、全部の駒打ちを gives_check で選んだものと一致するか
        let mut rng = crate::rng::Rng::new(5);
        for _ in 0..200 {
            let mut pos = Position::startpos();
            for _ in 0..(rng.below(150) + 20) {
                let ms = pos.legal_moves(GenType::All);
                if ms.is_empty() {
                    break;
                }
                pos.do_move(ms[rng.below(ms.len() as u64) as usize]);
            }
            if pos.in_check() {
                continue;
            }
            let mut all = MoveList::new();
            pos.generate(&mut all, GenType::All);
            let mut a: Vec<u16> = all.iter().filter(|m| m.is_drop() && pos.gives_check(*m)).map(|m| m.0).collect();
            let mut cd = MoveList::new();
            pos.generate_check_drops(&mut cd);
            let mut b: Vec<u16> = cd.iter().map(|m| m.0).collect();
            a.sort();
            b.sort();
            assert_eq!(a, b, "{}", pos.sfen());
        }
    }

    #[test]
    fn nifu_and_dead_pieces() {
        let mut pos = Position::from_sfen("4k4/9/9/9/9/9/4P4/9/4K4 b P 1").unwrap();
        // 5筋には歩があるので二歩
        assert!(pos.parse_usi_move("P*5c").is_none());
        // 1段目には打てない
        assert!(pos.parse_usi_move("P*1a").is_none());
        assert!(pos.parse_usi_move("P*1b").is_some());
    }

    #[test]
    fn rejects_broken_sfen() {
        assert!(Position::from_sfen("garbage").is_err());
        assert!(Position::from_sfen("9/9/9/9/9/9/9/9/9 b - 1").is_err()); // 玉がない
        assert!(Position::from_sfen("4k4/9/9/9/9/9/9/9/4K4 b 19P 1").is_err()); // 歩が多すぎる
        assert!(Position::from_sfen("4k4/4R4/9/9/9/9/9/9/4K4 b - 1").is_err()); // 手番でない後手に王手
    }

    #[test]
    fn nyugyoku_declaration() {
        // 先手玉が敵陣、敵陣に大駒2枚＋小駒8枚（=18点）、持ち駒で 10 点以上
        let pos = Position::from_sfen("K+R+BGGSS2/LLPPPP3/NN7/9/9/9/9/9/4k4 b RBP 1").unwrap();
        // 敵陣の駒：竜 馬 金 金 銀 銀 香 香 歩×4 桂 桂 = 14 枚、点数 5+5+12 = 22、持ち駒 5+5+1 = 11 → 33
        assert!(pos.can_declare_win());
        // 持ち駒がなければ 22 点で足りない
        let pos2 = Position::from_sfen("K+R+BGGSS2/LLPPPP3/NN7/9/9/9/9/9/4k4 b - 1").unwrap();
        assert!(!pos2.can_declare_win());
    }
}
