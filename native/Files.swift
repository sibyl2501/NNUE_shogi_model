// アプリのフォルダ、設定、評価関数ファイル（モデル）、Google ドライブとの受け渡し
import AppKit

let files = FileManager.default

/// このアプリが使うフォルダ（リポジトリの一番上）。アプリをどこに置いても使えるように、場所を保存しておく
struct Home: Equatable {
    var url: URL
    var models: URL { url.appending(path: "models/nnue") }
    var data: URL { url.appending(path: "data/nnue") }
    var kifu: URL { url.appending(path: "kifu") }
    var settings: URL { url.appending(path: "settings.json") }
    var python: URL { url.appending(path: ".venv/bin/python3") }

    init?(_ url: URL) {
        guard files.fileExists(atPath: url.appending(path: "src/nnue/train.py").path) else { return nil }
        self.url = url
    }

    static func find() -> Home? {
        var list: [String] = []
        if let p = UserDefaults.standard.string(forKey: "folder") { list.append(p) }
        // アプリを作ったときのリポジトリの場所（scripts/bundle.sh が書き込む）
        if let p = Bundle.main.object(forInfoDictionaryKey: "ShogiFolder") as? String { list.append(p) }
        list.append(Bundle.main.bundleURL.deletingLastPathComponent().path)
        list.append(Bundle.main.bundleURL.deletingLastPathComponent().appending(path: "NNUE_shogi_model").path)
        return list.lazy.compactMap { Home(URL(filePath: $0)) }.first
    }
}

struct ModelInfo: Identifiable, Equatable, Sendable {
    var url: URL
    var size = 0
    var modified = Date.distantPast
    var description = ""
    var problem: String?
    var id: String { url.path }
    var name: String { url.deletingPathExtension().lastPathComponent }
}

/// 時間のかかるファイルの処理。画面が止まらないよう、必ず裏のスレッドで呼ぶ
enum ModelFiles {
    static func info(_ url: URL) -> ModelInfo {
        var m = ModelInfo(url: url)
        let a = try? files.attributesOfItem(atPath: url.path)
        m.size = a?[.size] as? Int ?? 0
        m.modified = a?[.modificationDate] as? Date ?? .distantPast
        m.description = describe(url)
        m.problem = check(url)
        return m
    }

    /// 見出しの説明文を読む（印 8 バイト、版、構造名、説明の順）
    private static func describe(_ url: URL) -> String {
        guard let h = try? FileHandle(forReadingFrom: url), let d = try? h.read(upToCount: 1 << 16), d.starts(with: Data("SHOGINNU".utf8)) else { return "" }
        let b = [UInt8](d)
        var pos = 12, out = ""
        for _ in 0..<2 {
            guard pos + 4 <= b.count else { return "" }
            let n = (0..<4).reduce(0) { $0 | Int(b[pos + $1]) << (8 * $1) }
            guard n < 60000, pos + 4 + n <= b.count else { return "" }
            out = String(decoding: b[(pos + 4)..<(pos + 4 + n)], as: UTF8.self)
            pos += 4 + n
        }
        return out
    }

    /// エンジンに実際に読ませて確かめる（形式・大きさ・チェックサム）。使えなければ理由を返す
    static func check(_ url: URL) -> String? {
        let p = Process(), e = Pipe()
        p.executableURL = engineURL
        p.arguments = ["evalsfen", url.path]
        (p.standardInput, p.standardOutput, p.standardError) = (FileHandle.nullDevice, FileHandle.nullDevice, e)
        do { try p.run() } catch { return "エンジンを動かせません" }
        let d = e.fileHandleForReading.readDataToEndOfFile()
        p.waitUntilExit()
        if p.terminationStatus == 0 { return nil }
        return String(decoding: d, as: UTF8.self).replacingOccurrences(of: "error: ", with: "").trimmingCharacters(in: .whitespacesAndNewlines)
    }

    static func list(_ dir: URL) -> [URL] {
        ((try? files.contentsOfDirectory(at: dir, includingPropertiesForKeys: nil)) ?? []).filter { $0.pathExtension == "bin" }
    }

    /// 仮の名前で写してから置き換える（途中で止まっても、壊れたファイルが残らない）
    static func copy(_ src: URL, to dst: URL) throws {
        try files.createDirectory(at: dst.deletingLastPathComponent(), withIntermediateDirectories: true)
        let tmp = dst.deletingLastPathComponent().appending(path: dst.lastPathComponent + ".tmp")
        try? files.removeItem(at: tmp)
        try files.copyItem(at: src, to: tmp)
        if files.fileExists(atPath: dst.path) { _ = try files.replaceItemAt(dst, withItemAt: tmp) } else { try files.moveItem(at: tmp, to: dst) }
    }

