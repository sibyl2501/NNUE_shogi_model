//! 基本の型：手番・駒・升・指し手。
//!
//! 升と駒の番号の付け方は、やねうら王（GPL v3）と同じにしている。
//! - 升：`筋(0〜8) * 9 + 段(0〜8)`。1一 = 0、1九 = 8、2一 = 9、9九 = 80。
//!   同じ筋の升が連続して並ぶので、香・歩の「前」は ±1、横は ±9 になる。
//! - 駒：歩=1 香=2 桂=3 銀=4 角=5 飛=6 金=7 玉=8、成ると +8、後手は +16。
//!   「成る＝+8」「後手＝+16」がビット演算 1 回で済むのが、この並びの理由。
//!   cshogi も同じ並びなので、答え合わせのときに変換がいらない。

/// 手番。配列の添字に直接使うので usize にしている。
pub type Color = usize;
pub const BLACK: Color = 0; // 先手
pub const WHITE: Color = 1; // 後手

#[inline(always)]
pub const fn opp(c: Color) -> Color {
    c ^ 1
}

/// 升（0〜80）。配列の添字に使うので usize。
pub type Square = usize;
pub const SQ_NB: usize = 81;
pub const SQ_NONE: u8 = 255;

#[inline(always)]
pub const fn make_sq(file: usize, rank: usize) -> Square {
    file * 9 + rank
}
#[inline(always)]
pub const fn file_of(sq: Square) -> usize {
    sq / 9
}
#[inline(always)]
pub const fn rank_of(sq: Square) -> usize {
    sq % 9
}
/// 盤を180度回した升（先後を入れ替えた視点で使う）。
#[inline(always)]
pub const fn inv_sq(sq: Square) -> Square {
    80 - sq
}

/// 駒の種類（先後なし）。
pub type PieceType = u8;
pub const NO_PIECE_TYPE: PieceType = 0;
pub const PAWN: PieceType = 1;
pub const LANCE: PieceType = 2;
pub const KNIGHT: PieceType = 3;
pub const SILVER: PieceType = 4;
pub const BISHOP: PieceType = 5;
pub const ROOK: PieceType = 6;
pub const GOLD: PieceType = 7;
pub const KING: PieceType = 8;
pub const PRO_PAWN: PieceType = 9;
pub const PRO_LANCE: PieceType = 10;
pub const PRO_KNIGHT: PieceType = 11;
pub const PRO_SILVER: PieceType = 12;
pub const HORSE: PieceType = 13;
pub const DRAGON: PieceType = 14;
pub const PROMOTE: u8 = 8;

/// 持ち駒になる駒の種類（歩〜金）。持ち駒の配列は [手番][駒の種類] で、添字 0 は使わない。
pub const HAND_TYPES: [PieceType; 7] = [PAWN, LANCE, KNIGHT, SILVER, BISHOP, ROOK, GOLD];
/// 平手の駒の総数（持ち駒の上限、局面の正しさの確認に使う）。
pub const MAX_COUNT: [u8; 9] = [0, 18, 4, 4, 4, 2, 2, 4, 1];

/// 先後つきの駒。0 は空き升。
pub type Piece = u8;
pub const EMPTY: Piece = 0;
pub const WHITE_BIT: u8 = 16;

#[inline(always)]
pub const fn make_piece(c: Color, pt: PieceType) -> Piece {
    pt | ((c as u8) << 4)
}
#[inline(always)]
pub const fn color_of(pc: Piece) -> Color {
    (pc >> 4) as Color
}
#[inline(always)]
pub const fn type_of(pc: Piece) -> PieceType {
    pc & 15
}
/// 成る前の種類（持ち駒に戻すときに使う）。玉と金はそのまま。
#[inline(always)]
pub const fn raw_type(pt: PieceType) -> PieceType {
    if pt > KING {
        pt - PROMOTE
    } else {
        pt
    }
}
#[inline(always)]
pub const fn can_promote_type(pt: PieceType) -> bool {
    pt >= PAWN && pt <= ROOK
}
#[inline(always)]
pub const fn is_promoted(pt: PieceType) -> bool {
    pt > KING
}

/// 敵陣（成れる段）か。先手は 1〜3 段目（段 0〜2）、後手は 7〜9 段目（段 6〜8）。
#[inline(always)]
pub const fn in_promotion_zone(c: Color, sq: Square) -> bool {
    let r = rank_of(sq);
    if c == BLACK {
        r <= 2
    } else {
        r >= 6
    }
}

/// 手番側から見た段（0 が敵陣の一番奥）。行き所のない駒の判定に使う。
#[inline(always)]
pub const fn relative_rank(c: Color, sq: Square) -> usize {
    if c == BLACK {
        rank_of(sq)
    } else {
        8 - rank_of(sq)
    }
}

