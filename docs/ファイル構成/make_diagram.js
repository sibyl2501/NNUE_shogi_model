// ファイル同士の「データ」と「命令」の関係を、人物相関図のように 1 枚の pptx に描く。
// 実行：node make_diagram.js  → ファイル相関図.pptx
// 箱・矢印・文字はすべて PowerPoint の図形なので、あとから動かしたり直したりできる。
// pptxgenjs は ~/claude_pptx_making/node_modules のものを使う（別の場所なら下の require を書き換える）。
// PDF は、できた pptx を PowerPoint で開き「ファイル → エクスポート → PDF」で書き出したもの。
const path = require("path");
const PptxGenJS = require(path.join(process.env.HOME, "claude_pptx_making/node_modules/pptxgenjs"));

const pptx = new PptxGenJS();
pptx.defineLayout({ name: "A4L", width: 11.69, height: 8.27 });
pptx.layout = "A4L";
const s = pptx.addSlide();
s.background = { color: "FFFFFF" };
const FONT = "Hiragino Sans";

// ---- 色 ----
const C = {
  ink: "1F2937", sub: "4B5563",
  app: "2E7D5B", appBg: "EEF7F2",
  py: "1D6FA5", pyBg: "EDF4FB",
  eng: "5B4BA6", engBg: "F2F0FA",
  data: "B45F06", dataBg: "FFF3DF",
  ext: "6B7280", extBg: "F3F4F6",
  cmd: "374151", flow: "E08A00", usi: "C0262D",
};

// ---- 格子（インチ）：7 列 × 6 行 ----
const W = 1.2, H = 0.64;
const X = { A: 0.45, B: 2.07, C: 3.78, D: 5.36, X: 6.93, E: 8.55, F: 10.17 };
const Y = [null, 1.55, 2.47, 3.39, 4.31, 5.23, 6.15];
const LANE = { ab1: 1.76, ab2: 1.88, ab3: 1.98, ap1: 3.44, ap2: 3.53, xe: 8.36, ef: 9.96, right: 11.45, bottom: 7.08 };

const N = {};
function node(id, col, row, kind, title, sub, o = {}) {
  N[id] = { id, x: o.x ?? X[col], y: o.y ?? Y[row], w: o.w ?? W, h: o.h ?? H, kind, title, sub };
}
// 箱の辺の上の点：side = l / r / t / b、f = 0〜1（左から・上から）
function P(id, side, f = 0.5) {
  const n = N[id];
  if (side === "l") return [n.x, n.y + n.h * f];
  if (side === "r") return [n.x + n.w, n.y + n.h * f];
  if (side === "t") return [n.x + n.w * f, n.y];
  return [n.x + n.w * f, n.y + n.h];
}

// ---- 描画の部品 ----
function region(x, y, w, h, color, bg, label) {
  s.addShape(pptx.ShapeType.roundRect, { x, y, w, h, rectRadius: 0.08, fill: { color: bg }, line: { color, width: 1 } });
  s.addText(label, { x: x + 0.02, y: y - 0.25, w, h: 0.22, fontFace: FONT, fontSize: 9.5, bold: true, color, margin: 0, valign: "bottom" });
}

function drawNode(n) {
  const [lc, fc] = { app: [C.app, "FFFFFF"], py: [C.py, "FFFFFF"], eng: [C.eng, "FFFFFF"], data: [C.data, C.dataBg], ext: [C.ext, C.extBg] }[n.kind];
  const shape = n.kind === "data" ? pptx.ShapeType.flowChartDocument : n.kind === "ext" ? pptx.ShapeType.flowChartMagneticDisk : pptx.ShapeType.roundRect;
  const round = shape === pptx.ShapeType.roundRect ? { rectRadius: 0.06 } : {};
  s.addShape(shape, { x: n.x, y: n.y, w: n.w, h: n.h, ...round, fill: { color: fc }, line: { color: lc, width: 1.5 } });
  const top = n.kind === "ext" ? n.h * 0.18 : 0;
  const bodyH = (n.kind === "data" ? n.h * 0.84 : n.h) - top;
  s.addText([
    { text: n.title, options: { bold: true, fontSize: 7.5, color: lc, breakLine: true } },
    { text: n.sub, options: { fontSize: 6.3, color: C.sub } },
  ], { x: n.x + 0.03, y: n.y + top, w: n.w - 0.06, h: bodyH, fontFace: FONT, align: "center", valign: "middle", margin: 0, lineSpacingMultiple: 0.92 });
}

