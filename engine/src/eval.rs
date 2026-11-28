//! 評価関数の切り替え：駒の点数（段階1・ファイルがないとき）か NNUE か。

use std::sync::Arc;

use crate::nnue::{Network, NnueEval};
use crate::position::Position;
use crate::types::*;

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
