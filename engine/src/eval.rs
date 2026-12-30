//! 評価関数の切り替え：駒の点数（段階1・ファイルがないとき）か NNUE か。
//!
//! 駒の点数。段階1の評価関数で、評価関数ファイルがないときの代わり（F-07）にも使う。
//!
//! 値はやねうら王の駒得評価で使われている値（Bonanza 由来）を借りた。
//! 歩 = 90 を基準に、取られたときの損の大きさの目安になっている。
//! 持ち駒は盤上の成る前の駒と同じ点数にする。

use std::sync::Arc;

use crate::nnue::{Network, NnueEval};
use crate::position::Position;
use crate::types::*;

pub const PIECE_VALUE: [Value; 16] = [
    0,    // なし
    90,   // 歩
    315,  // 香
    405,  // 桂
    495,  // 銀
    855,  // 角
    990,  // 飛
    540,  // 金
    0,    // 玉（必ず両方にあるので数えない）
    540,  // と
    540,  // 成香
    540,  // 成桂
    540,  // 成銀
    945,  // 馬
    1395, // 竜
    0,
];

/// 駒を取ったときに、取った側から見て点数がどれだけ変わるか
/// （相手の盤上の駒がなくなる分 ＋ 自分の持ち駒が増える分）。
pub const CAPTURE_VALUE: [Value; 16] = {
    let mut t = [0; 16];
    let mut pt = 1;
    while pt < 16 {
        t[pt] = PIECE_VALUE[pt] + PIECE_VALUE[raw_type(pt as u8) as usize];
        pt += 1;
    }
    t[KING as usize] = 0;
    t
};

/// 成ったときに増える点数。
pub const PROMOTE_GAIN: [Value; 16] = {
    let mut t = [0; 16];
    let mut pt = 1;
    while pt <= ROOK as usize {
        t[pt] = PIECE_VALUE[pt + PROMOTE as usize] - PIECE_VALUE[pt];
        pt += 1;
    }
    t
};

pub enum Evaluator {
    Material,
    Nnue(NnueEval),
}

impl Evaluator {
    pub fn new(net: Option<Arc<Network>>) -> Evaluator {
        match net {
            Some(n) => Evaluator::Nnue(NnueEval::new(n)),
            None => Evaluator::Material,
        }
    }

    /// 手番側から見た評価値
    #[inline]
    pub fn evaluate(&mut self, pos: &Position) -> Value {
        match self {
            Evaluator::Material => pos.material(),
            Evaluator::Nnue(e) => e.evaluate(pos),
        }
    }

    pub fn reset(&mut self) {
        if let Evaluator::Nnue(e) = self {
            e.reset();
        }
    }

    pub fn name(&self) -> String {
        match self {
            Evaluator::Material => "material".to_string(),
            Evaluator::Nnue(e) => format!("nnue ({})", e.net.description),
        }
    }
}
