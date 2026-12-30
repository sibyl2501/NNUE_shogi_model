// 将棋の盤・指し手の表記・棋譜（KIF・CSA）の読み書き。
// 「どの手が指せるか」はここでは判断せず、cshogi と照合済みのエンジンに聞く（Engine.swift の Rules）。
import AppKit

/// 駒の番号はエンジン（engine/src/types.rs）と同じ：歩1 香2 桂3 銀4 角5 飛6 金7 玉8、成ると +8、後手は +16
typealias Piece = Int

enum Side: Int, Codable {
    case black = 0, white = 1
    var other: Side { self == .black ? .white : .black }
    var name: String { self == .black ? "先手" : "後手" }
    var mark: String { self == .black ? "▲" : "△" }
}

private let sfenLetters: [Character] = [" ", "P", "L", "N", "S", "B", "R", "G", "K"]
private let pieceNames = ["", "歩", "香", "桂", "銀", "角", "飛", "金", "玉", "と", "成香", "成桂", "成銀", "馬", "龍"]
private let pieceGlyphs = ["", "歩", "香", "桂", "銀", "角", "飛", "金", "玉", "と", "杏", "圭", "全", "馬", "龍"]
private let kanjiDigits = Array("一二三四五六七八九")
private let wideDigits = Array("１２３４５６７８９")

func pieceSide(_ p: Piece) -> Side { p & 16 != 0 ? .white : .black }
func pieceGlyph(_ p: Piece) -> String { pieceGlyphs[p & 15] }
/// 駒の日本語名（棋譜用）
func pieceName(_ p: Piece) -> String { pieceNames[p & 15] }

/// 升：筋 × 9 ＋ 段（1一 = 0、9九 = 80）
func squareName(_ sq: Int) -> String { "\(sq / 9 + 1)\(Character(UnicodeScalar(UInt8(97 + sq % 9))))" }

struct Move: Equatable, Hashable {
    var from: Int?      // nil なら駒打ち
    var drop: Piece = 0 // 駒打ちの駒（1〜7）
    var to: Int
    var promote = false

    init(from: Int, to: Int, promote: Bool) { (self.from, self.to, self.promote) = (from, to, promote) }
    init(drop: Piece, to: Int) { (self.from, self.drop, self.to) = (nil, drop, to) }

    init?(usi: String) {
        let c = Array(usi.utf8)
        guard c.count == 4 || (c.count == 5 && c[4] == 43) else { return nil }
        func sq(_ f: UInt8, _ r: UInt8) -> Int? {
            guard (49...57).contains(f), (97...105).contains(r) else { return nil }
            return Int(f - 49) * 9 + Int(r - 97)
        }
        guard let to = sq(c[2], c[3]) else { return nil }
        if c[1] == 42 {
            guard let k = sfenLetters.firstIndex(of: Character(UnicodeScalar(c[0]))), (1...7).contains(k) else { return nil }
            self.init(drop: k, to: to)
        } else {
            guard let from = sq(c[0], c[1]) else { return nil }
            self.init(from: from, to: to, promote: c.count == 5)
        }
    }

    var usi: String {
        if let from { return squareName(from) + squareName(to) + (promote ? "+" : "") }
        return "\(sfenLetters[drop])*\(squareName(to))"
    }
}

struct Board: Equatable {
    static let startSfen = "lnsgkgsnl/1r5b1/ppppppppp/9/9/9/PPPPPPPPP/1B5R1/LNSGKGSNL b - 1"
    var squares = [Piece](repeating: 0, count: 81)
    var hands = [[Int]](repeating: [Int](repeating: 0, count: 8), count: 2)
    var turn = Side.black
    var ply = 1

    init() { self.init(sfen: Board.startSfen)! }
    static var empty: Board { var b = Board(); b.squares = .init(repeating: 0, count: 81); return b }

