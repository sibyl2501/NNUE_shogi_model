// エンジン（Rust）との会話。エンジンはアプリの中に入っていて、別のプロセスとして動かす。
import Foundation

let engineURL = Bundle.main.url(forAuxiliaryExecutable: "shogi-nnue-engine")
    ?? URL(fileURLWithPath: CommandLine.arguments[0]).deletingLastPathComponent().appendingPathComponent("shogi-nnue-engine")

/// 探索の途中経過・結果。評価値は手番側から見た値
struct Thought: Equatable {
    var cp: Int?
    var mate: Int?
    var depth = 0, nodes = 0, nps = 0
    var pv: [String] = []

    /// info の行を読んで上書きする
    mutating func read(_ line: String) {
        let t = line.split(separator: " ").map(String.init)
        var i = 1
        while i < t.count {
            let next = i + 1 < t.count ? t[i + 1] : ""
            switch t[i] {
            case "depth": depth = Int(next) ?? depth; i += 2
            case "nodes": nodes = Int(next) ?? nodes; i += 2
            case "nps": nps = Int(next) ?? nps; i += 2
            case "score":
                if i + 2 < t.count {
                    if next == "cp" { cp = Int(t[i + 2]); mate = nil } else { mate = Int(t[i + 2]); cp = nil }
                }
                i += 3
            case "pv": pv = Array(t[(i + 1)...]); return
            case "string": return
            default: i += 1
            }
        }
    }

    /// 先手から見た評価値。詰みは ±30000
    func score(turn: Side) -> Int? {
        let v: Int
        if let mate { v = mate > 0 ? 30000 - mate : -30000 - mate } else if let cp { v = cp } else { return nil }
        return turn == .black ? v : -v
    }
}

/// 評価値（先手から見た値）の表記
func scoreText(_ v: Int) -> String {
    if abs(v) >= 29000 { let n = 30000 - abs(v); return (v > 0 ? "先手勝ち" : "後手勝ち") + (n > 0 ? "（\(n)手詰め）" : "") }
    return v > 0 ? "+\(v)" : "\(v)"
}
/// 先手の勝率。エンジンの学習と同じ式
func winRate(_ v: Int) -> Double { 1 / (1 + exp(-Double(v) / 600)) }

/// USI でエンジンに考えさせる。考えている途中で次を頼まれたら、前の分を止めてから順に進む。
@MainActor
final class EngineSession {
    private struct Request {
        var id: Int
        var info: (Thought) -> Void
        var done: (String, Thought) -> Void
        var fail: (String) -> Void
    }
    private var process: Process?
    private var input: FileHandle?
    private var buffer = Data()
    private var waiting: [Request] = []  // 先頭が、いま考えているもの
    private var thought = Thought()
    private var nextID = 0, activeID = 0, generation = 0
    private var running: (eval: String, hash: Int)?
    var evalFile = ""
    let hash: Int
    /// 評価関数を読めたか、などの一言
    var status: (String) -> Void = { _ in }

    init(hash: Int) { self.hash = hash }

    func go(_ position: String, _ limit: String, info: @escaping (Thought) -> Void, done: @escaping (String, Thought) -> Void, fail: @escaping (String) -> Void) {
        cancel()
        do {
            if process?.isRunning != true || running?.eval != evalFile { try launch() }
            nextID += 1
            activeID = nextID
            if waiting.isEmpty { thought = Thought() }
            waiting.append(Request(id: nextID, info: info, done: done, fail: fail))
            try send("position \(position)\ngo \(limit)")
        } catch {
            waiting = []
            close()
            fail("エンジンを動かせません：\(error.localizedDescription)")
        }
    }

    /// いま考えている分をやめる。結果は届かない
    func cancel() {
        activeID = 0
        if !waiting.isEmpty { try? send("stop") }
    }

    func newGame() { if process?.isRunning == true { try? send("usinewgame") } }

    func close() {
        generation += 1
        try? send("stop\nquit")
        process = nil
        input = nil
        waiting = []
        buffer = Data()
    }

    private func send(_ s: String) throws { try input?.write(contentsOf: Data((s + "\n").utf8)) }

    private func launch() throws {
        close()
        let p = Process(), i = Pipe(), o = Pipe(), g = generation
        p.executableURL = engineURL
        p.standardInput = i
        p.standardOutput = o
        p.standardError = FileHandle.nullDevice
        o.fileHandleForReading.readabilityHandler = { h in
            let d = h.availableData
            if d.isEmpty { h.readabilityHandler = nil }
            DispatchQueue.main.async { MainActor.assumeIsolated { [weak self] in self?.receive(d, g) } }
        }
        try p.run()
        (process, input, running) = (p, i.fileHandleForWriting, (evalFile, hash))
        try send("usi\nsetoption name USI_Hash value \(hash)\nsetoption name EvalFile value \(evalFile.isEmpty ? "<empty>" : evalFile)\nisready")
    }

    private func receive(_ d: Data, _ g: Int) {
        guard g == generation else { return }
        if d.isEmpty {  // エンジンが終了した
            let r = waiting.first { $0.id == activeID }
            close()
            r?.fail("エンジンが止まりました")
            return
        }
        buffer.append(d)
        while let n = buffer.firstIndex(of: 10) {
            let line = String(decoding: buffer[buffer.startIndex..<n], as: UTF8.self)
            buffer.removeSubrange(buffer.startIndex...n)
            handle(line)
        }
    }

