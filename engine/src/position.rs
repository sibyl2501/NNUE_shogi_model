//! 局面：盤・持ち駒・手番と、1手指す／戻す処理。
//!
//! 1手ごとに `StateInfo`（その局面でしか分からない情報）を積み上げ、戻すときに取り出す。
//! - 局面のハッシュ（千日手の判定と置換表）
//! - 取った駒（戻すときに盤へ返す）
//! - 王手がかかっているか・連続王手の回数（連続王手の千日手の判定）
//! - NNUE の差分計算に使う「変わった特徴量」（DirtyPiece）
//! 局面をまるごと複製せずに「指して・戻す」で探索するのは、複製より速いため。

use crate::bona::*;
use crate::material::*;
use crate::tables::*;
use crate::types::*;
use crate::zobrist::ZOBRIST;

pub const SFEN_HIRATE: &str = "lnsgkgsnl/1r5b1/ppppppppp/9/9/9/PPPPPPPPP/1B5R1/LNSGKGSNL b - 1";

/// 1手で変わった特徴量（先手から見た BonaPiece）。NNUE の差分計算に使う。
/// 1手で変わるのは最大で「消える 2 個・増える 2 個」（動いた駒と取られた駒）。
#[derive(Clone, Copy, Default, Debug)]
pub struct DirtyPiece {
    pub n_removed: u8,
    pub n_added: u8,
    pub removed: [BonaPiece; 2],
    pub added: [BonaPiece; 2],
    /// 玉が動いたか（その手番の視点の特徴量はすべて変わるので、計算し直す）
    pub king_moved: [bool; 2],
}

impl DirtyPiece {
    #[inline(always)]
    fn remove(&mut self, bp: BonaPiece) {
        self.removed[self.n_removed as usize] = bp;
        self.n_removed += 1;
    }
    #[inline(always)]
    fn add(&mut self, bp: BonaPiece) {
        self.added[self.n_added as usize] = bp;
        self.n_added += 1;
    }
}

#[derive(Clone, Copy, Debug)]
pub struct StateInfo {
    pub key: u64,
    /// 先手から見た駒の点数の合計（盤上＋持ち駒）
    pub material: Value,
    /// この局面になった手で取られた駒
    pub captured: Piece,
    /// この局面になった手
    pub mv: Move,
    /// 手番側に王手がかかっているか
    pub in_check: bool,
    /// [手番] がここまで続けて王手をかけた回数（連続王手の千日手の判定に使う）
    pub cont_check: [u16; 2],
    /// 最後のヌルムーブからの手数（千日手をさかのぼって調べる上限）
    pub plies_from_null: u16,
    pub dirty: DirtyPiece,
    /// 局面ごとに違う番号（NNUE のアキュムレーターが「どの局面のために計算したか」を見分ける）
    pub serial: u64,
}

/// 千日手の判定結果（手番側から見て）。
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum Repetition {
    None,
    Draw,
    /// 相手が連続王手で同じ局面にした → 相手の反則負け
    Win,
    /// 自分が連続王手で同じ局面にした → 自分の反則負け
    Lose,
}

#[derive(Clone)]
pub struct Position {
    pub(crate) board: [Piece; 81],
    /// [手番][駒の種類]（添字 0 は使わない）
    pub(crate) hand: [[u8; 8]; 2],
    pub(crate) side: Color,
    pub(crate) king_sq: [Square; 2],
    /// [手番] の成っていない歩がある筋のビット（二歩の判定）
    pub(crate) pawn_files: [u16; 2],
    /// SFEN の手数（1始まり）
    pub(crate) game_ply: u32,
    pub(crate) states: Vec<StateInfo>,
    /// StateInfo::serial を配るための数（指すたびに増え、戻しても減らない）
    serial_counter: u64,
}

impl Position {
    pub fn startpos() -> Position {
        Position::from_sfen(SFEN_HIRATE).expect("平手の SFEN は正しい")
    }