    /// ドライブの models/ にある新しいモデルを取り込む
    static func importNew(from drive: URL, to models: URL) throws -> (added: [String], skipped: [String]) {
        var added: [String] = [], skipped: [String] = []
        for src in list(drive.appending(path: "models")).sorted(by: { $0.path < $1.path }) {
            let dst = models.appending(path: src.lastPathComponent)
            let a = try files.attributesOfItem(atPath: src.path)
            if let b = try? files.attributesOfItem(atPath: dst.path), a[.size] as? Int == b[.size] as? Int,
               let x = a[.modificationDate] as? Date, let y = b[.modificationDate] as? Date, y.timeIntervalSince(x) > -1 { continue }
            if let why = check(src) { skipped.append("\(src.lastPathComponent)（\(why)）"); continue }
            try copy(src, to: dst)
            let q = src.appendingPathExtension("quant.json")  // 整数化の確認結果
            if files.fileExists(atPath: q.path) { try copy(q, to: dst.appendingPathExtension("quant.json")) }
            added.append(src.lastPathComponent)
        }
        return (added, skipped)
    }
}

enum Drive {
    /// 「パソコン版 Google ドライブ」のマイドライブから shogi_nnue フォルダを探す。直下と、1 つ下のフォルダまで見る
    static func find() -> URL? {
        let cloud = files.homeDirectoryForCurrentUser.appending(path: "Library/CloudStorage")
        let roots = ((try? files.contentsOfDirectory(at: cloud, includingPropertiesForKeys: nil)) ?? [])
            .filter { $0.lastPathComponent.hasPrefix("GoogleDrive-") }
            .flatMap { r in ["マイドライブ", "My Drive"].map { r.appending(path: $0) } }
            .filter { files.fileExists(atPath: $0.path) }
        for r in roots {
            let folders = [r] + ((try? files.contentsOfDirectory(at: r, includingPropertiesForKeys: [.isDirectoryKey])) ?? [])
            if let hit = folders.map({ $0.appending(path: "shogi_nnue") }).first(where: { files.fileExists(atPath: $0.path) }) { return hit }
        }
        return roots.first?.appending(path: "shogi_nnue")
    }

    /// 学習に要るコードだけを shogi_nnue/code/ に書き出す。Colab はここから読む
    static func exportCode(_ home: Home, to drive: URL) throws {
        let code = drive.appending(path: "code"), book = "notebooks/train_nnue_colab.ipynb"
        for f in try files.contentsOfDirectory(at: home.url.appending(path: "src/nnue"), includingPropertiesForKeys: nil) where f.pathExtension == "py" {
            try ModelFiles.copy(f, to: code.appending(path: "src/nnue/\(f.lastPathComponent)"))
        }
        // 前の版にあって、今はないファイルを残さない
        for f in try files.contentsOfDirectory(at: code.appending(path: "src/nnue"), includingPropertiesForKeys: nil)
        where f.pathExtension == "py" && !files.fileExists(atPath: home.url.appending(path: "src/nnue/\(f.lastPathComponent)").path) {
            try files.removeItem(at: f)
        }
        try ModelFiles.copy(home.url.appending(path: "pyproject.toml"), to: code.appending(path: "pyproject.toml"))
        try ModelFiles.copy(home.url.appending(path: book), to: code.appending(path: book))
        try ModelFiles.copy(home.url.appending(path: book), to: drive.appending(path: "train_nnue_colab.ipynb"))
    }

    static func exportData(_ dir: URL, to drive: URL) throws -> Int {
        let list = try files.contentsOfDirectory(at: dir, includingPropertiesForKeys: nil).filter { ["bin", "json"].contains($0.pathExtension) }
        for f in list { try ModelFiles.copy(f, to: drive.appending(path: "data/\(dir.lastPathComponent)/\(f.lastPathComponent)")) }
        return list.count
    }
}

/// 出力を 1 行ずつ受け取りながら、ほかのプログラムを動かす
@MainActor
final class Job {
    private let process = Process()
    var running: Bool { process.isRunning }

    init(_ exe: URL, _ args: [String], folder: URL? = nil, env: [String: String] = [:], line: @escaping (String) -> Void, done: @escaping (Int32) -> Void) throws {
        let o = Pipe()
        process.executableURL = exe
        process.arguments = args
        process.currentDirectoryURL = folder
        process.environment = ProcessInfo.processInfo.environment.merging(env) { $1 }
        (process.standardInput, process.standardOutput, process.standardError) = (FileHandle.nullDevice, o, o)
        try process.run()
        let p = process
        Thread.detachNewThread {
            var rest = Data()
            while true {
                let d = o.fileHandleForReading.availableData
                if d.isEmpty { break }
                rest.append(d)
                while let n = rest.firstIndex(of: 10) {
                    let s = String(decoding: rest[rest.startIndex..<n], as: UTF8.self)
                    rest.removeSubrange(rest.startIndex...n)
                    DispatchQueue.main.async { line(s) }
                }
            }
            p.waitUntilExit()
            let last = String(decoding: rest, as: UTF8.self), code = p.terminationStatus
            DispatchQueue.main.async { if !last.isEmpty { line(last) }; done(code) }
        }
    }
    func terminate() { process.terminate() }
}
