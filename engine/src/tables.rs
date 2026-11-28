//! 駒の動き方の表（コンパイル時に作る）。
//!
//! 盤の表現は「81升の配列（メールボックス）」にした。
//! 強いエンジンの多くは 81 ビットの集合（ビットボード）を使うが、
//! - 書くのも確かめるのも簡単で、間違いに気づきやすい
//! - 1スレッド・毎秒数十万局面という今回の目標には十分
//! という理由で、まずは配列で作る。速さが足りなくなったら、ここをビットボードに置き換える。
//!
//! 動きは 12 方向のベクトルで表す（8 方向の隣 ＋ 桂の跳び 4 通り）。
//! 先手の「前」は段が減る向き（dr = -1）。

use crate::types::*;

/// (筋の増分, 段の増分)
pub const VECS: [(i32, i32); 12] = [
    (0, -1),  // 0: 上（先手の前）
    (0, 1),   // 1: 下
    (-1, 0),  // 2: 右（筋が減る＝1筋側）
    (1, 0),   // 3: 左（9筋側）
    (-1, -1), // 4: 右上
    (1, -1),  // 5: 左上
    (-1, 1),  // 6: 右下
    (1, 1),   // 7: 左下
    (-1, -2), // 8: 先手の桂（右）
    (1, -2),  // 9: 先手の桂（左）
    (-1, 2),  // 10: 後手の桂
    (1, 2),   // 11: 後手の桂
];

/// 逆向きのベクトルの番号。「この升に利いている駒」を探すときに使う。
pub const OPP_VEC: [usize; 12] = [1, 0, 3, 2, 7, 6, 5, 4, 11, 10, 9, 8];
/// 上下を反転したベクトルの番号（先手の動きから後手の動きを作る）。
const FLIP_V: [usize; 12] = [1, 0, 2, 3, 6, 7, 4, 5, 10, 11, 8, 9];

const fn on_board(f: i32, r: i32) -> bool {
    f >= 0 && f < 9 && r >= 0 && r < 9
}

/// NEIGHBOR[升][ベクトル] = 移動先の升（盤外なら SQ_NONE）
const NEIGHBOR_C: [[u8; 12]; 81] = {
    let mut t = [[SQ_NONE; 12]; 81];
    let mut sq = 0;
    while sq < 81 {
        let f = (sq / 9) as i32;
        let r = (sq % 9) as i32;
        let mut v = 0;
        while v < 12 {
            let nf = f + VECS[v].0;
            let nr = r + VECS[v].1;
            if on_board(nf, nr) {
                t[sq][v] = (nf * 9 + nr) as u8;
            }
            v += 1;
        }
        sq += 1;
    }
    t
};

/// RAY[升][方向 0〜7] = その方向に盤の端まで並ぶ升（近い順）。RAY_LEN が長さ。
const RAY_C: [[[u8; 8]; 8]; 81] = {
    let mut t = [[[SQ_NONE; 8]; 8]; 81];
    let mut sq = 0;
    while sq < 81 {
        let mut d = 0;
        while d < 8 {
            let mut f = (sq / 9) as i32;
            let mut r = (sq % 9) as i32;
            let mut i = 0;
            loop {
                f += VECS[d].0;
                r += VECS[d].1;
                if !on_board(f, r) {
                    break;
                }
                t[sq][d][i] = (f * 9 + r) as u8;
                i += 1;
            }
            d += 1;
        }
        sq += 1;
    }
    t
};

const RAY_LEN_C: [[u8; 8]; 81] = {
    let mut t = [[0u8; 8]; 81];
    let mut sq = 0;
    while sq < 81 {
        let mut d = 0;
        while d < 8 {
            let mut n = 0;
            while n < 8 && RAY_C[sq][d][n] != SQ_NONE {
                n += 1;
            }
            t[sq][d] = n as u8;
            d += 1;
        }
        sq += 1;
    }
    t
};

const fn mask(vs: &[usize]) -> u16 {
    let mut m = 0u16;
    let mut i = 0;
    while i < vs.len() {
        m |= 1 << vs[i];
        i += 1;
    }
    m
}

const fn flip_mask(m: u16) -> u16 {
    let mut out = 0u16;
    let mut v = 0;
    while v < 12 {
        if m & (1 << v) != 0 {
            out |= 1 << FLIP_V[v];
        }
        v += 1;
    }
    out
}

/// 先手の駒の「1升だけ動く」動き。
const BLACK_STEPS: [u16; 16] = {
    let gold = mask(&[0, 1, 2, 3, 4, 5]);
    let mut t = [0u16; 16];
    t[PAWN as usize] = mask(&[0]);
    t[KNIGHT as usize] = mask(&[8, 9]);
    t[SILVER as usize] = mask(&[0, 4, 5, 6, 7]);
    t[GOLD as usize] = gold;
    t[KING as usize] = mask(&[0, 1, 2, 3, 4, 5, 6, 7]);
    t[PRO_PAWN as usize] = gold;
    t[PRO_LANCE as usize] = gold;
    t[PRO_KNIGHT as usize] = gold;
    t[PRO_SILVER as usize] = gold;
    t[HORSE as usize] = mask(&[0, 1, 2, 3]);
    t[DRAGON as usize] = mask(&[4, 5, 6, 7]);
    t
};

