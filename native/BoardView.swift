// 将棋盤と駒台。クリックでもドラッグでも指せる
import SwiftUI

/// 盤と駒台の位置の計算。単位は 1 升の大きさ
struct BoardLayout {
    static let hand = 1.5, gap = 0.35, label = 0.45, pad = 0.2, thick = 0.2
    static let width = hand * 2 + gap * 2 + 9 + label + pad * 2, height = 9 + label + pad * 2 + thick
    var cell: CGFloat, origin: CGPoint, flipped: Bool
    /// 盤の左上（升目の始まり）
    var board: CGPoint { CGPoint(x: origin.x + (Self.hand + Self.gap + Self.pad) * cell, y: origin.y + (Self.label + Self.pad) * cell) }

    init(_ size: CGSize, flipped: Bool) {
        cell = max(10, min(size.width / Self.width, size.height / Self.height))
        origin = CGPoint(x: (size.width - Self.width * cell) / 2, y: (size.height - Self.height * cell) / 2)
        self.flipped = flipped
    }
    func rect(_ sq: Int) -> CGRect {
        let f = sq / 9, r = sq % 9
        return CGRect(x: board.x + CGFloat(flipped ? f : 8 - f) * cell, y: board.y + CGFloat(flipped ? 8 - r : r) * cell, width: cell, height: cell)
    }
    /// 手前の駒台は右下、相手の駒台は左上
    func handRect(_ side: Side) -> CGRect {
        let near = (side == .black) != flipped, h = 7.0 * cell
        let x = near ? board.x + (9 + Self.pad + Self.label + Self.gap) * cell : origin.x
        return CGRect(x: x, y: near ? board.y + 9 * cell - h : board.y, width: Self.hand * cell, height: h)
    }
    func handRect(_ side: Side, _ k: Piece) -> CGRect {
        let r = handRect(side), near = (side == .black) != flipped, i = [6, 5, 7, 4, 3, 2, 1].firstIndex(of: k)!
        return CGRect(x: r.minX, y: r.minY + CGFloat(near ? i : 6 - i) * cell, width: r.width, height: cell)
    }
    func spot(_ p: CGPoint) -> Spot? {
        let x = Int(floor((p.x - board.x) / cell)), y = Int(floor((p.y - board.y) / cell))
        if (0..<9).contains(x), (0..<9).contains(y) { return .square((flipped ? x : 8 - x) * 9 + (flipped ? 8 - y : y)) }
        for s in [Side.black, .white] { for k in 1...7 where handRect(s, k).contains(p) { return .hand(s, k) } }
        return nil
    }
}

enum Spot: Equatable { case square(Int), hand(Side, Piece) }

struct BoardView: View {
    var board: Board
    var last: Move?
    var check = false
    var flipped = false
    /// 指せる手。空なら、見るだけの盤になる
    var legal: [Move] = []
    var names = ("先手", "後手")
    var move: (Move) -> Void = { _ in }

    @State private var selected: Spot?
    @State private var before: Spot?
    @State private var pressed: Spot?
    @State private var drag: CGPoint?
    @State private var choice: Move?
    @Environment(\.displayScale) private var scale

    var body: some View {
        GeometryReader { g in
            let l = BoardLayout(g.size, flipped: flipped)
            Canvas { c, _ in draw(&c, l) }
                .contentShape(Rectangle())
                .gesture(gesture(l))
                .overlay { if let m = choice { promotion(m, l) } }
        }
        .onChange(of: board) { reset() }
        .onChange(of: legal) { reset() }
        .accessibilityElement(children: .contain)
        .accessibilityLabel("将棋盤")
        .accessibilityValue(board.sfen)
    }

    private func reset() { (selected, before, pressed, drag, choice) = (nil, nil, nil, nil, nil) }

    // ---- 操作 ----
    private func targets(_ s: Spot?) -> [Move] {
        switch s {
        case .square(let q): legal.filter { $0.from == q }
        case .hand(let side, let k): side == board.turn ? legal.filter { $0.from == nil && $0.drop == k } : []
        case nil: []
        }
    }
    private func owns(_ s: Spot?) -> Bool {
        guard !legal.isEmpty else { return false }
        switch s {
        case .square(let q): return board.squares[q] != 0 && pieceSide(board.squares[q]) == board.turn
        case .hand(let side, let k): return side == board.turn && board.hands[side.rawValue][k] > 0
        case nil: return false
        }
    }
    private func attempt(_ to: Spot?) -> Bool {
        guard case .square(let q) = to else { return false }
        let m = targets(selected).filter { $0.to == q }
        guard let first = m.first else { return false }
        if m.count > 1 { choice = m.first { $0.promote } } else { reset(); move(first) }
        return true
    }
    private func gesture(_ l: BoardLayout) -> some Gesture {
        DragGesture(minimumDistance: 0)
            .onChanged { v in
                guard choice == nil else { return }
                if pressed == nil {
                    pressed = l.spot(v.startLocation)
                    before = selected
                    if owns(pressed) { selected = pressed }
                }
                if owns(pressed), hypot(v.translation.width, v.translation.height) > 5 { drag = v.location }
            }
            .onEnded { v in
                defer { (pressed, drag) = (nil, nil) }
                if choice != nil { choice = nil; selected = nil; return }  // 選ばずにほかを押したら、やめる
                let end = l.spot(v.location)
                if drag != nil { if end != pressed, !attempt(end) { selected = nil } }
                else if owns(end) { if before == end { selected = nil } }
                else if !attempt(end) { selected = nil }
            }
    }