/// 指し手（16ビット）。
/// - ビット 0〜6：移動先
/// - ビット 7〜13：移動元（駒打ちのときは打つ駒の種類）
/// - ビット 14：駒打ち
/// - ビット 15：成り
///
/// 16ビットに収めるのは、置換表や教師データに小さく入れるため（やねうら王と同じ考え方）。
#[derive(Copy, Clone, PartialEq, Eq, Default, Hash, Debug)]
pub struct Move(pub u16);

impl Move {
    pub const NONE: Move = Move(0);
    /// ヌルムーブ（パス）。1→1 という実在しない手を割り当てる。
    pub const NULL: Move = Move((1 << 7) | 1);

    #[inline(always)]
    pub const fn normal(from: Square, to: Square, promote: bool) -> Move {
        Move((to as u16) | ((from as u16) << 7) | if promote { 1 << 15 } else { 0 })
    }
    #[inline(always)]
    pub const fn drop(pt: PieceType, to: Square) -> Move {
        Move((to as u16) | ((pt as u16) << 7) | (1 << 14))
    }
    #[inline(always)]
    pub const fn to(self) -> Square {
        (self.0 & 0x7f) as Square
    }
    #[inline(always)]
    pub const fn from(self) -> Square {
        ((self.0 >> 7) & 0x7f) as Square
    }
    #[inline(always)]
    pub const fn is_drop(self) -> bool {
        self.0 & (1 << 14) != 0
    }
    #[inline(always)]
    pub const fn is_promote(self) -> bool {
        self.0 & (1 << 15) != 0
    }
    #[inline(always)]
    pub const fn drop_type(self) -> PieceType {
        ((self.0 >> 7) & 0x7f) as PieceType
    }
    #[inline(always)]
    pub const fn is_some(self) -> bool {
        self.0 != 0 && self.0 != Move::NULL.0
    }

    /// USI 形式の文字列（例 "7g7f"、"8h2b+"、"P*5e"）。
    pub fn to_usi(self) -> String {
        if self.0 == 0 {
            return "none".to_string();
        }
        if self == Move::NULL {
            return "null".to_string();
        }
        let mut s = String::with_capacity(5);
        if self.is_drop() {
            s.push(PIECE_CHARS[self.drop_type() as usize]);
            s.push('*');
        } else {
            s.push_str(&sq_to_usi(self.from()));
        }
        s.push_str(&sq_to_usi(self.to()));
        if self.is_promote() {
            s.push('+');
        }
        s
    }
}

/// 駒の種類 → USI の文字（先手の大文字）。
pub const PIECE_CHARS: [char; 9] = [' ', 'P', 'L', 'N', 'S', 'B', 'R', 'G', 'K'];

pub fn sq_to_usi(sq: Square) -> String {
    let f = (b'1' + file_of(sq) as u8) as char;
    let r = (b'a' + rank_of(sq) as u8) as char;
    format!("{}{}", f, r)
}

pub fn usi_to_sq(s: &[u8]) -> Option<Square> {
    if s.len() < 2 {
        return None;
    }
    let f = s[0].wrapping_sub(b'1') as usize;
    let r = s[1].wrapping_sub(b'a') as usize;
    if f < 9 && r < 9 {
        Some(make_sq(f, r))
    } else {
        None
    }
}

pub fn char_to_piece_type(c: char) -> Option<PieceType> {
    match c.to_ascii_uppercase() {
        'P' => Some(PAWN),
        'L' => Some(LANCE),
        'N' => Some(KNIGHT),
        'S' => Some(SILVER),
        'B' => Some(BISHOP),
        'R' => Some(ROOK),
        'G' => Some(GOLD),
        'K' => Some(KING),
        _ => None,
    }
}

/// 評価値の型と特別な値。
pub type Value = i32;
pub const VALUE_ZERO: Value = 0;
pub const VALUE_DRAW: Value = 0;
pub const VALUE_MATE: Value = 32000;
pub const VALUE_INFINITE: Value = 32001;
pub const VALUE_NONE: Value = 32002;
/// 探索の最大の深さ（手数）。
pub const MAX_PLY: usize = 128;
pub const VALUE_MATE_IN_MAX_PLY: Value = VALUE_MATE - MAX_PLY as Value;
pub const VALUE_MATED_IN_MAX_PLY: Value = -VALUE_MATE_IN_MAX_PLY;
/// 評価関数が返してよい値の上限（詰みの値と混ざらないようにする）。
pub const VALUE_EVAL_MAX: Value = 20000;

#[inline(always)]
pub const fn mate_in(ply: usize) -> Value {
    VALUE_MATE - ply as Value
}
#[inline(always)]
pub const fn mated_in(ply: usize) -> Value {
    -VALUE_MATE + ply as Value
}
