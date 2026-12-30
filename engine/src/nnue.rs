//! NNUE 評価関数（HalfKP 256x2-32-32）。
//!
//! ```text
//!  入力：HalfKP 特徴量 125,388 個の「ある／ない」（ある のは 38 個だけ）
//!    │  特徴変換層（両視点で同じ重み、16ビット整数）
//!    ▼
//!  手番側 256 ＋ 相手側 256 ＝ 512   ← ここを「アキュムレーター」として局面ごとに覚える
//!    │  ClippedReLU（0〜127）→ 隠れ層1（8ビット重み）
//!    ▼
//!   32 ── ClippedReLU → 隠れ層2 → 32 ── ClippedReLU → 出力層 → 評価値
//! ```
//!
//! 整数化（量子化）のきまり。学習側（Python の export.py）と必ず同じにする。
//! - 特徴変換層：小数の 1.0 を整数の 127 にする（FT_SCALE）。ClippedReLU の上限 1.0 が 127 になる。
//! - 隠れ層：重みは小数 × 64（2^WEIGHT_SHIFT）を 8ビットに。バイアスは × 127 × 64。
//!   入力（0〜127）× 重み を足した結果を 64 で割る（右シフト 6）と、また 0〜127 の尺度に戻る。
//! - 出力層：32 個しかないので、精度を落とさないよう 32ビット整数（× 1024）にした。
//!   設計案では 8ビットだったが、8ビットだと重みを ±1.68 に切り詰める必要があり、
//!   速さは何も変わらないので、ここだけ広い型にしている。
//! - 評価値 = 出力 × 600 / (1024 × 127)。勝率 = 1 / (1 + exp(-評価値/600))。
//!
//! この並び（特徴変換層を16ビット・隠れ層を8ビット、64 で割る）は
//! Stockfish / やねうら王の NNUE と同じ考え方。8ビット × 8ビットの積を 32ビットで足すのが
//! CPU の一括計算命令（NEON・SSE/AVX）で最も速いため。

use std::fs::File;
use std::io::Read;
use std::path::Path;
use std::sync::Arc;

use crate::bona::*;
use crate::position::Position;
use crate::types::*;

pub const HALFKP_DIMS: usize = 81 * FE_END; // 125,388
pub const FT_OUT: usize = 256;
pub const L1_IN: usize = FT_OUT * 2;
pub const L1_OUT: usize = 32;
pub const L2_OUT: usize = 32;

pub const ARCH_NAME: &str = "HalfKP_256x2_32_32";
pub const MAGIC: &[u8; 8] = b"SHOGINNU";
pub const FORMAT_VERSION: u32 = 1;

pub const FT_SCALE: i32 = 127;
pub const WEIGHT_SHIFT: u32 = 6;
pub const OUT_WEIGHT_SCALE: i32 = 1024;
pub const EVAL_SCALE: i32 = 600;

/// 整数化した重み一式。
pub struct Network {
    pub ft_bias: Vec<i16>,
    /// [特徴量][256]
    pub ft_weight: Vec<i16>,
    pub l1_bias: Vec<i32>,
    /// [出力32][入力512]
    pub l1_weight: Vec<i8>,
    pub l2_bias: Vec<i32>,
    /// [出力32][入力32]
    pub l2_weight: Vec<i8>,
    pub out_bias: i32,
    pub out_weight: Vec<i32>,
    /// 学習データの識別子など（ファイルの先頭に書いてある説明）
    pub description: String,
    /// ファイルのチェックサム（同じ評価関数かを見分けるのに使う）
    pub checksum: u32,
}

/// CRC-32（zlib と同じ多項式 0xEDB88320）。ファイルが途中で切れたり壊れたりしていないかの確認に使う。
/// Python 側は標準の zlib.crc32 で同じ値を速く計算できる。
static CRC_TABLE: [u32; 256] = {
    let mut t = [0u32; 256];
    let mut i = 0;
    while i < 256 {
        let mut c = i as u32;
        let mut k = 0;
        while k < 8 {
            c = if c & 1 != 0 { 0xEDB8_8320 ^ (c >> 1) } else { c >> 1 };
            k += 1;
        }
        t[i] = c;
        i += 1;
    }
    t
};

