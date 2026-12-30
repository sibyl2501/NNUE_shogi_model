// アプリの将棋の処理（native/Shogi.swift・Engine.swift）を、画面なしで動かす。tests/test_native.py から使う
import AppKit
@main struct Check {
    @MainActor static func main() throws {
        let a = CommandLine.arguments
        switch a[1] {
        case "replay":  // 1行 = 開始SFEN|手... → 各局面の SFEN と駒の点数、棋譜の表記
            while let l = readLine() {
                let f = l.components(separatedBy: "|"), ms = f[1].split(separator: " ").map { Move(usi: String($0))! }
                var b = Board(sfen: f[0])!, prev: Move?
                for m in ms {
                    precondition(Move(usi: m.usi) == m)
                    let t = b.text(m, after: prev, forFile: true)
                    b.apply(m); prev = m
                    precondition(Board(sfen: b.sfen) == b)
                    print(b.sfen, b.material, t, separator: "\t")
                }
            }
        case "kif":  // 1行 = 手... → KIF を書く
            var n = 0
            while let l = readLine() {
                let ms = l.split(separator: " ").map { Move(usi: String($0))! }
                let s = Kifu.write(start: Board(), moves: ms, black: "あなた", white: "NNUEエンジン", ending: "投了", result: n % 2 == 0 ? "先手の勝ち" : "後手の勝ち")
                try (s.data(using: .shiftJIS) ?? Data()).write(to: URL(filePath: "\(a[2])/\(n).kif")); n += 1
            }
        case "read":
            for p in a[2...] {
                do { let k = try Kifu(contentsOf: URL(filePath: p)), g = try Game(start: k.start, moves: k.moves)
                    print(p.components(separatedBy: "/").last!, g.moves.count == k.moves.count, k.black, k.white, k.ending, k.start.sfen, k.moves.map(\.usi).joined(separator: " "), g.ending.map { "\($0.reason)" } ?? "-", separator: "\t")
                } catch { print(p.components(separatedBy: "/").last!, "ERR", error.localizedDescription, separator: "\t") }
            }
        case "end":  // 手... → 終局の判定
            while let l = readLine() {
                let g = try Game(start: Board(sfen: l.components(separatedBy: "|")[0])!, moves: l.components(separatedBy: "|")[1].split(separator: " ").map { Move(usi: String($0))! })
                print(g.moves.count, g.ending.map { "\($0.winner?.name ?? "引き分け") \($0.reason)" } ?? "-")
            }
        default: break
        }
    }
}
