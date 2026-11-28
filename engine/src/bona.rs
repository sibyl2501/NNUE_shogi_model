//! BonaPiece：玉以外の「駒の種類・先後・場所（持ち駒を含む）」の通し番号（0〜1547）。
//!
//! 番号の並びは Bonanza → やねうら王で使われてきたものと同じにした。
//! 自分で並びを決めてもよいが、
//! - 1,548 という数と、HalfKP の入力数 125,388（= 81 × 1,548）が資料と照らし合わせられる
//! - 成った小駒（と・成香・成桂・成銀）を金と同じ番号にまとめる、という実績のある工夫が入っている
//!   （動きが同じなので、別々に学ぶより少ないデータで覚えられる）
//! という理由で借りている。並びの意味は次のとおり。
//!
//! ```text
//!   0        : 使わない
//!   1 〜 89  : 持ち駒。「先手の歩の1枚目」「2枚目」…と、枚数ごとに別の番号
//!   90 〜    : 盤上の駒。駒の種類・先後ごとに 81 升ぶんの番号（f = 先手、e = 後手）
//! ```
//! 持ち駒を「枚数ごとの番号」にするのは、「歩を3枚持っている」を「1枚目・2枚目・3枚目が
//! ある」と表すと、入力が「ある／ない」の 0/1 だけで済むため。
//! 枚数が 1 増える・減るときは、番号が 1 個増える・減るだけなので、差分計算とも相性がよい。

use crate::types::*;

pub type BonaPiece = u16;

pub const F_HAND_PAWN: u16 = 1;
pub const E_HAND_PAWN: u16 = 20;
pub const F_HAND_LANCE: u16 = 39;
pub const E_HAND_LANCE: u16 = 44;
pub const F_HAND_KNIGHT: u16 = 49;
pub const E_HAND_KNIGHT: u16 = 54;
pub const F_HAND_SILVER: u16 = 59;
pub const E_HAND_SILVER: u16 = 64;
pub const F_HAND_GOLD: u16 = 69;
pub const E_HAND_GOLD: u16 = 74;
pub const F_HAND_BISHOP: u16 = 79;
pub const E_HAND_BISHOP: u16 = 82;
pub const F_HAND_ROOK: u16 = 85;
pub const E_HAND_ROOK: u16 = 88;
pub const FE_HAND_END: u16 = 90;

pub const F_PAWN: u16 = 90;
pub const E_PAWN: u16 = 171;
pub const F_LANCE: u16 = 252;
pub const E_LANCE: u16 = 333;
pub const F_KNIGHT: u16 = 414;
pub const E_KNIGHT: u16 = 495;
pub const F_SILVER: u16 = 576;
pub const E_SILVER: u16 = 657;
pub const F_GOLD: u16 = 738;
pub const E_GOLD: u16 = 819;
pub const F_BISHOP: u16 = 900;
pub const E_BISHOP: u16 = 981;
pub const F_HORSE: u16 = 1062;
pub const E_HORSE: u16 = 1143;
pub const F_ROOK: u16 = 1224;
pub const E_ROOK: u16 = 1305;
pub const F_DRAGON: u16 = 1386;
pub const E_DRAGON: u16 = 1467;
pub const FE_END: usize = 1548;

/// HAND_BASE[手番][駒の種類] = その持ち駒の 1 枚目の番号。k 枚目（1始まり）は base + k - 1。
pub static HAND_BASE: [[u16; 8]; 2] = {
    let mut t = [[0u16; 8]; 2];
    t[0][PAWN as usize] = F_HAND_PAWN;
    t[1][PAWN as usize] = E_HAND_PAWN;
    t[0][LANCE as usize] = F_HAND_LANCE;
    t[1][LANCE as usize] = E_HAND_LANCE;
    t[0][KNIGHT as usize] = F_HAND_KNIGHT;
    t[1][KNIGHT as usize] = E_HAND_KNIGHT;
    t[0][SILVER as usize] = F_HAND_SILVER;
    t[1][SILVER as usize] = E_HAND_SILVER;
    t[0][GOLD as usize] = F_HAND_GOLD;
    t[1][GOLD as usize] = E_HAND_GOLD;
    t[0][BISHOP as usize] = F_HAND_BISHOP;
    t[1][BISHOP as usize] = E_HAND_BISHOP;
    t[0][ROOK as usize] = F_HAND_ROOK;
    t[1][ROOK as usize] = E_HAND_ROOK;
    t
};