pub fn crc32(data: &[u8]) -> u32 {
    let mut c = 0xFFFF_FFFFu32;
    for &b in data {
        c = CRC_TABLE[((c ^ b as u32) & 0xff) as usize] ^ (c >> 8);
    }
    c ^ 0xFFFF_FFFF
}

struct Reader<'a> {
    buf: &'a [u8],
    pos: usize,
}

impl<'a> Reader<'a> {
    fn take(&mut self, n: usize) -> Result<&'a [u8], String> {
        if self.pos + n > self.buf.len() {
            return Err("ファイルが途中で終わっています（壊れているか、別の形のファイルです）".into());
        }
        let s = &self.buf[self.pos..self.pos + n];
        self.pos += n;
        Ok(s)
    }
    fn u32(&mut self) -> Result<u32, String> {
        Ok(u32::from_le_bytes(self.take(4)?.try_into().unwrap()))
    }
    fn i32(&mut self) -> Result<i32, String> {
        Ok(i32::from_le_bytes(self.take(4)?.try_into().unwrap()))
    }
    fn string(&mut self) -> Result<String, String> {
        let n = self.u32()? as usize;
        if n > 1 << 20 {
            return Err("見出しの文字列が長すぎます（別の形のファイルです）".into());
        }
        String::from_utf8(self.take(n)?.to_vec()).map_err(|_| "見出しの文字列が UTF-8 ではありません".to_string())
    }
    fn i16s(&mut self, n: usize) -> Result<Vec<i16>, String> {
        let b = self.take(n * 2)?;
        Ok(b.chunks_exact(2).map(|c| i16::from_le_bytes([c[0], c[1]])).collect())
    }
    fn i32s(&mut self, n: usize) -> Result<Vec<i32>, String> {
        let b = self.take(n * 4)?;
        Ok(b.chunks_exact(4).map(|c| i32::from_le_bytes(c.try_into().unwrap())).collect())
    }
    fn i8s(&mut self, n: usize) -> Result<Vec<i8>, String> {
        Ok(self.take(n)?.iter().map(|&b| b as i8).collect())
    }
}

impl Network {
    /// 評価関数ファイルを読む。形式・構造・整数化のきまりが違うファイルは、理由をつけて断る（F-06）。
    pub fn load(path: &Path) -> Result<Network, String> {
        let mut f = File::open(path).map_err(|e| format!("{} を開けません: {}", path.display(), e))?;
        let mut buf = Vec::new();
        f.read_to_end(&mut buf).map_err(|e| format!("{} を読めません: {}", path.display(), e))?;
        Network::from_bytes(&buf)
    }

    pub fn from_bytes(buf: &[u8]) -> Result<Network, String> {
        if buf.len() < 8 + 4 || &buf[0..8] != MAGIC {
            return Err("先頭の印が違います（このエンジン用の評価関数ファイルではありません）".into());
        }
        let body = &buf[..buf.len() - 4];
        let stored = u32::from_le_bytes(buf[buf.len() - 4..].try_into().unwrap());
        let mut r = Reader { buf: body, pos: 8 };
        let version = r.u32()?;
        if version != FORMAT_VERSION {
            return Err(format!("形式の版が違います（ファイル {} / エンジン {}）", version, FORMAT_VERSION));
        }
        let arch = r.string()?;
        if arch != ARCH_NAME {
            return Err(format!("構造が違います（ファイル {} / エンジン {}）", arch, ARCH_NAME));
        }
        let description = r.string()?;
        let q = [r.i32()?, r.i32()?, r.i32()?, r.i32()?];
        let expect_q = [FT_SCALE, WEIGHT_SHIFT as i32, OUT_WEIGHT_SCALE, EVAL_SCALE];
        if q != expect_q {
            return Err(format!("整数化のきまりが違います（ファイル {:?} / エンジン {:?}）", q, expect_q));
        }
        let dims = [r.u32()?, r.u32()?, r.u32()?, r.u32()?];
        let expect_d = [HALFKP_DIMS as u32, FT_OUT as u32, L1_OUT as u32, L2_OUT as u32];
        if dims != expect_d {
            return Err(format!("層の大きさが違います（ファイル {:?} / エンジン {:?}）", dims, expect_d));
        }
        // 大きさの確認を先にしてから重さのある計算をする
        let expect_len = 8 + 4 + (4 + arch.len()) + (4 + description.len()) + 16 + 16
            + FT_OUT * 2 + HALFKP_DIMS * FT_OUT * 2
            + L1_OUT * 4 + L1_OUT * L1_IN
            + L2_OUT * 4 + L2_OUT * L1_OUT
            + 4 + L2_OUT * 4;
        if body.len() != expect_len {
            return Err(format!("ファイルの大きさが違います（{} バイト、期待 {} バイト）", buf.len(), expect_len + 4));
        }
        if crc32(body) != stored {
            return Err("チェックサムが合いません（ファイルが壊れています）".into());
        }
        let ft_bias = r.i16s(FT_OUT)?;
        let ft_weight = r.i16s(HALFKP_DIMS * FT_OUT)?;
        let l1_bias = r.i32s(L1_OUT)?;
        let l1_weight = r.i8s(L1_OUT * L1_IN)?;
        let l2_bias = r.i32s(L2_OUT)?;
        let l2_weight = r.i8s(L2_OUT * L1_OUT)?;
        let out_bias = r.i32()?;
        let out_weight = r.i32s(L2_OUT)?;
        Ok(Network { ft_bias, ft_weight, l1_bias, l1_weight, l2_bias, l2_weight, out_bias, out_weight, description, checksum: stored })
    }

