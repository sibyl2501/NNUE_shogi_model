// 対局と棋譜解析の画面
import Charts
import SwiftUI

struct PlayView: View {
    @Bindable var model: PlayModel

    var body: some View {
        HStack(spacing: 0) {
            let i = model.shown
            BoardView(board: model.game.boards[i], last: i > 0 ? model.game.moves[i - 1] : nil, check: model.game.infos[i].check, flipped: (model.playing || model.result != nil ? model.human : model.side) == .white,
                      legal: model.canMove ? model.game.info.moves : [],
                      names: (model.playing || model.result != nil ? model.human : model.side) == .black ? ("あなた", "エンジン") : ("エンジン", "あなた"),
                      move: model.move)
                .padding(20)
            Divider()
            VStack(alignment: .leading, spacing: 16) {
                header
                if !model.playing { setup }
                if model.playing || model.thought != nil { ThoughtView(model: model) }
                if !model.game.moves.isEmpty { kifu } else { Spacer(minLength: 0) }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(18)
            .frame(width: 330)
        }
    }

    private var header: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 8) {
                if model.thinking { ProgressView().controlSize(.small) }
                Text(model.status).font(.headline).fixedSize(horizontal: false, vertical: true)
            }
            if let r = model.resultText { Text(r).foregroundStyle(.secondary) }
            if model.playing || model.canUndo {
                HStack {
                    Button("待った", systemImage: "arrow.uturn.backward") { model.undo() }.disabled(!model.canUndo).help("自分の前の手まで戻します　⌘Z")
                    if model.playing { ResignButton(model: model) }
                    if model.canMove, model.game.info.canDeclare { Button("入玉宣言", systemImage: "flag.checkered") { model.declare() } }
                }
            }
        }
    }

    private var setup: some View {
        GroupBox {
            VStack(alignment: .leading, spacing: 12) {
                LabeledContent("あなたの手番") {
                    Picker("あなたの手番", selection: $model.side) { Text("先手").tag(Side.black); Text("後手").tag(Side.white) }
                        .pickerStyle(.segmented).labelsHidden().fixedSize()
                }
                LabeledContent("エンジンの1手") {
                    Picker("エンジンの1手", selection: $model.seconds) { ForEach([1, 3, 10], id: \.self) { Text("\($0)秒").tag($0) } }
                        .pickerStyle(.segmented).labelsHidden().fixedSize()
                }
                Button { model.start() } label: { Text(model.result == nil ? "対局を始める" : "もう一度対局する").frame(maxWidth: .infinity) }
                    .buttonStyle(.borderedProminent).controlSize(.large)
            }
            .padding(6)
        }
    }

    private var kifu: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack {
                Text("棋譜").font(.headline)
                Spacer()
                if model.look != nil { Button("最新の局面に戻る") { model.look = nil }.controlSize(.small) }
            }
            ScrollViewReader { p in
                List(selection: Binding(get: { model.shown }, set: { n in model.look = n == model.game.moves.count ? nil : n })) {
                    ForEach(1...model.game.moves.count, id: \.self) { i in
                        MoveRow(number: i, text: model.game.text(i - 1)).tag(i)
                    }
                }
                .clipShape(.rect(cornerRadius: 8))
                .onChange(of: model.game.moves.count, initial: true) { _, n in p.scrollTo(n) }
            }
            HStack {
                Button("保存", systemImage: "square.and.arrow.down") { model.save() }.help("kifu フォルダに KIF 形式で保存します　⌘S")
                Button("解析する", systemImage: "chart.xyaxis.line") { model.sendToAnalysis() }.disabled(model.playing).help("対局が終わると、棋譜解析に送れます")
            }
        }
    }
}

struct ResignButton: View {
    let model: PlayModel
    @State private var asking = false
    var body: some View {
        Button("投了", systemImage: "flag") { asking = true }
            .confirmationDialog("投了しますか？", isPresented: $asking) { Button("投了する", role: .destructive) { model.resign() } }
    }
}

struct MoveRow: View {
    var number: Int
    var text: String
    var body: some View {
        HStack(spacing: 10) {
            Text("\(number)").monospacedDigit().foregroundStyle(.secondary).frame(width: 30, alignment: .trailing)
            Text(text)
            Spacer(minLength: 0)
        }
    }
}