/// BOARD_BASE[駒] = その駒が 1一 にあるときの番号。升 sq にあるときは base + sq。
/// 玉と空き升は特徴量にならないので 0。
pub static BOARD_BASE: [u16; 32] = {
    let mut t = [0u16; 32];
    let f = [0, F_PAWN, F_LANCE, F_KNIGHT, F_SILVER, F_BISHOP, F_ROOK, F_GOLD, 0,
             F_GOLD, F_GOLD, F_GOLD, F_GOLD, F_HORSE, F_DRAGON, 0];
    let e = [0, E_PAWN, E_LANCE, E_KNIGHT, E_SILVER, E_BISHOP, E_ROOK, E_GOLD, 0,
             E_GOLD, E_GOLD, E_GOLD, E_GOLD, E_HORSE, E_DRAGON, 0];
    let mut i = 0;
    while i < 16 {
        t[i] = f[i];
        t[i + 16] = e[i];
        i += 1;
    }
    t
};

#[inline(always)]
pub fn board_bp(pc: Piece, sq: Square) -> BonaPiece {
    BOARD_BASE[pc as usize] + sq as u16
}

/// c の持ち駒 pt の i 枚目（0始まり）
#[inline(always)]
pub fn hand_bp(c: Color, pt: PieceType, i: u8) -> BonaPiece {
    HAND_BASE[c][pt as usize] + i as u16
}

/// 先後を入れ替えた（盤を180度回した）ときの番号。後手から見た特徴量を作るのに使う。
pub static FLIP_BP: [u16; FE_END] = {
    let mut t = [0u16; FE_END];
    let pairs: [(u16, u16, u16); 7] = [
        (F_HAND_PAWN, E_HAND_PAWN, 18),
        (F_HAND_LANCE, E_HAND_LANCE, 4),
        (F_HAND_KNIGHT, E_HAND_KNIGHT, 4),
        (F_HAND_SILVER, E_HAND_SILVER, 4),
        (F_HAND_GOLD, E_HAND_GOLD, 4),
        (F_HAND_BISHOP, E_HAND_BISHOP, 2),
        (F_HAND_ROOK, E_HAND_ROOK, 2),
    ];
    let mut p = 0;
    while p < 7 {
        let (f, e, n) = pairs[p];
        let mut i = 0;
        while i < n {
            t[(f + i) as usize] = e + i;
            t[(e + i) as usize] = f + i;
            i += 1;
        }
        p += 1;
    }
    let mut bp = FE_HAND_END as usize;
    while bp < FE_END {
        let b = (bp - FE_HAND_END as usize) / 81;
        let sq = (bp - FE_HAND_END as usize) % 81;
        t[bp] = (FE_HAND_END as usize + (b ^ 1) * 81 + (80 - sq)) as u16;
        bp += 1;
    }
    t
};

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn flip_is_involution() {
        for bp in 1..FE_END {
            // 持ち駒の空き番号（使わない番号）は 0 になるので飛ばす
            if FLIP_BP[bp] == 0 {
                continue;
            }
            assert_eq!(FLIP_BP[FLIP_BP[bp] as usize] as usize, bp, "bp={}", bp);
        }
    }

    #[test]
    fn flip_board_piece() {
        // 先手の歩が 7七 → 後手の歩が 3三
        let b = board_bp(make_piece(BLACK, PAWN), make_sq(6, 6));
        let w = board_bp(make_piece(WHITE, PAWN), make_sq(2, 2));
        assert_eq!(FLIP_BP[b as usize], w);
    }
}