    /// ファイルに書く（テストと、ランダムな重みでの確認用。本番は Python の export.py が書く）。
    pub fn to_bytes(&self) -> Vec<u8> {
        let mut b = Vec::with_capacity(HALFKP_DIMS * FT_OUT * 2 + (1 << 16));
        b.extend_from_slice(MAGIC);
        b.extend_from_slice(&FORMAT_VERSION.to_le_bytes());
        for s in [ARCH_NAME, self.description.as_str()] {
            b.extend_from_slice(&(s.len() as u32).to_le_bytes());
            b.extend_from_slice(s.as_bytes());
        }
        for v in [FT_SCALE, WEIGHT_SHIFT as i32, OUT_WEIGHT_SCALE, EVAL_SCALE] {
            b.extend_from_slice(&v.to_le_bytes());
        }
        for v in [HALFKP_DIMS as u32, FT_OUT as u32, L1_OUT as u32, L2_OUT as u32] {
            b.extend_from_slice(&v.to_le_bytes());
        }
        self.ft_bias.iter().for_each(|v| b.extend_from_slice(&v.to_le_bytes()));
        self.ft_weight.iter().for_each(|v| b.extend_from_slice(&v.to_le_bytes()));
        self.l1_bias.iter().for_each(|v| b.extend_from_slice(&v.to_le_bytes()));
        self.l1_weight.iter().for_each(|v| b.push(*v as u8));
        self.l2_bias.iter().for_each(|v| b.extend_from_slice(&v.to_le_bytes()));
        self.l2_weight.iter().for_each(|v| b.push(*v as u8));
        b.extend_from_slice(&self.out_bias.to_le_bytes());
        self.out_weight.iter().for_each(|v| b.extend_from_slice(&v.to_le_bytes()));
        let h = crc32(&b);
        b.extend_from_slice(&h.to_le_bytes());
        b
    }

    /// テスト用：乱数で重みを作る。
    pub fn random(seed: u64) -> Network {
        let mut rng = crate::rng::Rng::new(seed);
        let mut r = |lo: i32, hi: i32| lo + (rng.next_u64() % (hi - lo + 1) as u64) as i32;
        Network {
            ft_bias: (0..FT_OUT).map(|_| r(-20, 60) as i16).collect(),
            ft_weight: (0..HALFKP_DIMS * FT_OUT).map(|_| r(-12, 12) as i16).collect(),
            l1_bias: (0..L1_OUT).map(|_| r(-3000, 3000)).collect(),
            l1_weight: (0..L1_OUT * L1_IN).map(|_| r(-20, 20) as i8).collect(),
            l2_bias: (0..L2_OUT).map(|_| r(-3000, 3000)).collect(),
            l2_weight: (0..L2_OUT * L1_OUT).map(|_| r(-40, 40) as i8).collect(),
            out_bias: r(-5000, 5000),
            out_weight: (0..L2_OUT).map(|_| r(-3000, 3000)).collect(),
            description: format!("random seed={}", seed),
            checksum: 0,
        }
    }

