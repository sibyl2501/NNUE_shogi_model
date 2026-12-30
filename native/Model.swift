// 画面に出す状態と、その操作
import SwiftUI

enum Tab: Int, CaseIterable, Identifiable {
    case play, analysis, train
    var id: Int { rawValue }
    var name: String { ["対局", "棋譜解析", "学習"][rawValue] }
}

@MainActor @Observable
final class AppModel {
    static let shared = AppModel()
    var tab = Tab.play
    private(set) var home: Home?
    private(set) var models: [ModelInfo] = []
    private(set) var evalFile = ""
    /// 画面の下に短く出す知らせ
    var notice: Notice?
    var alert: String?
    @ObservationIgnored private var saved: [String: Any] = [:]
    @ObservationIgnored private var checked: [String: ModelInfo] = [:]
    @ObservationIgnored private(set) var play: PlayModel!
    @ObservationIgnored private(set) var analysis: AnalysisModel!
    @ObservationIgnored private(set) var train: TrainModel!

    struct Notice: Equatable { var text: String; var file: URL? }

    private init() {
        home = Home.find()
        load()
        play = PlayModel(self)
        analysis = AnalysisModel(self)
        train = TrainModel(self)
        applyEval()
        reloadModels()
    }

    // ---- 設定（前のアプリと同じ settings.json を使う）----
    private func load() {
        if let home, let d = try? Data(contentsOf: home.settings), let j = try? JSONSerialization.jsonObject(with: d) as? [String: Any] { saved = j }
        evalFile = get("eval_file", "")
        if !evalFile.isEmpty, !files.fileExists(atPath: evalFile) { evalFile = "" }
    }
    func get<T>(_ key: String, _ standard: T) -> T { saved[key] as? T ?? standard }
    func set(_ values: [String: Any]) {
        saved.merge(values) { $1 }
        guard let home, let d = try? JSONSerialization.data(withJSONObject: saved, options: [.prettyPrinted, .sortedKeys, .withoutEscapingSlashes]) else { return }
        try? d.write(to: home.settings, options: .atomic)
    }

    func chooseHome() {
        let p = NSOpenPanel()
        p.canChooseDirectories = true
        p.canChooseFiles = false
        p.message = "NNUE_shogi_model のフォルダを選んでください"
        guard p.runModal() == .OK, let u = p.url else { return }
        guard let h = Home(u) else { alert = "選んだフォルダに学習のコード（src/nnue）がありません。NNUE_shogi_model のフォルダを選んでください"; return }
        UserDefaults.standard.set(u.path, forKey: "folder")
        home = h
        load()
        applyEval()
        reloadModels()
        train.reload()
    }

    // ---- 評価関数 ----
    var evalName: String { evalFile.isEmpty ? "駒の点数" : URL(filePath: evalFile).deletingPathExtension().lastPathComponent }

    func use(_ path: String) {
        evalFile = path
        applyEval()
        set(["eval_file": path])
        notice = Notice(text: "評価関数を「\(evalName)」にしました。次に考えるときから使います")
    }
    private func applyEval() {
        play.engine.evalFile = evalFile
        analysis.engine.evalFile = evalFile
    }

    func reloadModels() {
        guard let home else { models = []; return }
        let dir = home.models, known = checked
        Task.detached(priority: .userInitiated) {
            // 中身の確認は 1 つ約 0.1 秒かかるので、変わっていないファイルは前の結果を使う
            let list = ModelFiles.list(dir).map { u -> ModelInfo in
                let a = try? files.attributesOfItem(atPath: u.path)
                if let k = known[u.path], k.size == a?[.size] as? Int, k.modified == a?[.modificationDate] as? Date { return k }
                return ModelFiles.info(u)
            }.sorted { $0.modified > $1.modified }
            await MainActor.run {
                self.checked = Dictionary(uniqueKeysWithValues: list.map { ($0.id, $0) })
                self.models = list
                if !self.evalFile.isEmpty, !list.contains(where: { $0.id == self.evalFile && $0.problem == nil }) { self.evalFile = ""; self.applyEval() }
            }
        }
    }