    init?(sfen: String) {
        let t = sfen.split(separator: " ")
        guard t.count >= 3 else { return nil }
        let rows = t[0].split(separator: "/", omittingEmptySubsequences: false)
        guard rows.count == 9 else { return nil }
        for (rank, row) in rows.enumerated() {
            var file = 8, promoted = false
            for ch in row {
                if let n = ch.wholeNumberValue { file -= n; continue }
                if ch == "+" { promoted = true; continue }
                guard file >= 0, let k = sfenLetters.firstIndex(of: Character(ch.uppercased())), k > 0 else { return nil }
                squares[file * 9 + rank] = k + (promoted ? 8 : 0) + (ch.isLowercase ? 16 : 0)
                promoted = false
                file -= 1
            }
            guard file == -1 else { return nil }
        }
        turn = t[1] == "b" ? .black : .white
        var n = 0
        for ch in t[2] where ch != "-" {
            if let d = ch.wholeNumberValue { n = n * 10 + d; continue }
            guard let k = sfenLetters.firstIndex(of: Character(ch.uppercased())), (1...7).contains(k) else { return nil }
            hands[ch.isLowercase ? 1 : 0][k] = max(n, 1)
            n = 0
        }
        if t.count > 3 { ply = Int(t[3]) ?? 1 }
    }

    /// 手数を除いた SFEN。同じ局面かどうか（千日手）を比べるのに使う
    var key: String {
        var s = ""
        for rank in 0..<9 {
            var gap = 0
            for file in stride(from: 8, through: 0, by: -1) {
                let p = squares[file * 9 + rank]
                if p == 0 { gap += 1; continue }
                if gap > 0 { s += "\(gap)"; gap = 0 }
                let k = p & 15, raw = k > 8 ? k - 8 : k
                let c = String(sfenLetters[raw])
                s += (k > 8 ? "+" : "") + (p & 16 != 0 ? c.lowercased() : c)
            }
            if gap > 0 { s += "\(gap)" }
            if rank < 8 { s += "/" }
        }
        var h = ""
        for c in 0..<2 {
            for k in [6, 5, 7, 4, 3, 2, 1] where hands[c][k] > 0 {
                let l = String(sfenLetters[k])
                h += (hands[c][k] > 1 ? "\(hands[c][k])" : "") + (c == 0 ? l : l.lowercased())
            }
        }
        return "\(s) \(turn == .black ? "b" : "w") \(h.isEmpty ? "-" : h)"
    }
    var sfen: String { "\(key) \(ply)" }

    mutating func apply(_ m: Move) {
        let me = turn.rawValue
        if let from = m.from {
            let captured = squares[m.to] & 15
            if captured != 0 { hands[me][captured > 8 ? captured - 8 : captured] += 1 }
            squares[m.to] = squares[from] + (m.promote ? 8 : 0)
            squares[from] = 0
        } else {
            hands[me][m.drop] -= 1
            squares[m.to] = m.drop + (me == 1 ? 16 : 0)
        }
        turn = turn.other
        ply += 1
    }

    /// 駒の点数（先手から見た値）。エンジンの eval.rs と同じ点数
    var material: Int {
        let v = [0, 90, 315, 405, 495, 855, 990, 540, 0, 540, 540, 540, 540, 945, 1395, 0]
        var s = 0
        for p in squares { s += p & 16 != 0 ? -v[p & 15] : v[p & 15] }
        for k in 1...7 { s += v[k] * (hands[0][k] - hands[1][k]) }
        return s
    }

    /// 「７六歩」「同　銀成」「５五角打」。forFile なら棋譜ファイル用に元の升を付ける
    func text(_ m: Move, after prev: Move?, forFile: Bool = false) -> String {
        let place = m.to == prev?.to ? (forFile ? "同　" : "同") : "\(wideDigits[m.to / 9])\(kanjiDigits[m.to % 9])"
        guard let from = m.from else { return place + pieceName(m.drop) + "打" }
        let p = squares[from], k = p & 15
        var s = place + pieceName(p)
        if m.promote { s += "成" } else if !forFile, k < 7 {
            let zone: (Int) -> Bool = { self.turn == .black ? $0 % 9 < 3 : $0 % 9 > 5 }
            if zone(from) || zone(m.to) { s += "不成" }
        }
        return forFile ? s + "(\(from / 9 + 1)\(from % 9 + 1))" : s
    }

    /// 読み筋（USI の手の並び）を日本語にする
    func line(_ pv: [String], after prev: Move?, limit: Int = 10) -> String {
        var b = self, last = prev, out: [String] = []
        for u in pv.prefix(limit) {
            guard let m = Move(usi: u), m.from.map({ b.squares[$0] != 0 }) ?? (b.hands[b.turn.rawValue][m.drop] > 0) else { break }
            // 1 手の途中で改行されないよう、改行を禁じる文字（U+2060）をはさむ
            out.append((b.turn.mark + b.text(m, after: last)).map(String.init).joined(separator: "\u{2060}"))
            b.apply(m)
            last = m
        }
        return out.joined(separator: " ")
    }
}