    #[inline(always)]
    fn ft_row(&self, f: usize) -> &[i16; FT_OUT] {
        self.ft_weight[f * FT_OUT..(f + 1) * FT_OUT].try_into().unwrap()
    }
}

/// HalfKP の特徴量の番号：視点 p の「玉の位置 × BonaPiece」。
/// 後手の視点では盤を180度回して先後を入れ替えるので、玉の升も駒の番号も反転する。
#[inline(always)]
pub fn halfkp_index(p: Color, king_sq: Square, bp_black_view: BonaPiece) -> usize {
    if p == BLACK {
        king_sq * FE_END + bp_black_view as usize
    } else {
        inv_sq(king_sq) * FE_END + FLIP_BP[bp_black_view as usize] as usize
    }
}

/// 局面にある特徴量（先手から見た BonaPiece）をすべて並べる。平手の駒なら必ず 38 個。
pub fn active_bona_pieces(pos: &Position, out: &mut Vec<BonaPiece>) {
    out.clear();
    for sq in 0..81 {
        let pc = pos.board[sq];
        if pc != EMPTY && type_of(pc) != KING {
            out.push(board_bp(pc, sq));
        }
    }
    for c in 0..2 {
        for &pt in HAND_TYPES.iter() {
            for i in 0..pos.hand[c][pt as usize] {
                out.push(hand_bp(c, pt, i));
            }
        }
    }
}

/// 視点 p から見た HalfKP の特徴量の番号（小さい順）。Python 側との照合に使う。
pub fn active_features(pos: &Position, p: Color) -> Vec<usize> {
    let mut bps = Vec::new();
    active_bona_pieces(pos, &mut bps);
    let mut v: Vec<usize> = bps.iter().map(|&bp| halfkp_index(p, pos.king_sq[p], bp)).collect();
    v.sort();
    v
}

/// 特徴変換層の出力（256 × 2 視点）を局面ごとに覚えておく場所。
/// serial は「どの局面のために計算したか」の印。局面ごとに違う番号（StateInfo::serial）と比べ、
/// 一致すれば計算済み。こうすると、兄弟の局面の古い値を誤って使うことがない。
#[derive(Clone)]
#[repr(C, align(64))]
pub struct Accumulator {
    pub v: [[i16; FT_OUT]; 2],
    pub serial: [u64; 2],
}

impl Default for Accumulator {
    fn default() -> Self {
        Accumulator { v: [[0; FT_OUT]; 2], serial: [u64::MAX; 2] }
    }
}

pub struct NnueEval {
    pub net: Arc<Network>,
    acc: Vec<Accumulator>,
    bps: Vec<BonaPiece>,
    /// 差分で何手前までさかのぼるか（これより遠いなら一から計算した方が速い）
    max_back: usize,
}

impl NnueEval {
    pub fn new(net: Arc<Network>) -> NnueEval {
        NnueEval { net, acc: vec![Accumulator::default(); 256], bps: Vec::with_capacity(40), max_back: 8 }
    }

    /// 計算済みの印をすべて消す（新しい探索を始めるとき）
    pub fn reset(&mut self) {
        for a in self.acc.iter_mut() {
            a.serial = [u64::MAX; 2];
        }
    }

    /// 一から計算する（玉が動いたとき・さかのぼれないとき）
    fn refresh(&mut self, pos: &Position, idx: usize, p: Color) {
        active_bona_pieces(pos, &mut self.bps);
        let net = &*self.net;
        let ksq = pos.king_sq[p];
        let a = &mut self.acc[idx].v[p];
        a.copy_from_slice(&net.ft_bias);
        for &bp in self.bps.iter() {
            let w = net.ft_row(halfkp_index(p, ksq, bp));
            for i in 0..FT_OUT {
                a[i] = a[i].wrapping_add(w[i]);
            }
        }
        self.acc[idx].serial[p] = pos.states[idx].serial;
    }