/// エンジンの評価値と読み筋。考えている間、何度も変わるので分けてある
struct ThoughtView: View {
    let model: PlayModel
    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("エンジンの考え").font(.headline)
            if let (t, b, prev) = model.thought, let v = t.score(turn: b.turn) {
                ScoreBar(score: v)
                Text(b.line(t.pv, after: prev)).font(.callout).lineLimit(3, reservesSpace: true).frame(maxWidth: .infinity, alignment: .leading).textSelection(.enabled)
                Text("深さ \(t.depth)　\(t.nodes.formatted()) 局面").font(.caption).monospacedDigit().foregroundStyle(.secondary)
            } else {
                Text("エンジンが指すと、形勢と読み筋が出ます").font(.callout).foregroundStyle(.secondary)
            }
        }
    }
}

/// 先手と後手の勝率の帯と、先手から見た評価値
struct ScoreBar: View {
    var score: Int
    var body: some View {
        let p = winRate(score), n = Int((p * 100).rounded())
        VStack(spacing: 5) {
            HStack {
                Text("先手 \(n)%").fontWeight(p >= 0.5 ? .semibold : .regular)
                Spacer()
                Text(scoreText(score)).foregroundStyle(.secondary).help("先手から見た評価値。プラスなら先手が有利です")
                Spacer()
                Text("後手 \(100 - n)%").fontWeight(p < 0.5 ? .semibold : .regular)
            }
            .font(.callout).monospacedDigit()
            GeometryReader { g in
                HStack(spacing: 2) {
                    Rectangle().fill(Color.accentColor).frame(width: max(0, (g.size.width - 2) * p))
                    Rectangle().fill(Color.secondary.opacity(0.35))
                }
            }
            .frame(height: 8).clipShape(.capsule)
        }
        .accessibilityElement(children: .combine)
    }
}

struct AnalysisView: View {
    @Bindable var model: AnalysisModel

    var body: some View {
        if model.title == nil {
            ContentUnavailableView {
                Label("棋譜を開いてください", systemImage: "doc.text.magnifyingglass")
            } description: {
                Text("KIF（.kif・.kifu）と CSA（.csa）の棋譜を読めます。\nウィンドウにファイルを落としても開けます。")
            } actions: {
                Button("棋譜を開く…") { model.app.chooseKifu() }.buttonStyle(.borderedProminent)
            }
        } else { content }
    }

    private var content: some View {
        HStack(spacing: 0) {
            VStack(spacing: 0) {
                let i = model.selected
                BoardView(board: model.game.boards[i], last: i > 0 ? model.game.moves[i - 1] : nil, check: model.game.infos[i].check).padding(16)
                HStack {
                    step("最初へ", "backward.end.fill", 0)
                    step("1手戻る", "chevron.backward", i - 1, by: -1).keyboardShortcut(.leftArrow, modifiers: [])
                    Text("\(i) / \(model.game.moves.count) 手").monospacedDigit().frame(minWidth: 90)
                    step("1手進む", "chevron.forward", i + 1, by: 1).keyboardShortcut(.rightArrow, modifiers: [])
                    step("最後へ", "forward.end.fill", model.game.moves.count)
                }
                .padding(.bottom, 10)
                Divider()
                EvalGraph(model: model).frame(height: 170).padding(.horizontal, 16).padding(.vertical, 10)
            }
            Divider()
            side.padding(18).frame(width: 330)
        }
    }

    private func step(_ name: String, _ icon: String, _ to: Int, by: Int? = nil) -> some View {
        // 矢印キーを押し続けると画面の更新より早く呼ばれるので、進める先は押された時点の手数から決める
        Button(name, systemImage: icon) { model.selected = min(max(by.map { model.selected + $0 } ?? to, 0), model.game.moves.count) }
            .labelStyle(.iconOnly).help(name).disabled(to < 0 || to > model.game.moves.count || to == model.selected)
    }