    func addModel(_ url: URL) {
        guard let home else { return }
        Task.detached {
            var why = ModelFiles.check(url)
            if why == nil { do { try ModelFiles.copy(url, to: home.models.appending(path: url.lastPathComponent)) } catch { why = error.localizedDescription } }
            let problem = why
            await MainActor.run {
                if let problem { self.alert = "\(url.lastPathComponent) を追加できません：\(problem)" } else {
                    self.notice = Notice(text: "\(url.lastPathComponent) を追加しました")
                    self.reloadModels()
                }
            }
        }
    }

    func openKifu(_ url: URL) { if analysis.open(url) { tab = .analysis } }
    func chooseKifu() {
        let p = NSOpenPanel()
        p.allowedContentTypes = kifuTypes
        p.directoryURL = home?.kifu
        if p.runModal() == .OK, let u = p.url { openKifu(u) }
    }
}

@MainActor @Observable
final class PlayModel {
    @ObservationIgnored unowned let app: AppModel
    @ObservationIgnored let engine: EngineSession
    private(set) var game = Game()
    private(set) var human = Side.black
    private(set) var playing = false
    private(set) var thinking = false
    private(set) var status = "手番と考える時間を選んで、対局を始めてください"
    /// 終局の結果。勝った側は引き分けなら nil
    private(set) var result: (winner: Side?, reason: String)?
    private(set) var thought: (text: Thought, board: Board, prev: Move?)?
    /// 途中の局面を見ているとき、その手数
    var look: Int?
    /// 対局の設定
    var side: Side
    var seconds: Int

    init(_ app: AppModel) {
        self.app = app
        engine = EngineSession(hash: app.get("hash_mb", 256))
        let s = Side(rawValue: app.get("human_color", 0)) ?? .black
        (side, human) = (s, s)
        seconds = app.get("play_seconds", 1)
        engine.status = { [weak app] s in app?.notice = .init(text: s) }
    }

    var shown: Int { look ?? game.moves.count }
    var canMove: Bool { playing && !thinking && look == nil && game.board.turn == human }
    var canUndo: Bool { game.moves.count >= (human == .black ? 1 : 2) && (playing || result != nil) }
    var resultText: String? {
        result.map { r in "\(game.moves.count)手で\(r.winner.map { "\($0.name)の勝ち" } ?? "引き分け")（\(r.reason)）" }
    }

    func start() {
        engine.cancel()
        app.set(["human_color": side.rawValue, "play_seconds": seconds])
        game = Game()
        (human, playing, thinking, result, thought, look) = (side, true, false, nil, nil, nil)
        engine.newGame()
        status = "あなたの番です"
        if human == .white { think() }
    }

    func move(_ m: Move) {
        guard canMove, game.info.moves.contains(m) else { return }
        push(m)
        if playing { think() }
    }

    private func push(_ m: Move) {
        game.push(m)
        if let e = game.ending { finish(e.winner, e.reason) }
    }

    private func finish(_ winner: Side?, _ reason: String) {
        engine.cancel()
        (playing, thinking, result) = (false, false, (winner, reason))
        status = winner == nil ? "引き分けです" : winner == human ? "あなたの勝ちです" : "エンジンの勝ちです"
    }

    private func think() {
        thinking = true
        status = "エンジンが考えています"
        let b = game.board, prev = game.moves.last
        engine.go(game.position(), "btime 0 wtime 0 byoyomi \(seconds * 1000)", info: { [weak self] t in
            self?.thought = (t, b, prev)
        }, done: { [weak self] best, t in
            guard let self else { return }
            thinking = false
            if t.depth > 0 { thought = (t, b, prev) }
            if best == "resign" { finish(human, "投了") }
            else if best == "win" { game.info.canDeclare ? finish(human.other, "入玉宣言") : finish(human, "条件を満たさない入玉宣言") }
            else if let m = Move(usi: best), game.info.moves.contains(m) {
                push(m)
                if playing { status = "あなたの番です" }
            } else { finish(human, "エンジンの反則手 \(best)") }
        }, fail: { [weak self] why in
            guard let self else { return }
            thinking = false
            status = why + "。「待った」で 1 手戻すと、続けられます"
        })
    }

    /// 自分が最後に指した手の前まで戻す
    func undo() {
        guard canUndo else { return }
        engine.cancel()
        game.pop()
        if game.board.turn != human { game.pop() }
        (playing, thinking, result, thought, look) = (true, false, nil, nil, nil)
        status = "あなたの番です（1手戻しました）"
    }
    func resign() { if playing { finish(human.other, "投了") } }
    func declare() { if canMove, game.info.canDeclare { finish(human, "入玉宣言") } }

