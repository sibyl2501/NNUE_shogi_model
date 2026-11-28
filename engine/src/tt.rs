//! 置換表：一度読んだ局面の結果を覚えておく表。
//!
//! 別の手順で同じ局面になったら、読んだ結果（評価値・最善手・どこまで深く読んだか）を使い回す。
//! 1 項目 10 バイトを 3 つまとめて 32 バイト（CPU のキャッシュの 1/2 行）にしている。
//! 同じ場所に入る局面がぶつかったら、浅い・古いものから上書きする。
//! これは Stockfish・やねうら王と同じ作りで、メモリを少なく、読み出しを速くするための形。

use crate::types::*;

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum Bound {
    None = 0,
    /// 本当の値はこれ以下（どの手も alpha を超えなかった）
    Upper = 1,
    /// 本当の値はこれ以上（beta を超えて打ち切った）
    Lower = 2,
    Exact = 3,
}

#[derive(Clone, Copy, Default)]
#[repr(C)]
pub struct TTEntry {
    key16: u16,
    mv: u16,
    value: i16,
    eval: i16,
    depth: i8,
    /// 上位 6 ビット：世代（何回目の探索か）、下位 2 ビット：Bound
    gen_bound: u8,
}

impl TTEntry {
    pub fn mv(&self) -> Move {
        Move(self.mv)
    }
    pub fn depth(&self) -> i32 {
        self.depth as i32
    }
    pub fn bound(&self) -> Bound {
        match self.gen_bound & 3 {
            1 => Bound::Upper,
            2 => Bound::Lower,
            3 => Bound::Exact,
            _ => Bound::None,
        }
    }
    pub fn eval(&self) -> Value {
        self.eval as Value
    }
    /// 置換表の値を、今の局面から見た値に戻す（詰みまでの手数を直す）
    pub fn value(&self, ply: usize) -> Value {
        value_from_tt(self.value as Value, ply)
    }
}

#[derive(Clone, Copy, Default)]
#[repr(C, align(32))]
struct Cluster {
    e: [TTEntry; 3],
    _pad: [u8; 2],
}

pub struct TranspositionTable {
    table: Vec<Cluster>,
    generation: u8,
}

/// 詰みの値は「今の局面から何手で詰むか」なので、置換表には「その局面から何手か」に直して入れる
fn value_to_tt(v: Value, ply: usize) -> Value {
    if v >= VALUE_MATE_IN_MAX_PLY {
        v + ply as Value
    } else if v <= VALUE_MATED_IN_MAX_PLY {
        v - ply as Value
    } else {
        v
    }
}

fn value_from_tt(v: Value, ply: usize) -> Value {
    if v >= VALUE_MATE_IN_MAX_PLY {
        v - ply as Value
    } else if v <= VALUE_MATED_IN_MAX_PLY {
        v + ply as Value
    } else {
        v
    }
}

impl TranspositionTable {
    pub fn new(mb: usize) -> TranspositionTable {
        let n = (mb.max(1) * 1024 * 1024 / std::mem::size_of::<Cluster>()).max(1);
        TranspositionTable { table: vec![Cluster::default(); n], generation: 0 }
    }

    pub fn resize(&mut self, mb: usize) {
        *self = TranspositionTable::new(mb);
    }

    pub fn clear(&mut self) {
        for c in self.table.iter_mut() {
            *c = Cluster::default();
        }
        self.generation = 0;
    }

    /// 新しい探索を始めるたびに世代を進める（古い項目を上書きしやすくするため）
    pub fn new_search(&mut self) {
        self.generation = self.generation.wrapping_add(4);
    }

    #[inline(always)]
    fn index(&self, key: u64) -> usize {
        // 掛け算で 0〜n-1 に広げる（割り算より速い）
        ((key as u128 * self.table.len() as u128) >> 64) as usize
    }

    /// 局面を探す。見つかればその項目を返す。
    pub fn probe(&self, key: u64) -> Option<TTEntry> {
        let c = &self.table[self.index(key)];
        let k16 = key as u16;
        for e in c.e.iter() {
            if e.key16 == k16 && e.gen_bound & 3 != 0 {
                return Some(*e);
            }
        }
        None
    }

    pub fn store(&mut self, key: u64, value: Value, bound: Bound, depth: i32, mv: Move, eval: Value, ply: usize) {
        let gen = self.generation;
        let idx = self.index(key);
        let c = &mut self.table[idx];
        let k16 = key as u16;
        // 同じ局面があればそこ、なければ「浅くて古い」ものを選んで上書きする
        let mut replace = 0;
        let mut worst = i32::MAX;
        for (i, e) in c.e.iter().enumerate() {
            if e.key16 == k16 || e.gen_bound & 3 == 0 {
                replace = i;
                break;
            }
            let age = (gen.wrapping_sub(e.gen_bound & !3) >> 2) as i32;
            let score = e.depth as i32 - 8 * age;
            if score < worst {
                worst = score;
                replace = i;
            }
        }
        let e = &mut c.e[replace];
        // 同じ局面で、浅い読みの結果が深い読みの結果を消さないようにする（最善手だけは更新する）
        if e.key16 == k16 && e.gen_bound & 3 != 0 && bound != Bound::Exact && depth + 2 < e.depth as i32 && (e.gen_bound & !3) == gen {
            if mv.is_some() {
                e.mv = mv.0;
            }
            return;
        }
        if mv.is_some() || e.key16 != k16 {
            e.mv = mv.0;
        }
        e.key16 = k16;
        e.value = value_to_tt(value, ply).clamp(-32767, 32767) as i16;
        e.eval = eval.clamp(-32767, 32767) as i16;
        e.depth = depth.clamp(-100, 127) as i8;
        e.gen_bound = gen | bound as u8;
    }

    /// 置換表の使用率（千分率）。USI の info hashfull に出す。
    pub fn hashfull(&self) -> u32 {
        let n = self.table.len().min(1000);
        let mut used = 0;
        for c in self.table[..n].iter() {
            for e in c.e.iter() {
                if e.gen_bound & 3 != 0 && (e.gen_bound & !3) == self.generation {
                    used += 1;
                }
            }
        }
        (used * 1000 / (n * 3).max(1)) as u32
    }
}