const STY = {
  cmd: { color: C.cmd, width: 1.1, dash: "solid" },
  flow: { color: C.flow, width: 1.9, dash: "solid" },
  usi: { color: C.usi, width: 2.6, dash: "solid" },
  launch: { color: C.cmd, width: 1.1, dash: "dash" },
};
function seg(p, q, st, begin, end) {
  const dx = q[0] - p[0], dy = q[1] - p[1];
  s.addShape(pptx.ShapeType.line, {
    x: Math.min(p[0], q[0]), y: Math.min(p[1], q[1]), w: Math.abs(dx), h: Math.abs(dy), flipH: dx < 0, flipV: dy < 0,
    line: { color: st.color, width: st.width, dashType: st.dash, ...(begin ? { beginArrowType: "triangle" } : {}), ...(end ? { endArrowType: "triangle" } : {}) },
  });
}
// 折れ線：最後の点に矢じり。both なら最初の点にも
function wire(kind, pts, o = {}) {
  for (let i = 0; i < pts.length - 1; i++) seg(pts[i], pts[i + 1], STY[kind], o.both && i === 0, o.end !== false && i === pts.length - 2);
}
const labels = [];
function label(text, x, y, kind, o = {}) {
  labels.push({ text, x, y, color: kind === "flow" ? C.data : kind === "usi" ? C.usi : C.cmd, ...o });
}
function drawLabel(l) {
  const lines = l.text.split("\n");
  const len = Math.max(...lines.map((t) => [...t].reduce((a, ch) => a + (ch.charCodeAt(0) < 128 ? 0.56 : 1), 0)));
  const w = l.w || len * 0.092 + 0.08;
  const x0 = l.align === "left" ? l.x : l.x - w / 2;
  const h = 0.14 * lines.length + 0.03;
  s.addText(l.text, { x: x0, y: l.y - h / 2, w, h, fontFace: FONT, fontSize: 6.3, color: l.color, bold: true, align: l.align || "center", valign: "middle", margin: 0, fill: { color: l.bg || "FFFFFF" }, lineSpacingMultiple: 0.9 });
}

// ======================= 中身 =======================
s.addText("ファイル相関図：データと命令はどう流れるか", { x: 0.32, y: 0.2, w: 8.3, h: 0.46, fontFace: FONT, fontSize: 20, bold: true, color: C.ink, margin: 0 });
s.addText("主なファイルが、だれに何を渡し（データ）、だれに何をさせているか（命令）。箱は1つのファイルか、役割の近いファイルのまとまり",
  { x: 0.32, y: 0.7, w: 8.4, h: 0.22, fontFace: FONT, fontSize: 8.5, color: C.sub, margin: 0 });

// 凡例
const LX = 8.95, LY = 0.2;
s.addShape(pptx.ShapeType.roundRect, { x: LX - 0.1, y: LY - 0.06, w: 2.6, h: 0.9, rectRadius: 0.05, fill: { color: "FFFFFF" }, line: { color: "D1D5DB", width: 0.75 } });
[["usi", "USI の会話（命令と返事が行き来する）"], ["cmd", "命令（呼ぶ・設定する・読ませる）"], ["launch", "別のプログラムとして起動する"], ["flow", "データ（ファイル・値）が流れる"]].forEach(([k, t], i) => {
  const y = LY + 0.1 + i * 0.19;
  seg([LX, y], [LX + 0.42, y], STY[k], false, true);
  s.addText(t, { x: LX + 0.5, y: y - 0.08, w: 2.0, h: 0.16, fontFace: FONT, fontSize: 6.8, color: C.ink, margin: 0 });
});

// 領域
region(0.32, 1.42, 3.03, 5.53, C.app, C.appBg, "アプリ（Mac の画面・src/shogi_app）");
region(3.68, 1.42, 2.96, 5.53, C.py, C.pyBg, "学習と道具（Python・src/nnue）");
region(8.45, 1.42, 3.06, 5.53, C.eng, C.engBg, "エンジン（Rust・engine/src）");
s.addText("データファイル", { x: X.X - 0.1, y: 1.17, w: W + 0.2, h: 0.22, fontFace: FONT, fontSize: 9.5, bold: true, color: C.data, align: "center", margin: 0, valign: "bottom" });

