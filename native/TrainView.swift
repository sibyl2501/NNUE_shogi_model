// 学習の画面：モデルの管理、Colab とのやりとり、教師データ作り、棋譜の変換
import SwiftUI
import UniformTypeIdentifiers

struct TrainView: View {
    let model: TrainModel
    enum Page: String, CaseIterable, Identifiable {
        case models = "モデル", colab = "Colab で学習", generate = "教師データ作り", convert = "棋譜の変換"
        var id: Self { self }
        var icon: String { switch self { case .models: "cube.box"; case .colab: "cloud"; case .generate: "square.stack.3d.up"; case .convert: "arrow.triangle.2.circlepath" } }
    }
    @SceneStorage("trainPage") private var page = Page.models

    var body: some View {
        HStack(spacing: 0) {
            List(Page.allCases, selection: Binding(get: { page }, set: { if let p = $0 { page = p } })) { p in
                Label(p.rawValue, systemImage: p.icon).tag(p)
                    .badge(p == .generate && model.generating || p == .convert && model.converting ? Text("実行中") : nil)
            }
            .listStyle(.sidebar)
            .frame(width: 210)
            Divider()
            if model.app.home == nil {
                ContentUnavailableView {
                    Label("フォルダが見つかりません", systemImage: "folder.badge.questionmark")
                } description: { Text("学習のコードとデータが入った NNUE_shogi_model のフォルダを選んでください。") } actions: { Button("フォルダを選ぶ…") { model.app.chooseHome() }.buttonStyle(.borderedProminent) }
            } else {
                switch page {
                case .models: ModelsPage(app: model.app)
                case .colab: ColabPage(model: model)
                case .generate: GeneratePage(model: model)
                case .convert: ConvertPage(model: model)
                }
            }
        }
    }
}

private struct Note: View {
    var text: String
    init(_ s: String) { text = s }
    var body: some View { Text(text).font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true) }
}

/// 処理の記録。新しい行が見えるように、下に送る
private struct LogView: View {
    var lines: [String]
    var body: some View {
        ScrollView {
            Text(lines.suffix(500).joined(separator: "\n")).font(.callout.monospaced()).textSelection(.enabled).frame(maxWidth: .infinity, alignment: .leading).padding(8)
        }
        .defaultScrollAnchor(.bottom)
        .frame(height: 150)
    }
}

struct ModelsPage: View {
    let app: AppModel
    @State private var selected: String?

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Note("モデルは、学習したパラメーターだけのファイル（約64MB）です。選んだモデルが、対局・棋譜解析・教師データ作りに使われます。")
            Table(app.models, selection: $selected) {
                TableColumn("名前") { m in
                    HStack(spacing: 5) {
                        Image(systemName: "checkmark").opacity(app.evalFile == m.id ? 1 : 0).accessibilityHidden(app.evalFile != m.id).accessibilityLabel("使用中")
                        Text(m.name)
                    }
                }.width(min: 130, ideal: 170)
                TableColumn("学習の内容") { Text($0.description).help($0.description) }.width(min: 200, ideal: 340)
                TableColumn("大きさ") { Text(Int64($0.size).formatted(.byteCount(style: .file))).monospacedDigit() }.width(70)
                TableColumn("状態") { m in
                    if let p = m.problem { Text(p).foregroundStyle(.red).help(p) } else { Text("使えます").foregroundStyle(.secondary) }
                }.width(min: 70, ideal: 110)
            }
            .overlay {
                if app.models.isEmpty {
                    ContentUnavailableView("モデルがまだありません", systemImage: "cube.box", description: Text("「Colab で学習」から取り込むか、ファイルを追加してください。\nモデルがなくても、駒の点数で対局と解析ができます。"))
                }
            }
            HStack {
                Button("ファイルから追加…", systemImage: "plus") {
                    let p = NSOpenPanel()
                    p.allowedContentTypes = [UTType(filenameExtension: "bin") ?? .data]
                    if p.runModal() == .OK, let u = p.url { app.addModel(u) }
                }
                Button("Finderで開く", systemImage: "folder") {
                    guard let d = app.home?.models else { return }
                    try? files.createDirectory(at: d, withIntermediateDirectories: true)
                    NSWorkspace.shared.open(d)
                }
                Button("一覧を更新", systemImage: "arrow.clockwise") { app.reloadModels() }
                Spacer()
                let m = app.models.first { $0.id == selected }
                Button("このモデルを使う") { if let m { app.use(m.id) } }.buttonStyle(.borderedProminent).disabled(m == nil || m?.problem != nil || m?.id == app.evalFile)
            }
        }
        .padding(18)
    }
}

struct ColabPage: View {
    @Bindable var model: TrainModel
    @State private var set = ""

