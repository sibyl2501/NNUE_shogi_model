//! 時間管理：持ち時間・秒読み・フィッシャーから、1手に使う時間を決める。
//!
//! 2つの時間を決める。
//! - optimum（目安）：反復深化で 1 段読み終えたとき、これを過ぎていたら次の段に進まない
//! - maximum（上限）：読んでいる途中でも、これを過ぎたら必ず止める
//! 持ち時間が残っているときは「次の段を読み切れそうにないなら始めない」ことで、時間を後の手に残す。
//! 秒読みだけのときと movetime では、残しても後で使えないので、目安を上限と同じにして最後まで読む
//! （途中で止めても、それまでに読み終えた手の中から最善手を返せる）。

use crate::types::*;

#[derive(Clone, Debug, Default)]
pub struct Limits {
    /// 残り時間 [先手, 後手]（ミリ秒）
    pub time: [u64; 2],
    /// 1手ごとの加算（フィッシャー）
    pub inc: [u64; 2],
    pub byoyomi: u64,
    /// 1手の思考時間を直接指定（go movetime）
    pub movetime: u64,
    pub depth: Option<i32>,
    pub nodes: Option<u64>,
    pub infinite: bool,
}

impl Limits {
    pub fn uses_time(&self) -> bool {
        !self.infinite
            && (self.movetime > 0 || self.byoyomi > 0 || self.time[0] > 0 || self.time[1] > 0 || self.inc[0] > 0 || self.inc[1] > 0)
    }
}

/// 1手に使いたい時間のうち、これだけ（%）過ぎていたら次の段を始めない（読み切れないことが多いため）。
const NEXT_DEPTH_PERCENT: u64 = 55;

/// (目安, 上限)（ミリ秒）。network_delay は GUI との通信の遅れを見込んで、上限から引く分。
pub fn allocate(l: &Limits, us: Color, game_ply: u32, network_delay: u64) -> (u64, u64) {
    if l.movetime > 0 {
        return (l.movetime, l.movetime);
    }
    let remain = l.time[us];
    let inc = l.inc[us];
    let byo = l.byoyomi;
    if remain == 0 {
        let t = (byo + inc).saturating_sub(network_delay).max(10);
        // 秒読みだけなら、使わなければ消える時間なので最後まで使う。加算は残せば次の手に回せる
        let opt = if inc == 0 { t } else { t * NEXT_DEPTH_PERCENT / 100 };
        return (opt, t);
    }
    // 終局までの手数をざっくり見積もる（序盤は多め、終盤は少なめ）
    let moves_to_go = (60u64.saturating_sub(game_ply as u64 / 4)).max(20);
    let mut opt = remain / moves_to_go + inc * 4 / 5 + byo;
    // 上限：残りの 1/4 ＋ 秒読み・加算。ただし時間切れにならないように残りを超えない
    let hard = (remain + byo).saturating_sub(network_delay).max(10);
    let mut max = (remain / 4 + inc + byo).min(hard);
    if byo > 0 {
        // 秒読みがあるなら、秒読みの分は使い切ってよい
        opt = opt.max(byo.saturating_sub(network_delay));
    }
    max = max.max(10);
    opt = opt.min(max).max(5);
    (opt * NEXT_DEPTH_PERCENT / 100, max)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn byoyomi_only() {
        let l = Limits { byoyomi: 1000, ..Default::default() };
        assert_eq!(allocate(&l, BLACK, 1, 100), (900, 900));
    }

    #[test]
    fn movetime_uses_all() {
        let l = Limits { movetime: 500, ..Default::default() };
        assert_eq!(allocate(&l, BLACK, 1, 100), (500, 500));
    }

    #[test]
    fn saves_time_that_can_be_used_later() {
        // 持ち時間や加算は後の手に回せるので、上限より早く次の段をあきらめる
        for l in [
            Limits { time: [60_000, 60_000], ..Default::default() },
            Limits { time: [60_000, 60_000], byoyomi: 1000, ..Default::default() },
            Limits { inc: [1000, 1000], ..Default::default() },
        ] {
            let (opt, max) = allocate(&l, BLACK, 1, 100);
            assert!(opt < max, "{:?}: {} {}", l, opt, max);
        }
    }

    #[test]
    fn never_exceeds_remaining() {
        let l = Limits { time: [300, 300], ..Default::default() };
        let (opt, max) = allocate(&l, BLACK, 100, 100);
        assert!(max <= 200 && opt <= max);
    }
}