    // ---------------------------------------------------------------
    // 読み取り
    // ---------------------------------------------------------------
    #[inline(always)]
    pub fn side_to_move(&self) -> Color {
        self.side
    }
    #[inline(always)]
    pub fn piece_on(&self, sq: Square) -> Piece {
        self.board[sq]
    }
    #[inline(always)]
    pub fn hand_count(&self, c: Color, pt: PieceType) -> u8 {
        self.hand[c][pt as usize]
    }
    #[inline(always)]
    pub fn king_square(&self, c: Color) -> Square {
        self.king_sq[c]
    }
    #[inline(always)]
    pub fn state(&self) -> &StateInfo {
        self.states.last().unwrap()
    }
    #[inline(always)]
    pub fn states(&self) -> &[StateInfo] {
        &self.states
    }
    /// 今の局面が states の何番目か（NNUE のアキュムレーターの添字に使う）
    #[inline(always)]
    pub fn state_index(&self) -> usize {
        self.states.len() - 1
    }
    #[inline(always)]
    pub fn key(&self) -> u64 {
        self.state().key
    }
    #[inline(always)]
    pub fn in_check(&self) -> bool {
        self.state().in_check
    }
    #[inline(always)]
    pub fn game_ply(&self) -> u32 {
        self.game_ply
    }
    /// 手番側から見た駒の点数
    #[inline(always)]
    pub fn material(&self) -> Value {
        let m = self.state().material;
        if self.side == BLACK {
            m
        } else {
            -m
        }
    }
    #[inline(always)]
    pub fn captured_piece(&self) -> Piece {
        self.state().captured
    }
    #[inline(always)]
    pub fn last_move(&self) -> Move {
        self.state().mv
    }
    #[inline(always)]
    pub fn moved_piece(&self, m: Move) -> Piece {
        if m.is_drop() {
            make_piece(self.side, m.drop_type())
        } else {
            self.board[m.from()]
        }
    }
    #[inline(always)]
    pub fn is_capture(&self, m: Move) -> bool {
        !m.is_drop() && self.board[m.to()] != EMPTY
    }

    // ---------------------------------------------------------------
    // SFEN
    // ---------------------------------------------------------------

    /// SFEN 文字列から局面を作る。壊れた局面・ありえない局面はエラーを返す（N-05）。
    pub fn from_sfen(sfen: &str) -> Result<Position, String> {
        let parts: Vec<&str> = sfen.split_whitespace().collect();
        if parts.len() < 3 {
            return Err(format!("SFEN の区切りが足りません: '{}'", sfen));
        }
        let mut board = [EMPTY; 81];
        let ranks: Vec<&str> = parts[0].split('/').collect();
        if ranks.len() != 9 {
            return Err("盤面の段の数が 9 ではありません".into());
        }
        for (r, row) in ranks.iter().enumerate() {
            let mut file: i32 = 8; // 左（9筋）から右（1筋）へ
            let mut promoted = false;
            for ch in row.chars() {
                if let Some(d) = ch.to_digit(10) {
                    if promoted {
                        return Err("'+' の後に数字があります".into());
                    }
                    file -= d as i32;
                    continue;
                }
                if ch == '+' {
                    promoted = true;
                    continue;
                }
                let pt = char_to_piece_type(ch).ok_or_else(|| format!("知らない駒の文字 '{}'", ch))?;
                if file < 0 {
                    return Err(format!("{}段目の駒が多すぎます", r + 1));
                }
                let c = if ch.is_ascii_uppercase() { BLACK } else { WHITE };
                let pt = if promoted {
                    if !can_promote_type(pt) {
                        return Err(format!("'{}' は成れない駒です", ch));
                    }
                    pt + PROMOTE
                } else {
                    pt
                };
                promoted = false;
                board[make_sq(file as usize, r)] = make_piece(c, pt);
                file -= 1;
            }
            if file != -1 || promoted {
                return Err(format!("{}段目の升の数が 9 ではありません", r + 1));
            }
        }

        let side = match parts[1] {
            "b" => BLACK,
            "w" => WHITE,
            s => return Err(format!("手番 '{}' が b / w ではありません", s)),
        };

        let mut hand = [[0u8; 8]; 2];
        if parts[2] != "-" {
            let mut count: u32 = 0;
            for ch in parts[2].chars() {
                if let Some(d) = ch.to_digit(10) {
                    count = count * 10 + d;
                    if count > 18 {
                        return Err("持ち駒の枚数が多すぎます".into());
                    }
                    continue;
                }
                let pt = char_to_piece_type(ch).ok_or_else(|| format!("持ち駒の文字 '{}' が不正", ch))?;
                if pt == KING {
                    return Err("玉は持ち駒になりません".into());
                }
                let c = if ch.is_ascii_uppercase() { BLACK } else { WHITE };
                let n = if count == 0 { 1 } else { count };
                hand[c][pt as usize] = hand[c][pt as usize].saturating_add(n as u8);
                count = 0;
            }
            if count != 0 {
                return Err("持ち駒の最後が数字で終わっています".into());
            }
        }
        let game_ply = if parts.len() >= 4 {
            parts[3].parse::<u32>().map_err(|_| format!("手数 '{}' が数字ではありません", parts[3]))?
        } else {
            1
        };

        Position::from_parts(board, hand, side, game_ply.max(1))
    }

