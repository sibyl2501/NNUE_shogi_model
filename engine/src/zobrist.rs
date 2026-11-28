//! Zobrist ハッシュ：局面を 64 ビットの番号にする仕組み。
//!
//! 「どの升にどの駒があるか」「持ち駒が何枚か」「手番」ごとに乱数を 1 つ決めておき、
//! 局面にあるものの乱数をすべて XOR したものを局面の番号にする。
//! 1手指したときは、変わったものの乱数だけを XOR し直せばよいので、毎回計算し直さずに済む。
//! 置換表と千日手の判定に使う。

/// 乱数の種を固定して、コンパイル時に表を作る（毎回同じ番号になり、結果が再現できる）。
const fn splitmix64(state: u64) -> (u64, u64) {
    let s = state.wrapping_add(0x9E37_79B9_7F4A_7C15);
    let mut z = s;
    z = (z ^ (z >> 30)).wrapping_mul(0xBF58_476D_1CE4_E5B9);
    z = (z ^ (z >> 27)).wrapping_mul(0x94D0_49BB_1331_11EB);
    (s, z ^ (z >> 31))
}

pub struct Zobrist {
    /// [駒][升]
    pub psq: [[u64; 81]; 32],
    /// [手番][駒の種類][枚数]
    pub hand: [[[u64; 19]; 8]; 2],
    /// 後手番のときに XOR する値
    pub side: u64,
}

const ZOBRIST_C: Zobrist = {
    let mut z = Zobrist {
        psq: [[0; 81]; 32],
        hand: [[[0; 19]; 8]; 2],
        side: 0,
    };
    let mut st = 0x5348_4f47_4920_4e4e_u64; // "SHOGI NN"
    let mut pc = 0;
    while pc < 32 {
        let mut sq = 0;
        while sq < 81 {
            let (s, v) = splitmix64(st);
            st = s;
            // 空き升は 0 にしておく（空き升の XOR は何も変えない）
            z.psq[pc][sq] = if pc == 0 { 0 } else { v };
            sq += 1;
        }
        pc += 1;
    }
    let mut c = 0;
    while c < 2 {
        let mut pt = 0;
        while pt < 8 {
            let mut n = 0;
            while n < 19 {
                let (s, v) = splitmix64(st);
                st = s;
                // 0 枚は 0 にしておく（持っていないときは何も足さない）
                z.hand[c][pt][n] = if n == 0 { 0 } else { v };
                n += 1;
            }
            pt += 1;
        }
        c += 1;
    }
    let (_, v) = splitmix64(st);
    z.side = v;
    z
};

/// static にしておく（const だと使うたびに表全体がコピーされることがある）
pub static ZOBRIST: Zobrist = ZOBRIST_C;
