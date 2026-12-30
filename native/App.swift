// 起動、ウィンドウ、メニューバー
import SwiftUI
import UniformTypeIdentifiers

/// 棋譜のファイル形式（scripts/bundle.sh の Info.plist で登録している）
let kifuTypes = ["kif", "kifu", "csa"].compactMap { UTType(filenameExtension: $0) }

@main
struct ShogiNNUEApp: App {
    @NSApplicationDelegateAdaptor(Delegate.self) private var delegate
    private let app = AppModel.shared

    init() {
        // 起動の引数を、macOS が書類を開く要求とみなさないようにする
        UserDefaults.standard.register(defaults: ["NSTreatUnknownArgumentsAsOpen": "NO"])
    }

    var body: some Scene {
        Window("NNUE 将棋エンジン", id: "main") {
            RootView(app: app).frame(minWidth: 1000, minHeight: 640)
        }
        .defaultSize(width: 1240, height: 800)
        .commands {
            CommandGroup(replacing: .newItem) {
                Button("新しい対局") { app.tab = .play; app.play.start() }.keyboardShortcut("n").disabled(app.play.playing)
                Button("棋譜を開く…") { app.chooseKifu() }.keyboardShortcut("o")
                Button("棋譜を保存") { app.play.save() }.keyboardShortcut("s").disabled(app.tab != .play || app.play.game.moves.isEmpty)
            }
            CommandGroup(replacing: .undoRedo) {
                Button("待った") { app.play.undo() }.keyboardShortcut("z").disabled(app.tab != .play || !app.play.canUndo)
            }
            CommandGroup(before: .sidebar) {
                ForEach(Tab.allCases) { t in Button(t.name) { app.tab = t }.keyboardShortcut(KeyEquivalent(Character("\(t.rawValue + 1)"))) }
                Divider()
            }
            CommandGroup(after: .appSettings) { Button("データのフォルダを選ぶ…") { app.chooseHome() } }
        }
    }
}

final class Delegate: NSObject, NSApplicationDelegate {
    func applicationWillFinishLaunching(_ n: Notification) {
        signal(SIGPIPE, SIG_IGN)  // 終了したエンジンに書き込んでも、アプリが止まらないようにする
    }
    /// Finder で棋譜を開いたとき
    func application(_ a: NSApplication, open urls: [URL]) { if let u = urls.first { AppModel.shared.openKifu(u) } }
    func applicationShouldTerminateAfterLastWindowClosed(_ a: NSApplication) -> Bool { true }

    /// 教師データを作っているときは、今の対局が終わるのを 5 秒だけ待つ。
    /// 1 局ごとに保存しているので、途中で止めても、次に始めたときに続きから作れる
    func applicationShouldTerminate(_ a: NSApplication) -> NSApplication.TerminateReply {
        let app = AppModel.shared, limit = Date.now.addingTimeInterval(5)
        app.play.engine.close()
        app.analysis.engine.close()
        guard app.train.generating else { return .terminateNow }
        app.train.stopGenerating()
        let t = Timer(timeInterval: 0.2, repeats: true) { t in
            MainActor.assumeIsolated {
                guard !app.train.generating || Date.now > limit else { return }
                if app.train.generating { app.train.kill() }
                t.invalidate()
                NSApp.reply(toApplicationShouldTerminate: true)
            }
        }
        RunLoop.main.add(t, forMode: .common)
        return .terminateLater
    }
}

struct RootView: View {
    @Bindable var app: AppModel

    var body: some View {
        Group {
            switch app.tab {
            case .play: PlayView(model: app.play)
            case .analysis: AnalysisView(model: app.analysis)
            case .train: TrainView(model: app.train)
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .overlay(alignment: .bottom) { if let n = app.notice { NoticeView(notice: n) { app.notice = nil } } }
        .animation(.default, value: app.notice)
        .toolbar {
            ToolbarItem(placement: .principal) {
                Picker("画面", selection: $app.tab) { ForEach(Tab.allCases) { Text($0.name).tag($0) } }.pickerStyle(.segmented)
            }
            ToolbarItem(placement: .primaryAction) {
                Menu {
                    Picker("評価関数", selection: Binding(get: { app.evalFile }, set: { app.use($0) })) {
                        Text("駒の点数（モデルなし）").tag("")
                        ForEach(app.models.filter { $0.problem == nil }) { Text($0.name).tag($0.id) }
                    }.pickerStyle(.inline)
                } label: { Label("評価関数：\(app.evalName)", systemImage: "cube.box").labelStyle(.titleAndIcon) }
                .help("対局と解析で、形勢の計算に使うモデル")
            }
        }
        .dropDestination(for: URL.self) { urls, _ in
            guard let u = urls.first(where: { ["kif", "kifu", "csa"].contains($0.pathExtension.lowercased()) }) else { return false }
            app.openKifu(u)
            return true
        }
        .alert("お知らせ", isPresented: Binding(get: { app.alert != nil }, set: { if !$0 { app.alert = nil } })) { Button("OK") {} } message: { Text(app.alert ?? "") }
    }
}

/// 数秒で消える知らせ
struct NoticeView: View {
    var notice: AppModel.Notice
    var close: () -> Void
    var body: some View {
        HStack(spacing: 12) {
            Text(notice.text)
            if let f = notice.file { Button("Finderで表示") { NSWorkspace.shared.activateFileViewerSelecting([f]) }.buttonStyle(.link) }
        }
        .padding(.horizontal, 16).padding(.vertical, 10)
        .background(.regularMaterial, in: .capsule)
        .shadow(radius: 6, y: 2)
        .padding(.bottom, 16)
        .task(id: notice) { try? await Task.sleep(for: .seconds(5)); if !Task.isCancelled { close() } }
    }
}
