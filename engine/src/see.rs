//! SEE（静的交換評価）：ある升での駒の取り合いを最後まで続けたら、どれだけ得か損かを
//! 実際に読まずに見積もる。
//!
//! 「安い駒から順に取り返していく」と仮定して損得を足し引きする。
//! 使い道は 2 つ。
//! - 手の並べ替え：得な駒取りを先に、損な駒取り（タダで取り返される）を後に読む
//! - 静止探索：損な駒取りは読まない（読みが爆発するのを防ぐ）

use crate::material::*;
use crate::position::Position;
use crate::tables::*;
use crate::types::*;

/// SEE で使う駒の値。取られたときの損＝盤上の価値＋相手の持ち駒になる分。玉は取られたら終わりなので大きく。
#[inline(always)]
fn see_value(pt: PieceType) -> Value {
    if pt == KING {
        30000
    } else {
        CAPTURE_VALUE[pt as usize]
    }
}

impl Position {
    /// 升 to に利いている手番 c の駒のうち、いちばん安い駒の升。removed の升は空いているとみなす。
    fn least_valuable_attacker(&self, to: Square, c: Color, removed: u128) -> Option<(Square, PieceType)> {
        let mut best: Option<(Square, PieceType)> = None;
        let mut best_v = Value::MAX;
        let nb = &NEIGHBOR[to];
        for v in 0..12 {
            let s = nb[OPP_VEC[v]];
            if s == SQ_NONE || removed & (1u128 << s) != 0 {
                continue;
            }
            let pc = self.board[s as usize];
            if pc != EMPTY && color_of(pc) == c && STEP_MASK[pc as usize] & (1 << v) != 0 {
                let val = see_value(type_of(pc));
                if val < best_v {
                    best_v = val;
                    best = Some((s as usize, type_of(pc)));
                }
            }
        }
        for d in 0..8 {
            let ray = &RAY[to][d];
            for i in 0..RAY_LEN[to][d] as usize {
                let s = ray[i] as usize;
                if removed & (1u128 << s) != 0 {
                    continue;
                }
                let pc = self.board[s];
                if pc != EMPTY {
                    if color_of(pc) == c && SLIDE_MASK[pc as usize] & (1 << OPP_VEC[d]) != 0 {
                        let val = see_value(type_of(pc));
                        if val < best_v {
                            best_v = val;
                            best = Some((s, type_of(pc)));
                        }
                    }
                    break;
                }
            }
        }
        best
    }

    /// 手 m の SEE（手番側から見た得の見積もり）。駒打ちは 0。
    pub fn see(&self, m: Move) -> Value {
        if m.is_drop() {
            return 0;
        }
        let to = m.to();
        let from = m.from();
        let us = self.side;
        let mut gain = [0 as Value; 48];
        let victim = self.board[to];
        let mover = type_of(self.board[from]);
        gain[0] = if victim != EMPTY { see_value(type_of(victim)) } else { 0 };
        let mut on_sq = if m.is_promote() {
            gain[0] += PROMOTE_GAIN[mover as usize];
            mover + PROMOTE
        } else {
            mover
        };
        let mut removed: u128 = 1u128 << from;
        let mut side = opp(us);
        let mut d = 0;
        while d + 1 < gain.len() {
            let Some((sq, pt)) = self.least_valuable_attacker(to, side, removed) else {
                break;
            };
            d += 1;
            gain[d] = see_value(on_sq) - gain[d - 1];
            // どちらにとっても続ける意味がなければ打ち切る
            if (-gain[d - 1]).max(gain[d]) < 0 {
                break;
            }
            on_sq = pt;
            removed |= 1u128 << sq;
            side = opp(side);
        }
        while d > 0 {
            gain[d - 1] = -((-gain[d - 1]).max(gain[d]));
            d -= 1;
        }
        gain[0]
    }
}

#[cfg(test)]
mod tests {
    use crate::position::Position;

    #[test]
    fn see_simple() {
        // 先手の飛車で、後手の銀に守られた歩を取る → 歩を得て飛車を失う大損
        let pos = Position::from_sfen("4k4/9/4s4/4p4/9/9/9/4R4/4K4 b - 1").unwrap();
        let mut p = pos.clone();
        let m = p.parse_usi_move("5h5d").unwrap();
        assert!(pos.see(m) < 0);
        // 守られていない歩なら得
        let pos2 = Position::from_sfen("4k4/9/9/4p4/9/9/9/4R4/4K4 b - 1").unwrap();
        let mut p2 = pos2.clone();
        let m2 = p2.parse_usi_move("5h5d").unwrap();
        assert!(pos2.see(m2) > 0);
    }
}
