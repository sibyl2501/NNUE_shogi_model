"""HalfKP 256x2-32-32 の学習用モデル（PyTorch、小数）。

エンジン（engine/src/nnue.rs）と同じ形で、学習は小数で行い、export.py で整数にしてから渡す。

- 特徴変換層は「38 個の番号の重みを足すだけ」なので EmbeddingBag（mode="sum"）で作る。
  125,388 × 256 の行列を掛けるより、ずっと速くメモリも少ない
- 手番側・相手側の視点で同じ重みを使う（先後を入れ替えても同じ評価になるように）
- factorizer（因子分解）：HalfKP は「玉の位置ごとに別の重み」なので、
  ある玉の位置で 1 回も出てこない駒の配置は学べない。そこで玉の位置によらない
  「駒だけ」（P、1,548 個）の重みも一緒に学び、書き出すときに各玉の位置の重みへ足し込む。
  棋譜の勝敗だけの少ないデータで学ぶ段階2では特に効く（やねうら王・nnue-pytorch と同じ工夫）。
  書き出した後のファイルは普通の HalfKP と同じ形なので、エンジン側は何も変えなくてよい。
- 出力はロジット（勝率 = sigmoid(出力)）。評価値 = 出力 × 600。
"""

import torch
import torch.nn as nn

from . import constants as C


class NNUE(nn.Module):
    def __init__(self, factorize=True):
        super().__init__()
        self.factorize = factorize
        self.ft = nn.EmbeddingBag(C.HALFKP_DIMS, C.FT_OUT, mode="sum")
        self.ft_bias = nn.Parameter(torch.zeros(C.FT_OUT))
        if factorize:
            self.fp = nn.EmbeddingBag(C.FE_END, C.FT_OUT, mode="sum")
        self.l1 = nn.Linear(C.L1_IN, C.L1_OUT)
        self.l2 = nn.Linear(C.L1_OUT, C.L2_OUT)
        self.out = nn.Linear(C.L2_OUT, 1)
        self.reset_parameters()

    @torch.no_grad()
    def reset_parameters(self):
        # 最初は特徴変換層の出力がだいたい 0〜1 の間（ClippedReLU の傾きがある所）に入るようにする。
        # 38 個の重みを足すので、1 個あたりは小さく
        nn.init.uniform_(self.ft.weight, -0.01, 0.01)
        self.ft_bias.fill_(0.3)
        if self.factorize:
            self.fp.weight.zero_()
        for lin in (self.l1, self.l2):
            nn.init.uniform_(lin.weight, -0.15, 0.15)
            nn.init.uniform_(lin.bias, -0.05, 0.05)
        nn.init.uniform_(self.out.weight, -0.3, 0.3)
        self.out.bias.zero_()

    def transform(self, idx, p_idx, offsets):
        a = self.ft(idx, offsets) + self.ft_bias
        if self.factorize:
            a = a + self.fp(p_idx, offsets)
        return a

    def forward(self, batch):
        """batch は dataset.to_torch が作る dict。返り値はロジット（手番側の勝ちやすさ）。"""
        us = self.transform(batch["us"], batch["us_p"], batch["offsets"])
        them = self.transform(batch["them"], batch["them_p"], batch["offsets"])
        x = torch.cat([us, them], dim=1).clamp(0.0, 1.0)
        h1 = self.l1(x).clamp(0.0, 1.0)
        h2 = self.l2(h1).clamp(0.0, 1.0)
        return self.out(h2).squeeze(1)

    @torch.no_grad()
    def clip_weights(self):
        """隠れ層の重みを 8 ビットに入る範囲（±127/64）に切る。毎回の更新の後に呼ぶ。
        学習中に切っておかないと、整数にしたときに大きく丸められて弱くなる。"""
        lim = C.HIDDEN_WEIGHT_LIMIT
        self.l1.weight.clamp_(-lim, lim)
        self.l2.weight.clamp_(-lim, lim)

    @torch.no_grad()
    def merged_ft_weight(self):
        """factorizer の「駒だけ」の重みを、各玉の位置の重みに足し込んだもの（125,388 × 256）。"""
        w = self.ft.weight.detach().clone()
        if self.factorize:
            w = w.view(81, C.FE_END, C.FT_OUT) + self.fp.weight.detach().unsqueeze(0)
            w = w.view(C.HALFKP_DIMS, C.FT_OUT)
        return w