/// STEP_MASK[駒] = 1升だけ動くベクトルの集合（ビット）。
const STEP_MASK_C: [u16; 32] = {
    let mut t = [0u16; 32];
    let mut pt = 0;
    while pt < 16 {
        t[pt] = BLACK_STEPS[pt];
        t[pt + 16] = flip_mask(BLACK_STEPS[pt]);
        pt += 1;
    }
    t
};

/// SLIDE_MASK[駒] = どこまでも進める方向（0〜7）の集合（ビット）。
const SLIDE_MASK_C: [u8; 32] = {
    let mut t = [0u8; 32];
    let diag = (1 << 4) | (1 << 5) | (1 << 6) | (1 << 7);
    let orth = (1 << 0) | (1 << 1) | (1 << 2) | (1 << 3);
    t[LANCE as usize] = 1 << 0;
    t[LANCE as usize + 16] = 1 << 1;
    t[BISHOP as usize] = diag;
    t[BISHOP as usize + 16] = diag;
    t[HORSE as usize] = diag;
    t[HORSE as usize + 16] = diag;
    t[ROOK as usize] = orth;
    t[ROOK as usize + 16] = orth;
    t[DRAGON as usize] = orth;
    t[DRAGON as usize + 16] = orth;
    t
};

/// DIRECTION[a][b] = a から見て b がある方向（0〜7）。同じ筋・段・斜めにないなら 255。
const DIRECTION_C: [[u8; 81]; 81] = {
    let mut t = [[255u8; 81]; 81];
    let mut a = 0;
    while a < 81 {
        let mut d = 0;
        while d < 8 {
            let mut i = 0;
            while i < RAY_LEN_C[a][d] as usize {
                t[a][RAY_C[a][d][i] as usize] = d as u8;
                i += 1;
            }
            d += 1;
        }
        a += 1;
    }
    t
};

// const のまま使うと、使うたびに表がまるごとコピーされることがある（実際に Zobrist の表で起きて、
// 探索の時間の 2/3 がコピーに使われていた）。実行時に使う表は static にして、1 か所に置く。
pub static NEIGHBOR: [[u8; 12]; 81] = NEIGHBOR_C;
pub static RAY: [[[u8; 8]; 8]; 81] = RAY_C;
pub static RAY_LEN: [[u8; 8]; 81] = RAY_LEN_C;
pub static STEP_MASK: [u16; 32] = STEP_MASK_C;
pub static SLIDE_MASK: [u8; 32] = SLIDE_MASK_C;
pub static DIRECTION: [[u8; 81]; 81] = DIRECTION_C;

/// 「前」のベクトル（歩・香の進む向き）。
#[inline(always)]
pub const fn forward_vec(c: Color) -> usize {
    if c == BLACK {
        0
    } else {
        1
    }
}

/// ビットの集合を 1 つずつ取り出すための小さな道具。
#[inline(always)]
pub fn pop_lsb16(m: &mut u16) -> usize {
    let i = m.trailing_zeros() as usize;
    *m &= *m - 1;
    i
}
#[inline(always)]
pub fn pop_lsb8(m: &mut u8) -> usize {
    let i = m.trailing_zeros() as usize;
    *m &= *m - 1;
    i
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn neighbor_edges() {
        // 1一（升0）から上・右は盤外
        assert_eq!(NEIGHBOR[0][0], SQ_NONE);
        assert_eq!(NEIGHBOR[0][2], SQ_NONE);
        // 1一 の下は 1二（升1）、左は 2一（升9）
        assert_eq!(NEIGHBOR[0][1], 1);
        assert_eq!(NEIGHBOR[0][3], 9);
    }

    #[test]
    fn white_gold_moves_backward_like_black_forward() {
        let wg = STEP_MASK[(GOLD + 16) as usize];
        // 後手の金は下（ベクトル1）に進めて、上（ベクトル0）にも進める（真後ろは動ける）
        assert!(wg & (1 << 1) != 0);
        assert!(wg & (1 << 0) != 0);
        // 後手の金は「上の斜め」（先手から見た右上・左上）には行けない
        assert!(wg & (1 << 4) == 0 && wg & (1 << 5) == 0);
    }

    #[test]
    fn direction_table() {
        let a = make_sq(4, 4); // 5五
        assert_eq!(DIRECTION[a][make_sq(4, 0)], 0); // 5一は上
        assert_eq!(DIRECTION[a][make_sq(0, 0)], 4); // 1一は右上
        assert_eq!(DIRECTION[a][make_sq(3, 2)], 255); // 4三は桂の位置で、直線上にない
    }
}