    /// 盤・持ち駒・手番から局面を作り、正しさを確かめる。
    pub fn from_parts(board: [Piece; 81], hand: [[u8; 8]; 2], side: Color, game_ply: u32) -> Result<Position, String> {
        // 駒の数の確認（持ち駒の番号が範囲外にならないように、平手の駒の数を超えたらエラー）
        let mut counts = [0u32; 9];
        let mut king_sq = [SQ_NONE as usize; 2];
        let mut pawn_files = [0u16; 2];
        for sq in 0..81 {
            let pc = board[sq];
            if pc == EMPTY {
                continue;
            }
            let pt = type_of(pc);
            let c = color_of(pc);
            if pt == 0 || pt > DRAGON || pc & !0x1f != 0 {
                return Err(format!("駒の番号 {} が不正", pc));
            }
            counts[raw_type(pt) as usize] += 1;
            if pt == KING {
                if king_sq[c] != SQ_NONE as usize {
                    return Err("玉が 2 枚以上あります".into());
                }
                king_sq[c] = sq;
            }
            // 行き所のない駒
            let rr = relative_rank(c, sq);
            if (pt == PAWN || pt == LANCE) && rr == 0 || pt == KNIGHT && rr <= 1 {
                return Err(format!("{} に行き所のない駒があります", sq_to_usi(sq)));
            }
            if pt == PAWN {
                let bit = 1 << file_of(sq);
                if pawn_files[c] & bit != 0 {
                    return Err("二歩の局面です".into());
                }
                pawn_files[c] |= bit;
            }
        }
        for c in 0..2 {
            if king_sq[c] == SQ_NONE as usize {
                return Err("玉がありません（駒落ちでも玉は 2 枚必要）".into());
            }
            for &pt in HAND_TYPES.iter() {
                counts[pt as usize] += hand[c][pt as usize] as u32;
            }
        }
        for pt in 1..=8 {
            let limit = if pt == KING as usize { 2 } else { MAX_COUNT[pt] as u32 };
            if counts[pt] > limit {
                return Err(format!("{} の数が多すぎます", PIECE_CHARS[pt]));
            }
        }

        let mut pos = Position {
            board,
            hand,
            side,
            king_sq,
            pawn_files,
            game_ply,
            states: Vec::with_capacity(1024),
            serial_counter: 0,
        };
        // 手番でない側に王手がかかっている局面は、玉を取れてしまうのでありえない
        if pos.is_attacked(king_sq[opp(side)], side) {
            return Err("手番でない側に王手がかかっています".into());
        }
        let st = StateInfo {
            key: pos.compute_key(),
            material: pos.compute_material(),
            captured: EMPTY,
            mv: Move::NONE,
            in_check: pos.is_attacked(king_sq[side], opp(side)),
            cont_check: [0, 0],
            plies_from_null: 0,
            dirty: DirtyPiece::default(),
            serial: 0,
        };
        pos.states.push(st);
        Ok(pos)
    }