    func save() {
        guard let home = app.home else { app.alert = "保存先のフォルダが決まっていません"; return }
        let f = DateFormatter()
        f.locale = Locale(identifier: "en_US_POSIX")
        f.dateFormat = "yyyyMMdd_HHmmss"
        let url = home.kifu.appending(path: f.string(from: .now) + ".kif")
        var end: String?
        if let r = result { end = r.reason.hasPrefix("千日手") ? "千日手" : r.reason == "入玉宣言" ? "入玉宣言" : r.reason == "手数の上限" ? "持将棋" : "投了" }
        let text = Kifu.write(start: game.boards[0], moves: game.moves, black: human == .black ? "あなた" : "NNUEエンジン",
                              white: human == .white ? "あなた" : "NNUEエンジン", ending: end ?? "中断", result: result == nil ? "中断" : result?.winner.map { "\($0.name)の勝ち" } ?? end)
        do {
            try files.createDirectory(at: home.kifu, withIntermediateDirectories: true)
            // KIF（.kif）は Shift_JIS で書くのが決まり
            try (text.data(using: .shiftJIS) ?? Data(text.utf8)).write(to: url, options: .atomic)
            app.notice = .init(text: "棋譜を保存しました：\(url.lastPathComponent)", file: url)
        } catch { app.alert = "棋譜を保存できませんでした：\(error.localizedDescription)" }
    }

    func sendToAnalysis() {
        app.analysis.set(game, title: "この対局", players: human == .black ? ("あなた", "エンジン") : ("エンジン", "あなた"), ending: resultText ?? "")
        app.tab = .analysis
    }
}

@MainActor @Observable
final class AnalysisModel {
    @ObservationIgnored unowned let app: AppModel
    @ObservationIgnored let engine = EngineSession(hash: 64)
    private(set) var game = Game()
    private(set) var title: String?
    private(set) var players = ("", "")
    private(set) var ending = ""
    /// 各局面の評価値（先手から見た値）と読み筋
    private(set) var scores: [Int?] = [nil]
    private(set) var lines: [[String]] = [[]]
    private(set) var running = false
    private(set) var problem: String?
    var selected = 0
    var millis: Int
    @ObservationIgnored private var used: (String, Int)?

    init(_ app: AppModel) {
        self.app = app
        millis = app.get("analysis_ms", 500)
    }

    var doneCount: Int { scores.reduce(0) { $0 + ($1 == nil ? 0 : 1) } }
    var finished: Bool { doneCount == scores.count }

    func open(_ url: URL) -> Bool {
        do {
            let k = try Kifu(contentsOf: url)
            guard !k.moves.isEmpty else { throw KifuError(message: "指し手が見つかりません") }
            let g = try Game(start: k.start, moves: k.moves)
            set(g, title: url.lastPathComponent, players: (k.black, k.white), ending: k.ending)
            if g.moves.count < k.moves.count { app.alert = "\(g.moves.count + 1) 手目に指せない手があるので、その手前まで読み込みました" }
            return true
        } catch {
            app.alert = "\(url.lastPathComponent) を読めませんでした：\(error.localizedDescription)"
            return false
        }
    }

    func set(_ g: Game, title: String, players: (String, String), ending: String) {
        stop()
        (game, self.title, self.players, self.ending, selected, problem) = (g, title, players, ending, 0, nil)
        clear()
    }
    private func clear() {
        scores = .init(repeating: nil, count: game.boards.count)
        lines = .init(repeating: [], count: game.boards.count)
        used = nil
    }

    func start() {
        // 前と違うモデルや時間、または終わったあとにもう一度始めたときは、最初から読み直す
        if finished || (used != nil && used! != (app.evalFile, millis)) { clear() }
        used = (app.evalFile, millis)
        app.set(["analysis_ms": millis])
        (running, problem) = (true, nil)
        next()
    }
    func stop() {
        guard running else { return }
        running = false
        engine.cancel()
    }