    /// 成るかどうかを、行き先の升のそばで選ぶ
    private func promotion(_ m: Move, _ l: BoardLayout) -> some View {
        let r = l.rect(m.to), p = m.from.map { board.squares[$0] } ?? 0, w = l.cell * 2.5
        let x = min(max(r.midX, l.board.x + w / 2), l.board.x + 9 * l.cell - w / 2)
        let y = r.midY > l.board.y + 4.5 * l.cell ? r.minY - l.cell * 0.75 : r.maxY + l.cell * 0.75
        return HStack(spacing: l.cell * 0.12) {
            ForEach([true, false], id: \.self) { up in
                Button {
                    var n = m
                    n.promote = up
                    reset()
                    move(n)
                } label: {
                    Canvas { c, s in drawPiece(&c, p + (up ? 8 : 0), CGRect(origin: .zero, size: s), upside: false) }
                        .frame(width: l.cell * 1.05, height: l.cell * 1.05)
                }
                .buttonStyle(.plain)
                .accessibilityLabel(up ? "成る" : "成らない")
                .help(up ? "成る" : "成らない")
            }
        }
        .padding(l.cell * 0.12)
        .background(.regularMaterial, in: .rect(cornerRadius: l.cell * 0.2))
        .shadow(radius: 8, y: 3)
        .position(x: x, y: y)
    }

    // ---- 描画 ----
    private static let ink = Color(red: 0.17, green: 0.11, blue: 0.06), red = Color(red: 0.76, green: 0.16, blue: 0.10)