    /// 視点 p のアキュムレーターを用意する。計算済みの祖先が近くにあれば、そこから差分で進める。
    fn update(&mut self, pos: &Position, idx: usize, p: Color) {
        let states = &pos.states;
        if self.acc[idx].serial[p] == states[idx].serial {
            return;
        }
        // 計算済みの祖先を探す。途中で p の玉が動いていたら差分では進められない。
        let mut base = None;
        let mut j = idx;
        while j > 0 && idx - j < self.max_back {
            if states[j].dirty.king_moved[p] {
                break;
            }
            if self.acc[j - 1].serial[p] == states[j - 1].serial {
                base = Some(j - 1);
                break;
            }
            j -= 1;
        }
        let Some(base) = base else {
            self.refresh(pos, idx, p);
            return;
        };
        let net = &*self.net;
        let ksq = pos.king_sq[p];
        for k in base + 1..=idx {
            let (before, after) = self.acc.split_at_mut(k);
            let prev = &before[k - 1].v[p];
            let cur = &mut after[0].v[p];
            cur.copy_from_slice(prev);
            let d = &states[k].dirty;
            for r in 0..d.n_removed as usize {
                let w = net.ft_row(halfkp_index(p, ksq, d.removed[r]));
                for i in 0..FT_OUT {
                    cur[i] = cur[i].wrapping_sub(w[i]);
                }
            }
            for a in 0..d.n_added as usize {
                let w = net.ft_row(halfkp_index(p, ksq, d.added[a]));
                for i in 0..FT_OUT {
                    cur[i] = cur[i].wrapping_add(w[i]);
                }
            }
            after[0].serial[p] = states[k].serial;
        }
    }

    /// 手番側から見た評価値。
    pub fn evaluate(&mut self, pos: &Position) -> Value {
        let idx = pos.state_index();
        if self.acc.len() <= idx {
            self.acc.resize(idx + 64, Accumulator::default());
        }
        self.update(pos, idx, BLACK);
        self.update(pos, idx, WHITE);
        forward(&self.net, &self.acc[idx], pos.side_to_move())
    }

    /// 差分を使わず一から計算した評価値（差分計算のテスト用）。
    pub fn evaluate_full(&self, pos: &Position) -> Value {
        let mut acc = Accumulator::default();
        let mut bps = Vec::new();
        active_bona_pieces(pos, &mut bps);
        for p in 0..2 {
            let a = &mut acc.v[p];
            a.copy_from_slice(&self.net.ft_bias);
            for &bp in bps.iter() {
                let w = self.net.ft_row(halfkp_index(p, pos.king_sq[p], bp));
                for i in 0..FT_OUT {
                    a[i] = a[i].wrapping_add(w[i]);
                }
            }
        }
        forward(&self.net, &acc, pos.side_to_move())
    }

    /// 今の局面のアキュムレーター（テスト用）
    pub fn accumulator(&mut self, pos: &Position) -> [[i16; FT_OUT]; 2] {
        let _ = self.evaluate(pos);
        self.acc[pos.state_index()].v
    }
}