    pub fn compute_key(&self) -> u64 {
        let mut k = 0u64;
        for sq in 0..81 {
            k ^= ZOBRIST.psq[self.board[sq] as usize][sq];
        }
        for c in 0..2 {
            for &pt in HAND_TYPES.iter() {
                k ^= ZOBRIST.hand[c][pt as usize][self.hand[c][pt as usize] as usize];
            }
        }
        if self.side == WHITE {
            k ^= ZOBRIST.side;
        }
        k
    }

    fn compute_material(&self) -> Value {
        let mut v = 0;
        for sq in 0..81 {
            let pc = self.board[sq];
            if pc != EMPTY {
                let s = if color_of(pc) == BLACK { 1 } else { -1 };
                v += s * PIECE_VALUE[type_of(pc) as usize];
            }
        }
        for &pt in HAND_TYPES.iter() {
            v += PIECE_VALUE[pt as usize] * (self.hand[BLACK][pt as usize] as Value - self.hand[WHITE][pt as usize] as Value);
        }
        v
    }

    pub fn sfen(&self) -> String {
        let mut s = String::with_capacity(96);
        for r in 0..9 {
            let mut empty = 0;
            for f in (0..9).rev() {
                let pc = self.board[make_sq(f, r)];
                if pc == EMPTY {
                    empty += 1;
                    continue;
                }
                if empty > 0 {
                    s.push_str(&empty.to_string());
                    empty = 0;
                }
                s.push_str(&piece_to_sfen(pc));
            }
            if empty > 0 {
                s.push_str(&empty.to_string());
            }
            if r < 8 {
                s.push('/');
            }
        }
        s.push(' ');
        s.push(if self.side == BLACK { 'b' } else { 'w' });
        s.push(' ');
        // 持ち駒は 飛 角 金 銀 桂 香 歩 の順（USI の慣習・cshogi と同じ）
        let order = [ROOK, BISHOP, GOLD, SILVER, KNIGHT, LANCE, PAWN];
        let mut any = false;
        for c in 0..2 {
            for &pt in order.iter() {
                let n = self.hand[c][pt as usize];
                if n == 0 {
                    continue;
                }
                any = true;
                if n > 1 {
                    s.push_str(&n.to_string());
                }
                let ch = PIECE_CHARS[pt as usize];
                s.push(if c == BLACK { ch } else { ch.to_ascii_lowercase() });
            }
        }
        if !any {
            s.push('-');
        }
        s.push(' ');
        s.push_str(&self.game_ply.to_string());
        s
    }

    /// 人が見るための盤の表示（USI の "d" コマンド用）
    pub fn display(&self) -> String {
        let mut out = String::new();
        out.push_str("  9  8  7  6  5  4  3  2  1\n");
        for r in 0..9 {
            out.push(' ');
            for f in (0..9).rev() {
                let pc = self.board[make_sq(f, r)];
                if pc == EMPTY {
                    out.push_str(" . ");
                } else {
                    let p = piece_to_sfen(pc);
                    out.push_str(&format!("{:>3}", p));
                }
            }
            out.push_str(&format!("  {}\n", (b'a' + r as u8) as char));
        }
        out.push_str(&format!("sfen {}\n", self.sfen()));
        out.push_str(&format!("key {:016x}  in_check {}\n", self.key(), self.in_check()));
        out
    }

    // ---------------------------------------------------------------
    // 利き
    // ---------------------------------------------------------------