// ---- 箱 ----
const t2 = (r) => ({ h: 0.7, y: Y[r] - 0.03 });
// アプリ
node("mw", "A", 1, "app", "main_window.py", "画面の枠\nモデルを選ぶ欄");
node("mo", "B", 1, "app", "models.py", "モデルの検査\nと取り込み");
node("pt", "A", 2, "app", "play_tab.py", "対局タブ");
node("kf", "B", 2, "data", "棋譜", "kifu/*.kif・csa");
node("at", "A", 3, "app", "analysis_tab.py", "棋譜解析タブ\n形勢グラフ");
node("tt", "A", 6, "app", "train_tab.py", "学習・教師データ\n作りタブ");
node("es", "B", 6, "app", "engine_session.py", "裏のスレッドで\nエンジンを動かす");
// 学習
node("rc", "C", 1, "py", "records.py\nconstants.py", "局面ファイルの形・番号\n（Rust 側と同じ決まり）", t2(1));
node("ds", "D", 1, "py", "dataset.py\nfeatures.py", "HalfKP 特徴量にして\nミニバッチを作る", t2(1));
node("nb", "C", 2, "ext", "train_nnue_colab\n.ipynb", "Colab で順に実行", { h: 0.7 });
node("tr", "D", 2, "py", "model.py・train.py", "PyTorch で学習\n（Colab の GPU）");
node("cv", "C", 3, "py", "convert.py", "棋譜 → 局面ファイル");
node("bp", "C", 4, "data", "best.pt", "学習したモデル（小数）");
node("ex", "D", 4, "py", "export.py", "整数にして書き出す");
node("qc", "C", 5, "py", "quant_check.py", "小数・整数・エンジン\n（evalsfen）の値を照合");
node("ma", "D", 5, "py", "match.py\nengine_player.py", "対局で強さを比べる", t2(5));
node("uc", "D", 6, "py", "usi_client.py", "エンジンを起動して\nUSI で会話する");
// データファイル
node("lb", "X", 3, "data", "局面ファイル", "1局面 104 バイト\ndata/nnue/*.bin", { h: 0.74 });
node("eb", "X", 5, "data", "評価関数ファイル", "約 64MB\nmodels/nnue/*.bin", { h: 0.74 });
// エンジン
node("gs", "E", 3, "eng", "gensfen.rs\nrecord.rs", "自己対局で教師データ", t2(3));
node("ba", "F", 3, "eng", "土台", "types・tables・bona\nzobrist・rng");
node("sr", "E", 4, "eng", "search.rs ほか", "αβ探索・時間・置換表\n（timeman・tt・see）");
node("po", "F", 4, "eng", "position.rs\nmovegen.rs", "盤・指す／戻す・合法手", t2(4));
node("ev", "E", 5, "eng", "eval.rs・nnue.rs", "評価値を出す（ファイルが\nなければ material.rs）", t2(5));
node("us", "E", 6, "eng", "usi.rs", "USI の受け答え\n探索は別スレッド");
node("mn", "F", 6, "eng", "main.rs・lib.rs", "入口：引数で\n振り分ける");
// 外
node("dr", "A", 6, "ext", "Google ドライブ  shogi_nnue/", "code/・data/・models/：Mac と Colab の受け渡し", { x: 0.45, y: 7.22, w: 2.84, h: 0.6 });

const mid = (a, b) => (a + b) / 2;
const R = (id) => N[id].x + N[id].w, Bt = (id) => N[id].y + N[id].h;