    private func handle(_ line: String) {
        if line.hasPrefix("info string") {
            if line.contains("could not be loaded") { status("評価関数を読めないので、駒の点数で動いています") }
            else if line.contains(" loaded ") { status("評価関数を読み込みました") }
        } else if line.hasPrefix("info ") {
            thought.read(line)
            if let r = waiting.first, r.id == activeID { r.info(thought) }
        } else if line.hasPrefix("bestmove"), !waiting.isEmpty {
            let r = waiting.removeFirst(), t = thought
            thought = Thought()
            if r.id == activeID {
                activeID = 0
                r.done(line.split(separator: " ").dropFirst().first.map(String.init) ?? "resign", t)
            }
        }
    }
}

/// 局面のルール（合法手・王手・入玉宣言）をエンジンに聞く。合法手は cshogi と約10万局面で照合済み。
@MainActor
final class Rules {
    static let shared = Rules()
    struct Info: Equatable {
        var moves: [Move] = []
        var check = false, canDeclare = false
    }
    private var input: FileHandle?, output: FileHandle?, process: Process?
    private var rest = Data()

    func info(_ boards: [Board]) throws -> [Info] {
        if process?.isRunning != true {
            let p = Process(), i = Pipe(), o = Pipe()
            p.executableURL = engineURL
            p.arguments = ["movelist"]
            (p.standardInput, p.standardOutput, p.standardError) = (i, o, FileHandle.nullDevice)
            try p.run()
            (process, input, output, rest) = (p, i.fileHandleForWriting, o.fileHandleForReading, Data())
        }
        var out: [Info] = []
        for start in stride(from: 0, to: boards.count, by: 100) {  // パイプが詰まらないよう、少しずつ送る
            let part = boards[start..<min(start + 100, boards.count)]
            try input!.write(contentsOf: Data(part.map { $0.sfen + "\n" }.joined().utf8))
            for _ in part {
                while !rest.contains(10) {
                    let d = output!.availableData
                    if d.isEmpty { process = nil; throw KifuError(message: "エンジンから答えがありません") }
                    rest.append(d)
                }
                let n = rest.firstIndex(of: 10)!
                let f = String(decoding: rest[rest.startIndex..<n], as: UTF8.self).components(separatedBy: "|")
                rest.removeSubrange(rest.startIndex...n)
                guard f.count == 3 else {
                    // 残りの答えが次の質問の答えに混ざらないよう、起動し直す
                    process?.terminate()
                    process = nil
                    throw KifuError(message: "正しくない局面です")
                }
                out.append(Info(moves: f[0].split(separator: " ").compactMap { Move(usi: String($0)) },
                                check: f[1].contains("1"), canDeclare: f[2].contains("1")))
            }
        }
        return out
    }
    func info(_ b: Board) -> Info { (try? info([b]).first) ?? Info() }
}

/// 開始局面からの手順と、各局面の情報
struct Game {
    private(set) var moves: [Move] = []
    private(set) var boards: [Board]
    private(set) var infos: [Rules.Info]

    @MainActor init(start: Board = Board()) { (boards, infos) = ([start], [Rules.shared.info(start)]) }

    /// 棋譜から作る。指せない手があれば、その手前まで
    @MainActor init(start: Board, moves all: [Move]) throws {
        var bs = [start]
        for m in all { var b = bs.last!; b.apply(m); bs.append(b) }
        // 玉が取られるような壊れた棋譜でも、指せる所までは読めるようにする
        let legal = try Rules.shared.info(Array(bs.prefix(1)))
        var list = legal, n = 0
        if let rest = try? Rules.shared.info(Array(bs.dropFirst())) { list += rest } else {
            for b in bs.dropFirst() { guard let i = try? Rules.shared.info([b]).first else { break }; list.append(i) }
        }
        while n < all.count, n + 1 < list.count, list[n].moves.contains(all[n]) { n += 1 }
        (moves, boards, infos) = (Array(all.prefix(n)), Array(bs.prefix(n + 1)), Array(list.prefix(n + 1)))
    }

    var board: Board { boards.last! }
    var info: Rules.Info { infos.last! }

    @MainActor mutating func push(_ m: Move) {
        var b = board
        b.apply(m)
        moves.append(m)
        boards.append(b)
        infos.append(Rules.shared.info(b))
    }
    mutating func pop() { if !moves.isEmpty { moves.removeLast(); boards.removeLast(); infos.removeLast() } }

    func position(at n: Int? = nil) -> String {
        let m = moves.prefix(n ?? moves.count)
        return "sfen \(boards[0].sfen)" + (m.isEmpty ? "" : " moves " + m.map(\.usi).joined(separator: " "))
    }
    func text(_ i: Int) -> String { boards[i].turn.mark + boards[i].text(moves[i], after: i > 0 ? moves[i - 1] : nil) }

    /// 終局していれば（勝った側。引き分けは nil, 理由）
    var ending: (winner: Side?, reason: String)? {
        if info.moves.isEmpty { return (board.turn.other, "詰み") }
        let key = board.key, same = boards.indices.filter { boards[$0].key == key }
        if same.count >= 4 {
            // くり返しの間、片方がずっと王手をかけていたら、その側の負け
            let cycle = (same[0] + 1)..<boards.count
            for s in [Side.black, .white] where cycle.allSatisfy({ boards[$0].turn == s || infos[$0].check }) {
                return (s.other, "連続王手の千日手")
            }
            return (nil, "千日手")
        }
        if moves.count >= 512 { return (nil, "手数の上限") }
        return nil
    }
}