struct KifuError: LocalizedError {
    var message: String
    var errorDescription: String? { message }
}

struct Kifu {
    var start = Board()
    var moves: [Move] = []
    var black = "", white = "", ending = ""

    init(contentsOf url: URL) throws {
        var data = try Data(contentsOf: url)
        // 「テキストエディット」で保存した棋譜は、拡張子が csa でも中身がリッチテキストのことがある
        if data.starts(with: Data("{\\rtf".utf8)),
           let rich = try? NSAttributedString(data: data, options: [.documentType: NSAttributedString.DocumentType.rtf], documentAttributes: nil) {
            data = Data(rich.string.utf8)
        }
        guard let s = String(data: data, encoding: .utf8) ?? String(data: data, encoding: .shiftJIS) ?? String(data: data, encoding: .japaneseEUC)
        else { throw KifuError(message: "文字コードが分かりません（UTF-8 か Shift_JIS に対応しています）") }
        let text = s.replacingOccurrences(of: "\u{feff}", with: "")
        if url.pathExtension.lowercased() == "csa" { try readCSA(text) } else { try readKIF(text) }
    }

    // ---- KIF ----
    private mutating func readKIF(_ text: String) throws {
        var b = start, prev: Move?
        let ends = ["投了", "中断", "千日手", "詰み", "持将棋", "切れ負け", "反則勝ち", "反則負け", "入玉勝ち", "入玉宣言", "不戦敗"]
        for raw in text.components(separatedBy: .newlines) {
            let line = raw.trimmingCharacters(in: .whitespaces)
            if line.hasPrefix("変化") { break }  // 本譜だけを読む
            if line.hasPrefix("先手：") || line.hasPrefix("下手：") { black = String(line.dropFirst(3)); continue }
            if line.hasPrefix("後手：") || line.hasPrefix("上手：") { white = String(line.dropFirst(3)); continue }
            if line.hasPrefix("手合割："), !line.contains("平手") { throw KifuError(message: "駒落ちの KIF には対応していません（\(line)）") }
            if line.hasPrefix("|") { throw KifuError(message: "途中の局面から始まる KIF には対応していません") }
            guard let g = line.firstMatch(of: #/^(\d+)[ \u{3000}]+(.+)$/#) else { continue }
            var body = String(g.2)
            if let e = ends.first(where: { body.hasPrefix($0) }) { ending = e; break }
            let to: Int
            if body.hasPrefix("同") {
                guard let p = prev else { throw KifuError(message: "\(g.1) 手目「\(body)」の行き先が分かりません") }
                to = p.to
                body = String(body.dropFirst()).trimmingCharacters(in: .whitespaces)
            } else {
                let c = Array(body)
                guard c.count > 2, let f = wideDigits.firstIndex(of: c[0]) ?? c[0].wholeNumberValue.map({ $0 - 1 }),
                      let r = kanjiDigits.firstIndex(of: c[1]), (0..<9).contains(f)
                else { throw KifuError(message: "\(g.1) 手目「\(body)」を読めません") }
                to = f * 9 + r
                body = String(c.dropFirst(2))
            }
            let m: Move
            if let o = body.firstMatch(of: #/\((\d)(\d)\)/#), let f = Int(o.1), let r = Int(o.2), f > 0, r > 0 {
                let name = body[..<o.range.lowerBound].trimmingCharacters(in: .whitespaces)
                m = Move(from: (f - 1) * 9 + r - 1, to: to, promote: name.hasSuffix("成") && !name.hasSuffix("不成"))
            } else if let k = (1...7).first(where: { body.hasPrefix(pieceNames[$0]) }) {
                m = Move(drop: k, to: to)
            } else { throw KifuError(message: "\(g.1) 手目「\(body)」を読めません") }
            try add(m, to: &b)
            prev = m
        }
    }

    // ---- CSA ----
    private static let csaNames = ["", "FU", "KY", "KE", "GI", "KA", "HI", "KI", "OU", "TO", "NY", "NK", "NG", "UM", "RY"]

    private mutating func readCSA(_ text: String) throws {
        var b = Board(), custom = false
        for raw in text.components(separatedBy: .newlines) where !raw.hasPrefix("'") {
            if raw.hasPrefix("N+") { black = String(raw.dropFirst(2)); continue }
            if raw.hasPrefix("N-") { white = String(raw.dropFirst(2)); continue }
            if raw.hasPrefix("/") { break }  // 2 局目以降は読まない
            for st in raw.split(separator: ",").map(String.init) {
                let c = Array(st)
                if st.hasPrefix("%") { ending = Kifu.csaEndings[st.trimmingCharacters(in: .whitespaces)] ?? st; continue }
                if c.count >= 2, c[0] == "P", let rank = c[1].wholeNumberValue, rank > 0 {
                    if !custom { b = .empty; custom = true }
                    for i in 0..<9 where c.count >= 5 + i * 3 {
                        guard let k = Kifu.csaNames.firstIndex(of: String(c[(3 + i * 3)...(4 + i * 3)])), k > 0 else { continue }
                        b.squares[(8 - i) * 9 + rank - 1] = k + (c[2 + i * 3] == "-" ? 16 : 0)
                    }
                } else if st.hasPrefix("PI") {
                    var i = 2
                    while i + 3 < c.count, let f = c[i].wholeNumberValue, let r = c[i + 1].wholeNumberValue { b.squares[(f - 1) * 9 + r - 1] = 0; i += 4 }
                } else if st.hasPrefix("P+") || st.hasPrefix("P-") {
                    if !custom { b = .empty; custom = true }
                    let side = c[1] == "-" ? 1 : 0
                    var i = 2
                    while i + 3 < c.count, let f = c[i].wholeNumberValue, let r = c[i + 1].wholeNumberValue {
                        guard let k = Kifu.csaNames.firstIndex(of: String(c[(i + 2)...(i + 3)])) else { throw KifuError(message: "持ち駒「\(st)」を読めません") }
                        if f == 0 { if (1...7).contains(k) { b.hands[side][k] += 1 } } else { b.squares[(f - 1) * 9 + r - 1] = k + side * 16 }
                        i += 4
                    }
                } else if st == "+" || st == "-" {
                    b.turn = st == "+" ? .black : .white
                    start = b
                } else if c.count >= 7, c[0] == "+" || c[0] == "-", let ff = c[1].wholeNumberValue, let fr = c[2].wholeNumberValue,
                          let tf = c[3].wholeNumberValue, let tr = c[4].wholeNumberValue, tf > 0, tr > 0,
                          let k = Kifu.csaNames.firstIndex(of: String(c[5...6])), k > 0 {
                    if moves.isEmpty { b.turn = c[0] == "+" ? .black : .white; start = b }
                    let to = (tf - 1) * 9 + tr - 1
                    if ff == 0 { try add(Move(drop: k, to: to), to: &b) } else {
                        let from = (ff - 1) * 9 + fr - 1
                        try add(Move(from: from, to: to, promote: k > 8 && b.squares[from] & 15 < 8), to: &b)
                    }
                }
            }
        }
    }

    private static let csaEndings = ["%TORYO": "投了", "%TSUMI": "詰み", "%KACHI": "入玉宣言", "%SENNICHITE": "千日手", "%JISHOGI": "持将棋",
                                     "%CHUDAN": "中断", "%TIME_UP": "時間切れ", "%ILLEGAL_MOVE": "反則"]

    private mutating func add(_ m: Move, to b: inout Board) throws {
        let ok = m.from.map { b.squares[$0] != 0 && pieceSide(b.squares[$0]) == b.turn } ?? ((1...7).contains(m.drop) && b.hands[b.turn.rawValue][m.drop] > 0)
        guard ok else { throw KifuError(message: "\(moves.count + 1) 手目に指せない手があります") }
        moves.append(m)
        b.apply(m)
    }

    /// KIF の文字列を作る。result は最後の行に書く勝敗（「先手の勝ち」など）
    static func write(start: Board, moves: [Move], black: String, white: String, ending: String?, result: String?, date: Date = .now) -> String {
        let f = DateFormatter()
        f.locale = Locale(identifier: "en_US_POSIX")
        f.dateFormat = "yyyy/MM/dd HH:mm:ss"
        var s = "開始日時：\(f.string(from: date))\n手合割：平手\n先手：\(black)\n後手：\(white)\n手数----指手---------消費時間--\n"
        var b = start, prev: Move?
        for (i, m) in moves.enumerated() {
            s += "\(i + 1) \(b.text(m, after: prev, forFile: true)) (0:00/0:00:00)\n"
            b.apply(m)
            prev = m
        }
        if let ending { s += "\(moves.count + 1) \(ending)\n" }
        if let result { s += "まで\(moves.count)手で\(result)\n" }
        return s
    }
}