    private func next() {
        guard running, let i = scores.firstIndex(of: nil) else { running = false; return }
        let turn = game.boards[i].turn
        if game.infos[i].moves.isEmpty {  // 詰んでいる局面は、手番側の負け
            scores[i] = turn == .black ? -30000 : 30000
            return next()
        }
        engine.go(game.position(at: i), "movetime \(millis)", info: { _ in }, done: { [weak self] best, t in
            guard let self, running else { return }
            scores[i] = best == "win" ? (turn == .black ? 30000 : -30000) : t.score(turn: turn) ?? 0
            lines[i] = t.pv
            next()
        }, fail: { [weak self] why in
            self?.running = false
            self?.problem = why
        })
    }

    /// i 手目で、指した側の勝率がどれだけ下がったか（0〜1）
    func loss(_ i: Int) -> Double? {
        guard i > 0, let a = scores[i - 1], let b = scores[i] else { return nil }
        let d = winRate(a) - winRate(b)
        return game.boards[i - 1].turn == .black ? d : -d
    }
}

@MainActor @Observable
final class TrainModel {
    @ObservationIgnored unowned let app: AppModel
    var log: [String] = []
    // ドライブ
    var drive: String
    var autoImport: Bool
    private(set) var busy: String?
    private(set) var dataSets: [String] = []
    // 教師データ作り
    var name: String
    var count: Int
    var depth: Int
    var threads: Int
    var randomMoves: Int
    var seed: Int
    private(set) var generating = false
    private(set) var stopping = false
    private(set) var progress: (games: Int, records: Int)?
    private(set) var genLog: [String] = []
    // 棋譜の変換
    var source = ""
    var convertName = "kifu1"
    var draws = false
    private(set) var converting = false
    private(set) var convertLog: [String] = []
    @ObservationIgnored private var job: Job?
    @ObservationIgnored private var out: URL?
    @ObservationIgnored private var timer: Timer?

    init(_ app: AppModel) {
        self.app = app
        drive = app.get("drive_dir", "")
        autoImport = app.get("auto_import", true)
        let g: [String: Any] = app.get("gensfen", [:]), cores = ProcessInfo.processInfo.activeProcessorCount
        name = g["name"] as? String ?? "selfplay_gen1"
        count = g["count"] as? Int ?? 1_000_000
        depth = g["depth"] as? Int ?? 6
        threads = min(g["threads"] as? Int ?? 4, cores)
        randomMoves = g["random_moves"] as? Int ?? 8
        seed = g["seed"] as? Int ?? 1
        reload()
        Timer.scheduledTimer(withTimeInterval: 60, repeats: true) { _ in
            MainActor.assumeIsolated { [weak self] in if let self, autoImport, !drive.isEmpty { importModels(quiet: true) } }
        }
    }

    func reload() {
        guard let home = app.home else { dataSets = []; return }
        let all = (try? files.contentsOfDirectory(at: home.data, includingPropertiesForKeys: nil)) ?? []
        dataSets = all.filter { !ModelFiles.list($0).isEmpty }.map(\.lastPathComponent).sorted()
    }

    // ---- ドライブ ----
    private var driveURL: URL? {
        let t = (drive as NSString).expandingTildeInPath
        guard !t.isEmpty, files.fileExists(atPath: URL(filePath: t).deletingLastPathComponent().path) else { return nil }
        return URL(filePath: t)
    }
    func saveDrive() { app.set(["drive_dir": drive, "auto_import": autoImport]) }

    func findDrive() {
        busy = "ドライブを探しています"
        Task.detached {
            let u = Drive.find()
            await MainActor.run {
                self.busy = nil
                if let u { self.drive = u.path; self.saveDrive(); self.log.append("見つけました：\(u.path)") }
                else { self.log.append("Google ドライブのフォルダが見つかりません。パソコン版 Google ドライブを入れて、ログインしてください") }
            }
        }
    }

    private func withDrive(_ what: String, quiet: Bool = false, _ work: @escaping @Sendable (Home, URL) throws -> [String]) {
        guard busy == nil else { return }
        guard let home = app.home, let d = driveURL else {
            if !quiet { app.alert = "先に、ドライブの shogi_nnue フォルダを設定してください" }
            return
        }
        if !quiet { busy = what }
        Task.detached {
            let lines: [String]
            do { lines = try work(home, d) } catch { lines = quiet ? [] : ["\(what)：失敗しました（\(error.localizedDescription)）"] }
            await MainActor.run {
                if !quiet { self.busy = nil }
                self.log += lines
                if lines.contains(where: { $0.hasPrefix("取り込みました") }) {
                    self.app.notice = .init(text: "新しいモデルを取り込みました。右上の「評価関数」で選べます")
                    self.app.reloadModels()
                }
            }
        }
    }