    private var side: some View {
        VStack(alignment: .leading, spacing: 14) {
            VStack(alignment: .leading, spacing: 3) {
                Text(model.title ?? "").font(.headline).lineLimit(2)
                if !model.players.0.isEmpty || !model.players.1.isEmpty { Text("▲\(model.players.0)　△\(model.players.1)").foregroundStyle(.secondary) }
                if !model.ending.isEmpty { Text(model.ending).font(.callout).foregroundStyle(.secondary) }
            }
            Picker("1局面の時間", selection: $model.millis) { ForEach([200, 500, 1000, 3000], id: \.self) { Text("\((Double($0) / 1000).formatted())秒").tag($0) } }
                .disabled(model.running)
            if model.running {
                HStack {
                    ProgressView(value: Double(model.doneCount), total: Double(model.scores.count))
                    Text("\(model.doneCount)/\(model.scores.count)").font(.callout).monospacedDigit().foregroundStyle(.secondary)
                    Button("止める") { model.stop() }
                }
            } else {
                Button { model.start() } label: {
                    Text(model.finished ? "もう一度解析する" : model.doneCount > 0 ? "続きから解析する" : "解析を始める").frame(maxWidth: .infinity)
                }
                .buttonStyle(.borderedProminent).controlSize(.large)
            }
            if let p = model.problem { Label(p, systemImage: "exclamationmark.triangle").foregroundStyle(.red) }
            if let v = model.scores[model.selected] {
                VStack(alignment: .leading, spacing: 8) {
                    ScoreBar(score: v)
                    let i = model.selected, l = model.game.boards[i].line(model.lines[i], after: i > 0 ? model.game.moves[i - 1] : nil)
                    Text(l.isEmpty ? "読み筋はありません" : l).font(.callout).lineLimit(3, reservesSpace: true).textSelection(.enabled)
                }
            }
            ScrollViewReader { p in
                List(selection: Binding(get: { model.selected }, set: { if let n = $0 { model.selected = n } })) {
                    ForEach(0...model.game.moves.count, id: \.self) { row($0).tag($0) }
                }
                .clipShape(.rect(cornerRadius: 8))
                .onChange(of: model.selected) { _, n in p.scrollTo(n) }
            }
        }
    }

    private func row(_ i: Int) -> some View {
        HStack {
            if i == 0 { Text("開始局面").foregroundStyle(.secondary) } else { MoveRow(number: i, text: model.game.text(i - 1)) }
            Spacer(minLength: 0)
            if let d = model.loss(i), d >= 0.15 {
                Image(systemName: "exclamationmark.circle.fill").foregroundStyle(.orange).help("この手で、指した側の勝率が \(Int((d * 100).rounded())) ポイント下がりました")
            }
            if let v = model.scores[i] { Text(abs(v) >= 29000 ? (v > 0 ? "先手勝ち" : "後手勝ち") : scoreText(v)).monospacedDigit().foregroundStyle(.secondary) }
        }
    }
}

/// 形勢のグラフ。青がエンジンの評価値、灰色が駒の点数
struct EvalGraph: View {
    @Bindable var model: AnalysisModel
    private static let limit = 3000
    private struct Point: Identifiable { var id: Int; var value: Int }

    var body: some View {
        let cut = { (v: Int) in min(max(v, -Self.limit), Self.limit) }
        let engine = model.scores.enumerated().compactMap { i, v in v.map { Point(id: i, value: cut($0)) } }
        let material = model.game.boards.enumerated().map { Point(id: $0, value: cut($1.material)) }
        Chart {
            RuleMark(y: .value("評価値", 0)).foregroundStyle(Color.gray.opacity(0.6)).lineStyle(.init(lineWidth: 1))
            ForEach(material) { LineMark(x: .value("手数", $0.id), y: .value("評価値", $0.value), series: .value("種類", "駒の点数")).foregroundStyle(by: .value("種類", "駒の点数")) }
            ForEach(engine) { LineMark(x: .value("手数", $0.id), y: .value("評価値", $0.value), series: .value("種類", "エンジン")).foregroundStyle(by: .value("種類", "エンジン")).lineStyle(.init(lineWidth: 2)) }
            RuleMark(x: .value("手数", model.selected)).foregroundStyle(.orange).lineStyle(.init(lineWidth: 1.5))
        }
        .chartForegroundStyleScale(["エンジン": Color.accentColor, "駒の点数": Color.secondary.opacity(0.55)])
        .chartXScale(domain: 0...max(model.game.moves.count, 1))
        .chartYScale(domain: -Self.limit...Self.limit)
        .chartYAxis { AxisMarks(values: [-3000, -1500, 0, 1500, 3000]) { v in
            AxisGridLine()
            AxisValueLabel { if let n = v.as(Int.self) { Text(n == 0 ? "互角" : n == 3000 ? "先手有利" : n == -3000 ? "後手有利" : scoreText(n)) } }
        } }
        .chartOverlay { c in
            GeometryReader { g in
                Color.clear.contentShape(Rectangle()).gesture(DragGesture(minimumDistance: 0).onChanged { v in
                    guard let f = c.plotFrame.map({ g[$0] }), f.width > 0 else { return }
                    let n = Double(model.game.moves.count)
                    model.selected = Int((min(max((v.location.x - f.minX) / f.width, 0), 1) * n).rounded())
                })
            }
        }
        .accessibilityLabel("形勢のグラフ")
    }
}