// ---- 線 ----
// アプリの中
wire("cmd", [P("mw", "r"), P("mo", "l")]); label("一覧・選ぶ", mid(R("mw"), N.mo.x), P("mw", "r")[1] - 0.12, "cmd");
const bx = 0.37;   // 画面の枠 → 各タブ（左の縦線）
seg([N.mw.x, Y[1] + 0.32], [bx, Y[1] + 0.32], STY.cmd, false, false);
seg([bx, Y[1] + 0.32], [bx, Y[6] + 0.32], STY.cmd, false, false);
["pt", "at", "tt"].forEach((id) => seg([bx, N[id].y + 0.32], [N[id].x, N[id].y + 0.32], STY.cmd, false, true));
label("タブ", bx, Y[4] + 0.3, "cmd", { bg: C.appBg });
// 対局・解析タブ ⇄ engine_session
const lx = LANE.ab2;
wire("cmd", [[lx, P("pt", "r", 0.8)[1]], [lx, Y[6] - 0.14], [N.es.x + 0.5, Y[6] - 0.14], P("es", "t", 0.42)]);
seg([lx, P("pt", "r", 0.8)[1]], P("pt", "r", 0.8), STY.cmd, false, true);
seg([lx, P("at", "r", 0.8)[1]], P("at", "r", 0.8), STY.cmd, false, true);
label("局面・go／stop を渡す ↓\n評価値・読み筋が返る ↑", N.es.x + 0.62, Y[5] + 0.25, "cmd", { bg: C.appBg });
// main_window → engine_session（評価関数ファイルの指定）
wire("cmd", [P("mw", "b", 0.85), [N.mw.x + 1.02, Y[1] + 0.78], [LANE.ab1 - 0.04, Y[1] + 0.78], [LANE.ab1 - 0.04, Y[6] + 0.5], P("es", "l", 0.78)]);
label("EvalFile を設定 →", 1.22, Y[5] + 0.32, "cmd", { bg: C.appBg });
// 棋譜
wire("flow", [P("pt", "r", 0.3), P("kf", "l", 0.3)]); label("保存", mid(R("pt"), N.kf.x), P("pt", "r", 0.3)[1] - 0.1, "flow");
wire("flow", [P("kf", "b", 0.2), [P("kf", "b", 0.2)[0], P("at", "r", 0.3)[1]], P("at", "r", 0.3)]); label("開く", P("kf", "b", 0.2)[0] + 0.2, Y[3] + 0.06, "flow", { bg: C.appBg });
wire("flow", [P("kf", "b", 0.8), [P("kf", "b", 0.8)[0], P("cv", "l")[1]], P("cv", "l")]); label("変換する", P("kf", "b", 0.8)[0] - 0.02, Y[3] + 0.18, "flow", { bg: C.appBg });
// ドライブ
wire("flow", [P("tt", "b", 0.3), [P("tt", "b", 0.3)[0], N.dr.y + 0.06]]);
label("① 学習コード\n② 教師データを送る", P("tt", "b", 0.3)[0] + 0.02, 6.98, "flow");
const l1 = 3.47, l2 = 3.58;
wire("flow", [[R("dr"), N.dr.y + 0.2], [l1, N.dr.y + 0.2], [l1, P("mo", "r")[1]], P("mo", "r")]);
wire("flow", [P("nb", "l"), [l2, P("nb", "l")[1]], [l2, N.dr.y + 0.45], [R("dr"), N.dr.y + 0.45]], { both: true });
label("← ③ 新しいモデル（models.py が 1 分ごとに見て取り込む）", 3.66, N.dr.y + 0.2, "flow", { align: "left", w: 3.2 });
label("⇄ コード・データを読む／.bin を置く（Colab のノートブック）", 3.66, N.dr.y + 0.45, "flow", { align: "left", w: 3.2 });
// 学習の流れ
wire("flow", [P("cv", "r"), P("lb", "l", 0.42)]); label("書く", 6.74, P("cv", "r")[1] - 0.12, "flow", { w: 0.3 });
wire("flow", [P("lb", "t", 0.5), [P("lb", "t", 0.5)[0], P("ds", "r")[1]], P("ds", "r")]); label("読む", P("lb", "t", 0.5)[0], Y[2] + 0.3, "flow");
wire("cmd", [P("rc", "r"), P("ds", "l")]); label("形", mid(R("rc"), N.ds.x), P("rc", "r")[1] - 0.12, "cmd", { bg: C.pyBg });
wire("flow", [P("ds", "b"), P("tr", "t")]); label("ミニバッチ", P("tr", "t")[0], mid(Bt("ds"), N.tr.y), "flow", { bg: C.pyBg });
wire("cmd", [P("nb", "r"), P("tr", "l")]); label("実行", mid(R("nb"), N.tr.x), P("nb", "r")[1] - 0.12, "cmd", { bg: C.pyBg });
wire("flow", [P("tr", "b", 0.5), [P("tr", "b", 0.5)[0], Y[4] - 0.13], [P("bp", "t", 0.7)[0], Y[4] - 0.13], P("bp", "t", 0.7)]); label("保存", P("tr", "b", 0.5)[0], Y[4] - 0.3, "flow", { bg: C.pyBg });
wire("flow", [P("bp", "r", 0.42), P("ex", "l", 0.42)]); label("読む", mid(R("bp"), N.ex.x), P("bp", "r", 0.42)[1] - 0.12, "flow", { bg: C.pyBg });
wire("flow", [P("ex", "r", 0.42), [6.75, P("ex", "r", 0.42)[1]], [6.75, P("eb", "l", 0.42)[1]], P("eb", "l", 0.42)]); label("整数で書く", 6.75, Y[5] - 0.14, "flow");
wire("flow", [P("bp", "b", 0.5), P("qc", "t", 0.5)]); label("読む", P("qc", "t")[0] + 0.22, mid(Bt("bp"), N.qc.y), "flow", { bg: C.pyBg });
wire("cmd", [P("ma", "b"), P("uc", "t")]); label("対局させる", P("uc", "t")[0], mid(Bt("ma"), N.uc.y), "cmd", { bg: C.pyBg });
// USI の通り道
wire("usi", [P("es", "r", 0.5), P("uc", "l", 0.5)]); label("呼ぶ", mid(R("es"), N.uc.x), P("es", "r")[1] - 0.14, "usi");
wire("usi", [P("uc", "r", 0.5), P("us", "l", 0.5)], { both: true });
label("USI（標準入出力）\nposition・go・stop →\n← info・bestmove", mid(R("uc"), N.us.x), P("uc", "r")[1] + 0.34, "usi", { w: 1.12 });
// エンジンの中
wire("cmd", [P("mn", "l"), P("us", "r")]); label("引数なし", mid(R("us"), N.mn.x), P("us", "r")[1] - 0.13, "cmd", { bg: C.engBg });
wire("cmd", [P("mn", "r"), [LANE.right, P("mn", "r")[1]], [LANE.right, Y[3] - 0.13], [P("gs", "t", 0.75)[0], Y[3] - 0.13], P("gs", "t", 0.75)]);
label("gensfen", 10.7, Y[3] - 0.13, "cmd", { bg: C.engBg });
wire("flow", [P("gs", "l", 0.43), [R("lb"), P("gs", "l", 0.43)[1]]]); label("書く", mid(R("lb"), N.gs.x), P("gs", "l", 0.43)[1] - 0.12, "flow");
wire("cmd", [P("gs", "b"), P("sr", "t")]); label("自己対局で読ませる", P("sr", "t")[0], mid(Bt("gs"), N.sr.y), "cmd", { bg: C.engBg });
wire("cmd", [P("sr", "b"), P("ev", "t")]); label("評価値を聞く", P("ev", "t")[0], mid(Bt("sr"), N.ev.y), "cmd", { bg: C.engBg });
wire("cmd", [P("us", "t"), P("ev", "b")]); label("EvalFile を読ませる", P("us", "t")[0], mid(Bt("ev"), N.us.y), "cmd", { bg: C.engBg });
wire("cmd", [P("us", "r", 0.18), [LANE.ef, P("us", "r", 0.18)[1]], [LANE.ef, P("sr", "r", 0.75)[1]], P("sr", "r", 0.75)]);
label("← go（別スレッドで探索）", LANE.ef + 0.06, Y[6] - 0.08, "cmd", { bg: C.engBg, align: "left", w: 1.3 });
wire("flow", [P("eb", "r", 0.42), P("ev", "l", 0.42)]); label("重みを読む", mid(R("eb"), N.ev.x), P("eb", "r", 0.42)[1] - 0.13, "flow");
wire("cmd", [P("sr", "r", 0.3), P("po", "l", 0.3)]); label("指す", mid(R("sr"), N.po.x), P("sr", "r", 0.3)[1] - 0.11, "cmd", { bg: C.engBg, w: 0.3 });
wire("flow", [P("po", "b", 0.4), [P("po", "b", 0.4)[0], P("ev", "r", 0.5)[1]], P("ev", "r", 0.5)]); label("盤の駒", P("po", "b", 0.4)[0] + 0.33, P("ev", "r", 0.5)[1], "flow", { bg: C.engBg });
wire("cmd", [P("po", "t", 0.5), P("ba", "b", 0.5)]); label("使う", P("ba", "b")[0] + 0.2, mid(Bt("ba"), N.po.y), "cmd", { bg: C.engBg, w: 0.3 });
// 教師データ作りの起動（下の通り道）
wire("launch", [P("tt", "b", 0.75), [P("tt", "b", 0.75)[0], LANE.bottom], [P("mn", "b", 0.5)[0], LANE.bottom], P("mn", "b", 0.5)]);
label("gensfen を起動（教師データ作り）", 7.6, LANE.bottom, "cmd");

// 線の上に箱、その上にラベル
Object.values(N).forEach(drawNode);
labels.forEach(drawLabel);

s.addText("図にない小物：board_view.py（盤の表示と入力）、notation.py（日本語の表記）、paths.py・settings.py（場所と設定）、Setup.command・ShogiNNUE.app（準備と起動）、tests/（照合テスト）\ntrain_tab.py は convert.py も別のプログラムとして起動する",
  { x: 6.95, y: 7.24, w: 4.55, h: 0.6, fontFace: FONT, fontSize: 6.8, color: C.sub, margin: 0, valign: "middle" });

pptx.writeFile({ fileName: path.join(__dirname, "ファイル相関図.pptx") }).then((f) => console.log("書き出し:", f));