    private func draw(_ c: inout GraphicsContext, _ l: BoardLayout) {
        let s = l.cell, area = CGRect(x: l.board.x, y: l.board.y, width: 9 * s, height: 9 * s)
        let plate = area.insetBy(dx: -BoardLayout.pad * s, dy: -BoardLayout.pad * s)
        slab(&c, plate, "board", thick: BoardLayout.thick * s, side: (Color(red: 0.70, green: 0.49, blue: 0.23), Color(red: 0.50, green: 0.32, blue: 0.13)), cell: s)
        for side in [Side.black, .white] {
            slab(&c, l.handRect(side), "hand", thick: 0.1 * s, side: (Color(red: 0.32, green: 0.18, blue: 0.09), Color(red: 0.22, green: 0.12, blue: 0.06)), cell: s)
        }

        // 直前の手、選んだ駒、王手
        if let last {
            c.fill(Path(l.rect(last.to)), with: .color(.orange.opacity(0.42)))
            if let f = last.from { c.fill(Path(l.rect(f)), with: .color(.orange.opacity(0.18))) }
        }
        if check, let k = board.squares.firstIndex(of: board.turn == .black ? 8 : 24) { c.fill(Path(l.rect(k)), with: .color(Self.red.opacity(0.4))) }
        switch selected {
        case .square(let q): c.fill(Path(l.rect(q)), with: .color(.accentColor.opacity(0.4)))
        case .hand(let side, let k): c.fill(Path(roundedRect: l.handRect(side, k), cornerRadius: s * 0.08), with: .color(.accentColor.opacity(0.4)))
        case nil: break
        }

        var grid = Path()
        for i in 0...9 {
            let d = CGFloat(i) * s
            grid.move(to: CGPoint(x: area.minX + d, y: area.minY)); grid.addLine(to: CGPoint(x: area.minX + d, y: area.maxY))
            grid.move(to: CGPoint(x: area.minX, y: area.minY + d)); grid.addLine(to: CGPoint(x: area.maxX, y: area.minY + d))
        }
        // 漆で引いた線。すぐ下に細い光を入れて、わずかに盛り上がって見せる
        var glint = c
        glint.translateBy(x: 0, y: max(0.5, s * 0.014))
        glint.stroke(grid, with: .color(.white.opacity(0.22)), lineWidth: max(0.5, s * 0.012))
        c.stroke(grid, with: .color(Self.ink.opacity(0.88)), lineWidth: max(0.8, s * 0.017))
        c.stroke(Path(area), with: .color(Self.ink), lineWidth: max(1.4, s * 0.032))
        for x in [3.0, 6.0] { for y in [3.0, 6.0] {
            c.fill(Path(ellipseIn: CGRect(x: area.minX + x * s, y: area.minY + y * s, width: 0, height: 0).insetBy(dx: -s * 0.055, dy: -s * 0.055)), with: .color(Self.ink))
        } }
        let small = Font.system(size: s * 0.22, weight: .medium)
        for i in 0..<9 {
            let f = l.rect(i * 9), r = l.rect(i)
            c.draw(Text("\(i + 1)").font(small).foregroundStyle(.secondary), at: CGPoint(x: f.midX, y: area.minY - (BoardLayout.pad + 0.2) * s))
            c.draw(Text(String(Array("一二三四五六七八九")[i])).font(small).foregroundStyle(.secondary), at: CGPoint(x: area.maxX + (BoardLayout.pad + 0.2) * s, y: r.midY))
        }

        for q in 0..<81 where board.squares[q] != 0 && !(drag != nil && selected == .square(q)) {
            drawPiece(&c, board.squares[q], l.rect(q), upside: (pieceSide(board.squares[q]) == .white) != flipped, grain: q)
        }
        for side in [Side.black, .white] {
            let near = (side == .black) != flipped, r = l.handRect(side)
            c.draw(Text(side.mark + " " + (side == .black ? names.0 : names.1)).font(.system(size: s * 0.24, weight: board.turn == side ? .bold : .regular)),
                   in: CGRect(x: r.minX, y: near ? r.minY - s * 0.72 : r.maxY + s * 0.12, width: r.width, height: s * 0.62))
            for k in 1...7 {
                let n = board.hands[side.rawValue][k] - (drag != nil && selected == .hand(side, k) ? 1 : 0)
                guard n > 0 else { continue }
                let h = l.handRect(side, k)
                drawPiece(&c, k, CGRect(x: h.minX + s * 0.08, y: h.minY, width: s, height: s), upside: !near)
                if n > 1 { c.draw(Text("\(n)").font(.system(size: s * 0.3, weight: .semibold)).foregroundStyle(.white), at: CGPoint(x: h.maxX - s * 0.22, y: h.midY)) }
            }
        }

        // 選んだ駒の行き先
        for q in Set(targets(selected).map(\.to)) {
            let r = l.rect(q)
            if board.squares[q] == 0 { c.fill(Path(ellipseIn: r.insetBy(dx: s * 0.37, dy: s * 0.37)), with: .color(.accentColor.opacity(0.65))) }
            else { c.stroke(Path(roundedRect: r.insetBy(dx: s * 0.05, dy: s * 0.05), cornerRadius: s * 0.08), with: .color(.accentColor), lineWidth: s * 0.06) }
        }
        if let drag {
            let p: Piece? = switch selected { case .square(let q): board.squares[q]; case .hand(let side, let k): k + side.rawValue * 16; case nil: nil }
            if let p { drawPiece(&c, p, CGRect(x: drag.x - s * 0.55, y: drag.y - s * 0.55, width: s * 1.1, height: s * 1.1), upside: (pieceSide(p) == .white) != flipped) }
        }
    }

    /// 厚みのある板。上から見た面の下に、手前の側面が少し見える
    private func slab(_ c: inout GraphicsContext, _ r: CGRect, _ name: String, thick: CGFloat, side: (Color, Color), cell s: CGFloat) {
        let round = s * 0.045, whole = CGRect(x: r.minX, y: r.minY, width: r.width, height: r.height + thick)
        var shade = c
        shade.addFilter(.shadow(color: .black.opacity(0.42), radius: s * 0.16, y: s * 0.09))
        shade.fill(Path(roundedRect: whole, cornerRadius: round), with: .linearGradient(Gradient(colors: [side.0, side.1]), startPoint: CGPoint(x: 0, y: r.maxY), endPoint: CGPoint(x: 0, y: whole.maxY)))
        let face = Path(roundedRect: r, cornerRadius: round)
        var g = c
        g.clip(to: face)
        g.draw(PieceArt.wood(name, r.size, dark: name == "hand"), in: r)
        g.stroke(face, with: .linearGradient(Gradient(colors: [.white.opacity(0.45), .white.opacity(0.12)]), startPoint: CGPoint(x: 0, y: r.minY), endPoint: CGPoint(x: 0, y: r.maxY)), lineWidth: max(1, s * 0.03))
    }

    /// 木目は駒ごとに少しずつ変える
    private func drawPiece(_ c: inout GraphicsContext, _ p: Piece, _ r: CGRect, upside: Bool, grain: Int = 0) {
        let m = r.width * (PieceArt.margin - 1) / 2
        c.draw(PieceArt.image(p, upside: upside, grain: grain, cell: r.width, scale: scale), in: r.insetBy(dx: -m, dy: -m))
    }
}