    var body: some View {
        Form {
            Section("Google ドライブ") {
                TextField("shogi_nnue フォルダ", text: $model.drive, prompt: Text("未設定")).onSubmit { model.saveDrive() }
                HStack {
                    Button("自動で探す") { model.findDrive() }
                    Button("選ぶ…") {
                        let p = NSOpenPanel()
                        p.canChooseDirectories = true
                        p.canChooseFiles = false
                        if p.runModal() == .OK, let u = p.url { model.drive = u.path; model.saveDrive() }
                    }
                    Button("Finderで開く") { NSWorkspace.shared.open(URL(filePath: model.drive)) }.disabled(model.drive.isEmpty)
                }
            }
            Section("学習の手順") {
                step(1, "学習のコードを書き出す", "初回と、コードを更新したときに行います。") { Button("書き出す") { model.saveDrive(); model.exportCode() } }
                step(2, "教師データを送る", "自己対局のデータで学習するときだけ必要です。floodgate の棋譜は Colab が取得します。") {
                    Picker("教師データ", selection: $set) {
                        if model.dataSets.isEmpty { Text("なし").tag("") }
                        ForEach(model.dataSets, id: \.self) { Text($0).tag($0) }
                    }.labelsHidden().fixedSize()
                    Button("送る") { model.exportData(set) }.disabled(set.isEmpty)
                }
                step(3, "Colab で学習する", "ドライブの train_nnue_colab.ipynb を Colab で開き、上から順に実行します。") {
                    Link("Colab を開く", destination: URL(string: "https://colab.research.google.com/")!)
                }
                step(4, "学習したモデルを取り込む", "壊れているファイルや、同期の途中のファイルは取り込みません。") { Button("取り込む") { model.saveDrive(); model.importModels(quiet: false) } }
                Toggle("1分ごとに、新しいモデルを自動で取り込む", isOn: $model.autoImport).onChange(of: model.autoImport) { model.saveDrive() }
            }
            .disabled(model.busy != nil)
            if let b = model.busy { HStack { ProgressView().controlSize(.small); Text(b) } }
            if !model.log.isEmpty { Section("記録") { LogView(lines: model.log) } }
        }
        .formStyle(.grouped)
        .onChange(of: model.dataSets, initial: true) { _, l in if !l.contains(set) { set = l.first ?? "" } }
    }

    private func step(_ n: Int, _ title: String, _ note: String, @ViewBuilder _ buttons: () -> some View) -> some View {
        LabeledContent {
            HStack { buttons() }
        } label: {
            Label { VStack(alignment: .leading, spacing: 2) { Text(title); Text(note).font(.callout).foregroundStyle(.secondary) } } icon: { Image(systemName: "\(n).circle").foregroundStyle(.tint) }
        }
    }
}

struct GeneratePage: View {
    @Bindable var model: TrainModel

    var body: some View {
        Form {
            Section {
                TextField("名前", text: $model.name)
                LabeledContent("使うモデル", value: model.app.evalName)
                number("作る局面数", $model.count, 1000...1_000_000_000, 100_000)
                number("探索の深さ", $model.depth, 1...20, 1)
                number("同時に動かす対局の数", $model.threads, 1...max(ProcessInfo.processInfo.activeProcessorCount, 1), 1)
                number("最初にランダムに指す手数", $model.randomMoves, 0...40, 1)
                number("乱数の種", $model.seed, 0...1_000_000, 1)
            } footer: {
                Note("自己対局で教師データを作り、data/nnue/\(model.name)/ に保存します。途中で止めても、同じ名前と設定で始めれば続きから作ります。長くかかるので、電源につないで動かしてください。")
            }
            .disabled(model.generating)
            Section {
                if model.generating {
                    let done = model.progress?.records ?? 0
                    ProgressView(value: Double(min(done, model.count)), total: Double(max(model.count, 1))) {
                        Text("\(done.formatted()) / \(model.count.formatted()) 局面（\(model.progress?.games ?? 0) 局）").monospacedDigit()
                    }
                    Button(model.stopping ? "今の対局が終わるのを待っています…" : "止める") { model.stopGenerating() }.disabled(model.stopping)
                } else {
                    Button("始める") { model.generate() }.buttonStyle(.borderedProminent).disabled(TrainModel.problem(model.name) != nil)
                    if let p = TrainModel.problem(model.name) { Text(p).foregroundStyle(.red) }
                }
            }
            if !model.genLog.isEmpty { Section("記録") { LogView(lines: model.genLog) } }
        }
        .formStyle(.grouped)
    }

    private func number(_ label: String, _ v: Binding<Int>, _ range: ClosedRange<Int>, _ step: Int) -> some View {
        let safe = Binding(get: { v.wrappedValue }, set: { v.wrappedValue = min(max($0, range.lowerBound), range.upperBound) })
        return LabeledContent(label) {
            HStack(spacing: 6) {
                TextField(label, value: safe, format: .number).labelsHidden().multilineTextAlignment(.trailing).frame(width: 120)
                Stepper(label, value: safe, in: range, step: step).labelsHidden()
            }
        }
    }
}

struct ConvertPage: View {
    @Bindable var model: TrainModel

    var body: some View {
        Form {
            Section {
                LabeledContent("棋譜のフォルダ") {
                    HStack {
                        Text(model.source.isEmpty ? "選ばれていません" : (model.source as NSString).abbreviatingWithTildeInPath).foregroundStyle(.secondary).lineLimit(1).truncationMode(.middle)
                        Button("選ぶ…") {
                            let p = NSOpenPanel()
                            p.canChooseDirectories = true
                            p.canChooseFiles = false
                            if p.runModal() == .OK, let u = p.url { model.source = u.path }
                        }
                    }
                }
                TextField("名前", text: $model.convertName)
                Toggle("千日手の引き分けも使う", isOn: $model.draws)
            } footer: {
                Note("KIF・CSA の棋譜を学習用のデータに変換し、data/nnue/ に保存します。平手で勝敗がはっきりした対局だけを使い、16手目まで・王手・駒の取り合いの途中・重複した局面を除きます。floodgate の棋譜は大きいので、ふつうは Colab で変換します。")
            }
            .disabled(model.converting)
            Section {
                if model.converting { HStack { ProgressView().controlSize(.small); Text("変換しています") } } else {
                    Button("変換する") { model.convert() }.buttonStyle(.borderedProminent).disabled(model.source.isEmpty || TrainModel.problem(model.convertName) != nil)
                }
            }
            if !model.convertLog.isEmpty { Section("記録") { LogView(lines: model.convertLog) } }
        }
        .formStyle(.grouped)
    }
}