    /// 升 sq に手番 by の駒が利いているか。
    pub fn is_attacked(&self, sq: Square, by: Color) -> bool {
        let nb = &NEIGHBOR[sq];
        // 1升だけ動く駒（桂を含む）：sq から逆向きに 1 升戻った所にいる駒を見る
        for v in 0..12 {
            let s = nb[OPP_VEC[v]];
            if s == SQ_NONE {
                continue;
            }
            let pc = self.board[s as usize];
            if pc != EMPTY && color_of(pc) == by && STEP_MASK[pc as usize] & (1 << v) != 0 {
                return true;
            }
        }
        // 飛び駒：sq から 8 方向に、最初にぶつかった駒を見る
        for d in 0..8 {
            let ray = &RAY[sq][d];
            for i in 0..RAY_LEN[sq][d] as usize {
                let pc = self.board[ray[i] as usize];
                if pc != EMPTY {
                    if color_of(pc) == by && SLIDE_MASK[pc as usize] & (1 << OPP_VEC[d]) != 0 {
                        return true;
                    }
                    break;
                }
            }
        }
        false
    }

    /// 駒 pc が升 s にいるとき、target に利くか（vacated の升は空いているとみなす）。
    fn piece_attacks(&self, pc: Piece, s: Square, target: Square, vacated: Square) -> bool {
        let mut m = STEP_MASK[pc as usize];
        while m != 0 {
            let v = pop_lsb16(&mut m);
            if NEIGHBOR[s][v] as usize == target {
                return true;
            }
        }
        let d = DIRECTION[s][target];
        if d != 255 && SLIDE_MASK[pc as usize] & (1 << d) != 0 {
            let ray = &RAY[s][d as usize];
            for i in 0..RAY_LEN[s][d as usize] as usize {
                let q = ray[i] as usize;
                if q == target {
                    return true;
                }
                if q != vacated && self.board[q] != EMPTY {
                    return false;
                }
            }
        }
        false
    }

    /// 手 m が相手の玉に王手をかけるか（指さずに調べる）。
    pub fn gives_check(&self, m: Move) -> bool {
        let us = self.side;
        let ksq = self.king_sq[opp(us)];
        let to = m.to();
        if m.is_drop() {
            return self.piece_attacks(make_piece(us, m.drop_type()), to, ksq, SQ_NONE as usize);
        }
        let from = m.from();
        let pc = self.board[from];
        let npc = if m.is_promote() { pc + PROMOTE } else { pc };
        // 動いた駒による王手
        if self.piece_attacks(npc, to, ksq, from) {
            return true;
        }
        // 開き王手：玉と動いた駒の延長線上に自分の飛び駒があり、動いた駒がその線から外れる
        let d = DIRECTION[ksq][from];
        if d != 255 && DIRECTION[ksq][to] != d {
            let ray = &RAY[ksq][d as usize];
            for i in 0..RAY_LEN[ksq][d as usize] as usize {
                let q = ray[i] as usize;
                if q == from {
                    continue;
                }
                let p = self.board[q];
                if p != EMPTY {
                    return color_of(p) == us && SLIDE_MASK[p as usize] & (1 << OPP_VEC[d as usize]) != 0;
                }
            }
        }
        false
    }

    // ---------------------------------------------------------------
    // 指す・戻す
    // ---------------------------------------------------------------