    func exportCode() {
        withDrive("学習コードを書き出しています") { home, d in
            try Drive.exportCode(home, to: d)
            return ["学習コードを書き出しました。Colab で \(d.lastPathComponent)/train_nnue_colab.ipynb を開いてください"]
        }
    }
    func exportData(_ set: String) {
        withDrive("教師データを送っています") { home, d in
            let n = try Drive.exportData(home.data.appending(path: set), to: d)
            return ["\(n) 個のファイルを送りました。ノートブックの SELFPLAY_NAME に '\(set)' と書いてください"]
        }
    }
    func importModels(quiet: Bool) {
        withDrive("モデルを取り込んでいます", quiet: quiet) { home, d in
            let r = try ModelFiles.importNew(from: d, to: home.models)
            var out = r.added.map { "取り込みました：\($0)" }
            if !quiet { out += r.skipped.map { "取り込まなかったもの：\($0)" }; if out.isEmpty { out = ["新しいモデルはありませんでした"] } }
            return out
        }
    }

    // ---- 教師データ作り ----
    static func problem(_ name: String) -> String? {
        name.isEmpty ? "名前を入れてください" : name.contains("/") || name.hasPrefix(".") ? "名前に「/」や、先頭の「.」は使えません" : nil
    }

    func generate() {
        guard let home = app.home, !generating, Self.problem(name) == nil else { return }
        app.set(["gensfen": ["name": name, "count": count, "depth": depth, "threads": threads, "random_moves": randomMoves, "seed": seed]])
        let g = home.data.appending(path: "\(name)/g.bin")
        var args = ["gensfen", "--out", g.path, "--count", "\(count)", "--depth", "\(depth)", "--threads", "\(threads)", "--random-moves", "\(randomMoves)", "--seed", "\(seed)"]
        if !app.evalFile.isEmpty { args += ["--eval", app.evalFile] }
        do {
            try files.createDirectory(at: g.deletingLastPathComponent(), withIntermediateDirectories: true)
            out = g
            genLog = []
            progress = nil
            job = try Job(engineURL, args, line: { [weak self] in self?.genLog.append($0.replacingOccurrences(of: "info: ", with: "")) }, done: { [weak self] code in
                guard let self else { return }
                poll()
                timer?.invalidate()
                (generating, stopping, job) = (false, false, nil)
                if code != 0 { genLog.append("終了しました（終了コード \(code)）") }
                reload()
                if NSApp.isActive == false { NSApp.requestUserAttention(.informationalRequest) }
            })
            generating = true
            timer = .scheduledTimer(withTimeInterval: 1, repeats: true) { _ in MainActor.assumeIsolated { [weak self] in self?.poll() } }
        } catch { app.alert = "始められませんでした：\(error.localizedDescription)" }
    }
    func stopGenerating() {
        guard generating, let out else { return }
        try? Data().write(to: URL(filePath: out.path + ".stop"))
        stopping = true
    }
    func kill() { job?.terminate() }
    private func poll() {
        guard let out, let d = try? Data(contentsOf: URL(filePath: out.path + ".progress.json")), let j = try? JSONSerialization.jsonObject(with: d) as? [String: Any] else { return }
        progress = (j["games"] as? Int ?? 0, j["records"] as? Int ?? 0)
    }

    // ---- 棋譜の変換 ----
    func convert() {
        guard let home = app.home, !converting else { return }
        guard files.isExecutableFile(atPath: home.python.path) else { app.alert = "Python の環境がありません。フォルダの Setup.command を実行してください"; return }
        let args = ["-m", "nnue.convert", "--input", source, "--out", home.data.appending(path: convertName).path] + (draws ? ["--draws"] : [])
        convertLog = []
        do {
            _ = try Job(home.python, args, folder: home.url, env: ["PYTHONPATH": home.url.appending(path: "src").path, "PYTHONUNBUFFERED": "1"],
                        line: { [weak self] in self?.convertLog.append($0) }, done: { [weak self] code in
                self?.converting = false
                self?.convertLog.append(code == 0 ? "変換が終わりました" : "失敗しました（終了コード \(code)）")
                self?.reload()
            })
            converting = true
        } catch { app.alert = "変換を始められませんでした：\(error.localizedDescription)" }
    }
}