/// 隠れ層から出力まで。アキュムレーターが用意できていれば、ここは毎回ふつうに計算する。
fn forward(net: &Network, acc: &Accumulator, stm: Color) -> Value {
    // ClippedReLU：0〜127 に切る。手番側を先に並べる（手番側から見た評価にするため）
    let mut x = [0u8; L1_IN];
    let (us, them) = (&acc.v[stm], &acc.v[opp(stm)]);
    for i in 0..FT_OUT {
        x[i] = us[i].clamp(0, 127) as u8;
        x[FT_OUT + i] = them[i].clamp(0, 127) as u8;
    }
    let mut h1 = [0u8; L1_OUT];
    for o in 0..L1_OUT {
        let w: &[i8; L1_IN] = net.l1_weight[o * L1_IN..(o + 1) * L1_IN].try_into().unwrap();
        let mut s = 0i32;
        for i in 0..L1_IN {
            s += w[i] as i32 * x[i] as i32;
        }
        h1[o] = ((s + net.l1_bias[o]) >> WEIGHT_SHIFT).clamp(0, 127) as u8;
    }
    let mut h2 = [0u8; L2_OUT];
    for o in 0..L2_OUT {
        let w: &[i8; L1_OUT] = net.l2_weight[o * L1_OUT..(o + 1) * L1_OUT].try_into().unwrap();
        let mut s = 0i32;
        for i in 0..L1_OUT {
            s += w[i] as i32 * h1[i] as i32;
        }
        h2[o] = ((s + net.l2_bias[o]) >> WEIGHT_SHIFT).clamp(0, 127) as u8;
    }
    let mut out = net.out_bias as i64;
    for i in 0..L2_OUT {
        out += net.out_weight[i] as i64 * h2[i] as i64;
    }
    // 床関数の割り算（Python の // と同じ）にして、学習側の確認ツールと完全に一致させる
    let v = (out * EVAL_SCALE as i64).div_euclid((OUT_WEIGHT_SCALE * FT_SCALE) as i64);
    (v as Value).clamp(-VALUE_EVAL_MAX, VALUE_EVAL_MAX)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::movegen::GenType;
    use crate::rng::Rng;

    fn random_net() -> Arc<Network> {
        Arc::new(Network::random(12345))
    }

    #[test]
    fn startpos_has_38_features() {
        let pos = Position::startpos();
        assert_eq!(active_features(&pos, BLACK).len(), 38);
        assert_eq!(active_features(&pos, WHITE).len(), 38);
    }

    #[test]
    fn incremental_equals_full() {
        // ランダムに指し進めながら、差分で更新した値と一から計算した値が毎手一致するか
        let net = random_net();
        let mut ev = NnueEval::new(net);
        let mut rng = Rng::new(7);
        for _game in 0..30 {
            let mut pos = Position::startpos();
            ev.reset();
            let mut stack = Vec::new();
            for _ply in 0..150 {
                let moves = pos.legal_moves(GenType::All);
                if moves.is_empty() {
                    break;
                }
                // ときどき戻して、兄弟の局面を評価する（古い値を使わないかの確認）
                if !stack.is_empty() && rng.next_u64() % 5 == 0 {
                    let m = stack.pop().unwrap();
                    pos.undo_move(m);
                }
                let moves = pos.legal_moves(GenType::All);
                let m = moves[(rng.next_u64() % moves.len() as u64) as usize];
                pos.do_move(m);
                stack.push(m);
                let a = ev.evaluate(&pos);
                let b = ev.evaluate_full(&pos);
                assert_eq!(a, b, "差分と一から計算した評価値が違う: {}", pos.sfen());
            }
        }
    }

    #[test]
    fn flip_symmetry() {
        // 先後を入れ替えて盤を回した局面は、手番側から見た評価値が同じになる
        let net = random_net();
        let ev = NnueEval::new(net);
        let mut rng = Rng::new(99);
        let mut pos = Position::startpos();
        for _ in 0..120 {
            let moves = pos.legal_moves(GenType::All);
            if moves.is_empty() {
                break;
            }
            pos.do_move(moves[(rng.next_u64() % moves.len() as u64) as usize]);
            let f = pos.flipped();
            assert_eq!(ev.evaluate_full(&pos), ev.evaluate_full(&f), "{}", pos.sfen());
        }
    }

    #[test]
    fn crc32_matches_zlib() {
        // zlib.crc32(b"123456789") = 0xCBF43926（CRC-32 の標準の確認値）
        assert_eq!(crc32(b"123456789"), 0xCBF4_3926);
    }

    #[test]
    fn file_roundtrip_and_rejects() {
        let net = Network::random(1);
        let bytes = net.to_bytes();
        let back = Network::from_bytes(&bytes).unwrap();
        assert_eq!(back.l1_weight, net.l1_weight);
        assert_eq!(back.description, net.description);
        // 1バイト壊すとチェックサムで断る
        let mut broken = bytes.clone();
        let n = broken.len();
        broken[n / 2] ^= 1;
        assert!(Network::from_bytes(&broken).err().unwrap().contains("チェックサム"));
        // 先頭の印が違う
        let mut other = bytes.clone();
        other[0] = b'X';
        assert!(Network::from_bytes(&other).is_err());
        // 途中で切れている
        assert!(Network::from_bytes(&bytes[..1000]).is_err());
    }
}