    pub fn do_move(&mut self, m: Move) {
        let us = self.side;
        let them = opp(us);
        let prev = *self.states.last().unwrap();
        let mut st = StateInfo {
            key: prev.key ^ ZOBRIST.side,
            material: prev.material,
            captured: EMPTY,
            mv: m,
            in_check: false,
            cont_check: prev.cont_check,
            plies_from_null: prev.plies_from_null + 1,
            dirty: DirtyPiece::default(),
            serial: 0,
        };
        self.serial_counter += 1;
        st.serial = self.serial_counter;
        let sign = if us == BLACK { 1 } else { -1 };
        let to = m.to();
        if m.is_drop() {
            let pt = m.drop_type();
            let pc = make_piece(us, pt);
            let n = self.hand[us][pt as usize];
            debug_assert!(n > 0);
            st.dirty.remove(hand_bp(us, pt, n - 1));
            st.dirty.add(board_bp(pc, to));
            st.key ^= ZOBRIST.hand[us][pt as usize][n as usize]
                ^ ZOBRIST.hand[us][pt as usize][n as usize - 1]
                ^ ZOBRIST.psq[pc as usize][to];
            self.hand[us][pt as usize] = n - 1;
            self.board[to] = pc;
            if pt == PAWN {
                self.pawn_files[us] |= 1 << file_of(to);
            }
        } else {
            let from = m.from();
            let pc = self.board[from];
            let pt = type_of(pc);
            let cap = self.board[to];
            if cap != EMPTY {
                let cpt = type_of(cap);
                let hpt = raw_type(cpt);
                let n = self.hand[us][hpt as usize];
                st.dirty.remove(board_bp(cap, to));
                st.dirty.add(hand_bp(us, hpt, n));
                st.key ^= ZOBRIST.psq[cap as usize][to]
                    ^ ZOBRIST.hand[us][hpt as usize][n as usize]
                    ^ ZOBRIST.hand[us][hpt as usize][n as usize + 1];
                self.hand[us][hpt as usize] = n + 1;
                if cpt == PAWN {
                    self.pawn_files[them] &= !(1 << file_of(to));
                }
                st.material += sign * CAPTURE_VALUE[cpt as usize];
                st.captured = cap;
            }
            let npc = if m.is_promote() { pc + PROMOTE } else { pc };
            if pt == KING {
                self.king_sq[us] = to;
                st.dirty.king_moved[us] = true;
            } else {
                st.dirty.remove(board_bp(pc, from));
                st.dirty.add(board_bp(npc, to));
            }
            st.key ^= ZOBRIST.psq[pc as usize][from] ^ ZOBRIST.psq[npc as usize][to];
            self.board[from] = EMPTY;
            self.board[to] = npc;
            if m.is_promote() {
                st.material += sign * PROMOTE_GAIN[pt as usize];
                if pt == PAWN {
                    self.pawn_files[us] &= !(1 << file_of(from));
                }
            }
        }
        self.side = them;
        self.game_ply += 1;
        st.in_check = self.is_attacked(self.king_sq[them], us);
        st.cont_check[us] = if st.in_check { prev.cont_check[us] + 1 } else { 0 };
        self.states.push(st);
    }

    pub fn undo_move(&mut self, m: Move) {
        let st = self.states.pop().unwrap();
        self.side = opp(self.side);
        self.game_ply -= 1;
        let us = self.side;
        let them = opp(us);
        let to = m.to();
        if m.is_drop() {
            let pt = m.drop_type();
            self.board[to] = EMPTY;
            self.hand[us][pt as usize] += 1;
            if pt == PAWN {
                self.pawn_files[us] &= !(1 << file_of(to));
            }
        } else {
            let from = m.from();
            let npc = self.board[to];
            let pc = if m.is_promote() { npc - PROMOTE } else { npc };
            self.board[from] = pc;
            self.board[to] = st.captured;
            if type_of(pc) == KING {
                self.king_sq[us] = from;
            }
            if m.is_promote() && type_of(pc) == PAWN {
                self.pawn_files[us] |= 1 << file_of(from);
            }
            if st.captured != EMPTY {
                let cpt = type_of(st.captured);
                self.hand[us][raw_type(cpt) as usize] -= 1;
                if cpt == PAWN {
                    self.pawn_files[them] |= 1 << file_of(to);
                }
            }
        }
    }

    /// パス（ヌルムーブ枝刈り用）。王手がかかっているときは呼ばない。
    pub fn do_null_move(&mut self) {
        let prev = *self.states.last().unwrap();
        let us = self.side;
        let mut st = prev;
        st.key ^= ZOBRIST.side;
        st.captured = EMPTY;
        st.mv = Move::NULL;
        st.in_check = false;
        st.cont_check[us] = 0;
        st.plies_from_null = 0;
        st.dirty = DirtyPiece::default();
        self.serial_counter += 1;
        st.serial = self.serial_counter;
        self.side = opp(us);
        self.states.push(st);
    }

