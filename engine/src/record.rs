//! 学習用の局面ファイルの 1 件（104 バイト固定長）。Python の src/nnue/records.py と同じ形。
//!
//! 固定長にするのは、何千万件あっても「n 件目は n × 104 バイト目から」とすぐ読めるため
//! （SQLite では数千万局面を速く読めない）。局面は SFEN 文字列ではなく盤の配列のまま入れる。
//! SFEN を毎回読み直すより速く、Python 側でも numpy でまとめて特徴量にできる。
//!
//! ```text
//! 位置  大きさ  中身
//!   0    81    盤（升 0〜80 の駒番号。エンジンと同じ番号の付け方）
//!  81    14    持ち駒 [先手, 後手] × [歩 香 桂 銀 金 角 飛]（cshogi の pieces_in_hand と同じ並び）
//!  95     1    手番（0 = 先手、1 = 後手）
//!  96     2    手数（u16）
//!  98     2    探索の評価値（i16、手番側から見た値。flags の bit0 が 0 なら使わない）
//! 100     2    指した手／最善手（u16、エンジンの指し手の形）
//! 102     1    勝敗（i8、手番側から見て 勝ち=1 引き分け=0 負け=-1）
//! 103     1    flags: bit0 評価値あり / bit1 王手がかかっている / bit2 直前の手が駒取り / bit3 最善手が駒取り
//!              bit4 評価値の欄が「勝敗の平均 × 10000」（棋譜の変換で付く。エンジンは使わない）
//! ```

use crate::position::Position;
use crate::types::*;

pub const RECORD_SIZE: usize = 104;
pub const RECORD_HAND_ORDER: [PieceType; 7] = [PAWN, LANCE, KNIGHT, SILVER, GOLD, BISHOP, ROOK];

pub const FLAG_HAS_SCORE: u8 = 1;
pub const FLAG_IN_CHECK: u8 = 2;
pub const FLAG_LAST_CAPTURE: u8 = 4;
pub const FLAG_BEST_CAPTURE: u8 = 8;

#[derive(Clone, Copy, Debug)]
pub struct Record {
    pub board: [u8; 81],
    pub hand: [[u8; 7]; 2],
    pub stm: u8,
    pub ply: u16,
    pub score: i16,
    pub mv: u16,
    pub result: i8,
    pub flags: u8,
}

impl Record {
    pub fn from_position(pos: &Position, score: Option<Value>, mv: Move) -> Record {
        let mut board = [0u8; 81];
        for (sq, b) in board.iter_mut().enumerate() {
            *b = pos.piece_on(sq);
        }
        let mut hand = [[0u8; 7]; 2];
        for c in 0..2 {
            for (i, &pt) in RECORD_HAND_ORDER.iter().enumerate() {
                hand[c][i] = pos.hand_count(c, pt);
            }
        }
        let mut flags = 0;
        if score.is_some() {
            flags |= FLAG_HAS_SCORE;
        }
        if pos.in_check() {
            flags |= FLAG_IN_CHECK;
        }
        if pos.captured_piece() != EMPTY {
            flags |= FLAG_LAST_CAPTURE;
        }
        if mv.is_some() && !mv.is_drop() && pos.piece_on(mv.to()) != EMPTY {
            flags |= FLAG_BEST_CAPTURE;
        }
        Record {
            board,
            hand,
            stm: pos.side_to_move() as u8,
            ply: pos.game_ply().min(u16::MAX as u32) as u16,
            score: score.unwrap_or(0).clamp(-32767, 32767) as i16,
            mv: mv.0,
            result: 0,
            flags,
        }
    }

    pub fn to_bytes(&self) -> [u8; RECORD_SIZE] {
        let mut b = [0u8; RECORD_SIZE];
        b[..81].copy_from_slice(&self.board);
        b[81..88].copy_from_slice(&self.hand[0]);
        b[88..95].copy_from_slice(&self.hand[1]);
        b[95] = self.stm;
        b[96..98].copy_from_slice(&self.ply.to_le_bytes());
        b[98..100].copy_from_slice(&self.score.to_le_bytes());
        b[100..102].copy_from_slice(&self.mv.to_le_bytes());
        b[102] = self.result as u8;
        b[103] = self.flags;
        b
    }

    pub fn from_bytes(b: &[u8]) -> Record {
        let mut board = [0u8; 81];
        board.copy_from_slice(&b[..81]);
        let mut hand = [[0u8; 7]; 2];
        hand[0].copy_from_slice(&b[81..88]);
        hand[1].copy_from_slice(&b[88..95]);
        Record {
            board,
            hand,
            stm: b[95],
            ply: u16::from_le_bytes([b[96], b[97]]),
            score: i16::from_le_bytes([b[98], b[99]]),
            mv: u16::from_le_bytes([b[100], b[101]]),
            result: b[102] as i8,
            flags: b[103],
        }
    }

    pub fn to_position(&self) -> Result<Position, String> {
        let mut hand = [[0u8; 8]; 2];
        for c in 0..2 {
            for (i, &pt) in RECORD_HAND_ORDER.iter().enumerate() {
                hand[c][pt as usize] = self.hand[c][i];
            }
        }
        Position::from_parts(self.board, hand, self.stm as usize & 1, self.ply.max(1) as u32)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn roundtrip() {
        let pos = Position::from_sfen("l6nl/1r2g1gk1/2n1spsp1/p1pp2p1p/1p2P2P1/P1PS1PP1P/1PSG2N2/2GB5/LN1K4L w BPp 51").unwrap();
        let r = Record::from_position(&pos, Some(-123), Move::NONE);
        let b = r.to_bytes();
        let r2 = Record::from_bytes(&b);
        assert_eq!(r2.score, -123);
        assert_eq!(r2.to_position().unwrap().sfen(), pos.sfen());
    }
}