    pub fn undo_null_move(&mut self) {
        self.states.pop();
        self.side = opp(self.side);
    }

    // ---------------------------------------------------------------
    // 千日手・入玉宣言
    // ---------------------------------------------------------------

    /// 探索中の千日手の判定。同じ局面が **1回でも** 前にあれば千日手とみなす。
    /// どうせその先も同じ手順をくり返せるので、4回目まで読む意味がないため。
    /// max_ply はさかのぼる手数の上限（長い周期の千日手はまれなので、速さのために打ち切る）。
    pub fn repetition(&self, max_ply: usize) -> Repetition {
        let n = self.states.len() - 1;
        let st = &self.states[n];
        let end = (st.plies_from_null as usize).min(max_ply).min(n);
        let mut d = 4; // 同じ手番で同じ局面に戻るには最低 4 手かかる
        while d <= end {
            if self.states[n - d].key == st.key {
                let them = opp(self.side);
                if st.cont_check[them] as usize * 2 >= d {
                    return Repetition::Win;
                }
                if st.cont_check[self.side] as usize * 2 >= d {
                    return Repetition::Lose;
                }
                return Repetition::Draw;
            }
            d += 2;
        }
        Repetition::None
    }

    /// 対局の勝敗判定用：今の局面がこれまでに何回現れたか（今の局面を含む）。
    pub fn repetition_count(&self) -> usize {
        let n = self.states.len() - 1;
        let key = self.states[n].key;
        let mut cnt = 1;
        let mut d = 2;
        while d <= n {
            if self.states[n - d].key == key {
                cnt += 1;
            }
            d += 2;
        }
        cnt
    }

    /// 入玉宣言の条件（27点法）を満たしているか。満たしていれば手番側の勝ち。
    /// - 玉が敵陣（3段目以内）にいる
    /// - 王手がかかっていない
    /// - 敵陣にある自分の駒（玉以外）が 10 枚以上
    /// - 点数（大駒5点・小駒1点、敵陣の駒＋持ち駒）が 先手28点以上・後手27点以上
    pub fn can_declare_win(&self) -> bool {
        let us = self.side;
        if !in_promotion_zone(us, self.king_sq[us]) || self.in_check() {
            return false;
        }
        let mut n = 0;
        let mut points = 0;
        for sq in 0..81 {
            let pc = self.board[sq];
            if pc == EMPTY || color_of(pc) != us || !in_promotion_zone(us, sq) {
                continue;
            }
            let pt = raw_type(type_of(pc));
            if pt == KING {
                continue;
            }
            n += 1;
            points += if pt == BISHOP || pt == ROOK { 5 } else { 1 };
        }
        if n < 10 {
            return false;
        }
        for &pt in HAND_TYPES.iter() {
            let k = self.hand[us][pt as usize] as i32;
            points += k * if pt == BISHOP || pt == ROOK { 5 } else { 1 };
        }
        points >= if us == BLACK { 28 } else { 27 }
    }

    /// 先後を入れ替えて盤を180度回した局面（対称性テスト用）。履歴は持たない。
    pub fn flipped(&self) -> Position {
        let mut board = [EMPTY; 81];
        for sq in 0..81 {
            let pc = self.board[sq];
            if pc != EMPTY {
                board[inv_sq(sq)] = pc ^ WHITE_BIT;
            }
        }
        let hand = [self.hand[WHITE], self.hand[BLACK]];
        Position::from_parts(board, hand, opp(self.side), self.game_ply).expect("反転した局面も正しい")
    }
}

pub fn piece_to_sfen(pc: Piece) -> String {
    let pt = type_of(pc);
    let mut s = String::new();
    if is_promoted(pt) {
        s.push('+');
    }
    let ch = PIECE_CHARS[raw_type(pt) as usize];
    s.push(if color_of(pc) == BLACK { ch } else { ch.to_ascii_lowercase() });
    s
}
