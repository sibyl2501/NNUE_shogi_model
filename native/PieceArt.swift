// 駒と盤の絵。黄楊（つげ）の木目、面取りと厚み、漆を盛り上げたような文字を、計算で描く。
// 1 枚ずつ画像にして保存しておくので、対局中に描き直す手間はかからない。
import AppKit
import SwiftUI

@MainActor
enum PieceArt {
    /// 画像の一辺は升の 1.2 倍（影の分の余白を含む）
    static let margin = 1.2
    private struct Key: Hashable { var piece: Piece, upside: Bool, grain: Int, pixels: Int }
    private static var pieces: [Key: Image] = [:]
    private static var woods: [String: Image] = [:]

    /// 表は二文字（王将・玉将・飛車…）。王将は後手、玉将は先手が使う。裏は一文字
    private static func letters(_ p: Piece) -> [String] {
        switch p & 15 {
        case 1: ["歩", "兵"]
        case 2: ["香", "車"]
        case 3: ["桂", "馬"]
        case 4: ["銀", "将"]
        case 5: ["角", "行"]
        case 6: ["飛", "車"]
        case 7: ["金", "将"]
        case 8: [pieceSide(p) == .white ? "王" : "玉", "将"]
        case 13: ["龍", "馬"]
        case 14: ["龍", "王"]
        default: [pieceGlyph(p)]
        }
    }
    /// 高さと幅（升に対する割合）。本物と同じく、強い駒ほど大きい
    private static func size(_ p: Piece) -> (h: CGFloat, w: CGFloat) {
        [(0, 0), (0.83, 0.70), (0.86, 0.72), (0.86, 0.78), (0.90, 0.83), (0.93, 0.86), (0.93, 0.86), (0.90, 0.83), (0.96, 0.89)][(p & 15) > 8 ? (p & 15) - 8 : p & 15]
    }

    static func image(_ p: Piece, upside: Bool, grain: Int, cell: CGFloat, scale: CGFloat) -> Image {
        // 大きさを変えている間に何度も描き直さないよう、画素数は 32 きざみにする
        let px = max(64, Int((cell * margin * scale / 32).rounded(.up)) * 32)
        let key = Key(piece: (p & 15) == 8 ? p : p & 15, upside: upside, grain: grain % 5, pixels: px)
        if let i = pieces[key] { return i }
        if pieces.count > 400 { pieces = [:] }
        let i = Image(decorative: draw(key), scale: 1)
        pieces[key] = i
        return i
    }

    // ---- 乱数（いつも同じ木目になるように、種から決める）----
    private struct Dice {
        var s: UInt64
        mutating func next(_ a: CGFloat, _ b: CGFloat) -> CGFloat {
            s = s &* 6364136223846793005 &+ 1442695040888963407
            return a + (b - a) * CGFloat((s >> 33) & 0xFFFFFF) / CGFloat(0xFFFFFF)
        }
    }
    private static func rgb(_ r: CGFloat, _ g: CGFloat, _ b: CGFloat, _ a: CGFloat = 1) -> CGColor { CGColor(srgbRed: r, green: g, blue: b, alpha: a) }

    private static func canvas(_ w: Int, _ h: Int, _ body: (CGContext) -> Void) -> CGImage {
        let c = CGContext(data: nil, width: w, height: h, bitsPerComponent: 8, bytesPerRow: 0, space: CGColorSpace(name: CGColorSpace.sRGB)!, bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
        c.translateBy(x: 0, y: CGFloat(h))  // 左上を原点にする
        c.scaleBy(x: 1, y: -1)
        body(c)
        return c.makeImage()!
    }

    /// まっすぐな木目（柾目）。細い筋に、ゆるい曲がりと濃さのむらを付ける
    private static func grain(_ c: CGContext, _ r: CGRect, seed: Int, gap: CGFloat, bend: CGFloat, color: (CGFloat, CGFloat, CGFloat), strength: CGFloat, band: CGFloat = 0.42) {
        var d = Dice(s: UInt64(seed) &* 7919 &+ 17)
        for _ in 0..<6 {  // 広い濃淡
            let x = d.next(r.minX, r.maxX), w = r.width * d.next(0.05, 0.16)
            let g = CGGradient(colorsSpace: nil, colors: [rgb(color.0, color.1, color.2, 0), rgb(color.0, color.1, color.2, strength * band), rgb(color.0, color.1, color.2, 0)] as CFArray, locations: [0, 0.5, 1])!
            c.drawLinearGradient(g, start: CGPoint(x: x - w, y: 0), end: CGPoint(x: x + w, y: 0), options: [])
        }
        var x = r.minX, phase = d.next(0, 6)
        while x < r.maxX {
            let p = CGMutablePath(), a = bend * d.next(0.6, 1.3)
            p.move(to: CGPoint(x: x + sin(phase) * a, y: r.minY))
            for i in 1...10 {
                let t = CGFloat(i) / 10
                p.addLine(to: CGPoint(x: x + sin(phase + t * 3.2) * a, y: r.minY + r.height * t))
            }
            c.addPath(p)
            c.setStrokeColor(rgb(color.0, color.1, color.2, strength * d.next(0.25, 1)))
            c.setLineWidth(gap * d.next(0.12, 0.42))
            c.strokePath()
            x += gap * d.next(0.5, 1.5)
            phase += d.next(-0.12, 0.12)
        }
    }

    /// 盤や駒台の板
    static func wood(_ name: String, _ size: CGSize, dark: Bool) -> Image {
        let w = max(32, Int(size.width / 48) * 48 * 2), h = max(32, Int(size.height / 48) * 48 * 2), key = "\(name)\(w)x\(h)"
        if let i = woods[key] { return i }
        if woods.count > 12 { woods = [:] }
        let r = CGRect(x: 0, y: 0, width: w, height: h)
        let i = Image(decorative: canvas(w, h) { c in
            let top = dark ? rgb(0.50, 0.31, 0.18) : rgb(0.925, 0.760, 0.470), low = dark ? rgb(0.41, 0.24, 0.13) : rgb(0.870, 0.690, 0.390)
            c.drawLinearGradient(CGGradient(colorsSpace: nil, colors: [top, low] as CFArray, locations: nil)!, start: .zero, end: CGPoint(x: CGFloat(w) * 0.3, y: CGFloat(h)), options: [.drawsAfterEndLocation])
            grain(c, r, seed: dark ? 5 : 3, gap: dark ? 9 : 10, bend: dark ? 7 : 4, color: dark ? (0.20, 0.10, 0.04) : (0.58, 0.36, 0.13), strength: dark ? 0.34 : 0.30, band: dark ? 0.4 : 0.16)
        }, scale: 1)
        woods[key] = i
        return i
    }

    private static func outline(_ h: CGFloat, _ w: CGFloat) -> CGPath {
        // 頂点、右肩、右下、左下、左肩。角はわずかに丸める
        let q = [(0, -0.5 * h), (0.365 * w, -0.355 * h), (0.5 * w, 0.5 * h), (-0.5 * w, 0.5 * h), (-0.365 * w, -0.355 * h)].map { CGPoint(x: $0.0, y: $0.1) }
        let p = CGMutablePath()
        p.move(to: CGPoint(x: (q[4].x + q[0].x) / 2, y: (q[4].y + q[0].y) / 2))
        for i in 0..<5 { p.addArc(tangent1End: q[i], tangent2End: q[(i + 1) % 5], radius: 0.022 * h) }
        p.closeSubpath()
        return p
    }

    private static func glyph(_ s: String, _ box: CGRect) -> CGPath {
        // 「と」だけは、筆の太さがほかの字とそろう書体にする
        let names = s == "と" ? ["WeibeiTC-Bold", "HiraMinProN-W6"] : ["STKaitiTC-Black", "STKaitiSC-Black", "HiraMinProN-W6"]
        let u = Array(s.utf16)
        for n in names {
            let f = CTFontCreateWithName(n as CFString, 200, nil)
            var g = [CGGlyph](repeating: 0, count: u.count)
            guard CTFontCopyPostScriptName(f) as String == n, CTFontGetGlyphsForCharacters(f, u, &g, u.count), let p = CTFontCreatePathForGlyph(f, g[0], nil) else { continue }
            // 字の外形を枠いっぱいに広げる。縦横の比は、少しだけ変えてよい
            let b = p.boundingBoxOfPath
            var x = box.width / b.width, y = box.height / b.height
            x = min(x, y * 1.22); y = min(y, x * 1.22)
            var t = CGAffineTransform(translationX: box.midX, y: box.midY).scaledBy(x: x, y: -y).translatedBy(x: -b.midX, y: -b.midY)
            return p.copy(using: &t) ?? p
        }
        return CGMutablePath()
    }

    private static func draw(_ k: Key) -> CGImage {
        canvas(k.pixels, k.pixels) { c in
            let s = CGFloat(k.pixels) / margin, (h, w) = (size(k.piece).h * s, size(k.piece).w * s)
            c.translateBy(x: CGFloat(k.pixels) / 2, y: CGFloat(k.pixels) / 2 - 0.012 * s)
            // 光はいつも上から当てるので、駒の形と字だけを回す
            var turn = CGAffineTransform(rotationAngle: k.upside ? .pi : 0)
            let shape = outline(h, w).copy(using: &turn)!

            // 影と、手前に見える厚み
            c.saveGState()
            c.setShadow(offset: CGSize(width: 0, height: -0.030 * s), blur: 0.055 * s, color: rgb(0.13, 0.06, 0, 0.62))
            c.translateBy(x: 0, y: 0.030 * s)
            c.addPath(shape); c.setFillColor(rgb(0.60, 0.39, 0.17)); c.fillPath()
            c.restoreGState()

            // 表の面
            c.saveGState()
            c.addPath(shape); c.clip()
            let base = CGGradient(colorsSpace: nil, colors: [rgb(0.985, 0.875, 0.625), rgb(0.945, 0.785, 0.485), rgb(0.905, 0.715, 0.400)] as CFArray, locations: [0, 0.55, 1])!
            c.drawLinearGradient(base, start: CGPoint(x: -0.1 * s, y: -h / 2), end: CGPoint(x: 0.1 * s, y: h / 2), options: [.drawsBeforeStartLocation, .drawsAfterEndLocation])
            c.saveGState()
            c.concatenate(turn)
            c.rotate(by: [0.02, -0.05, 0.07, -0.02, 0.04][k.grain])
            grain(c, CGRect(x: -s * 0.6, y: -s * 0.6, width: s * 1.2, height: s * 1.2), seed: 11 + k.grain * 13 + (k.piece & 15), gap: s * 0.021, bend: s * 0.014, color: (0.60, 0.34, 0.10), strength: 0.36)
            c.restoreGState()
            // 面取り：上の縁は明るく、下の縁は暗く
            c.setLineJoin(.round)
            c.addPath(shape); c.setLineWidth(0.030 * s); c.replacePathWithStrokedPath(); c.clip()
            let edge = CGGradient(colorsSpace: nil, colors: [rgb(1, 0.97, 0.84, 0.9), rgb(1, 0.95, 0.78, 0.35), rgb(0.55, 0.32, 0.10, 0.25), rgb(0.42, 0.23, 0.06, 0.6)] as CFArray, locations: [0, 0.4, 0.75, 1])!
            c.drawLinearGradient(edge, start: CGPoint(x: 0, y: -h / 2), end: CGPoint(x: 0, y: h / 2), options: [])
            c.restoreGState()
            c.addPath(shape); c.setStrokeColor(rgb(0.38, 0.21, 0.06, 0.55)); c.setLineWidth(max(1, 0.007 * s)); c.strokePath()

            // 字
            let l = letters(k.piece), ink = CGMutablePath()
            if l.count == 2 {
                ink.addPath(glyph(l[0], CGRect(x: -w * 0.265, y: -h * 0.315, width: w * 0.53, height: h * 0.365)), transform: turn)
                ink.addPath(glyph(l[1], CGRect(x: -w * 0.30, y: h * 0.075, width: w * 0.60, height: h * 0.365)), transform: turn)
            } else {
                ink.addPath(glyph(l[0], CGRect(x: -w * 0.31, y: -h * 0.25, width: w * 0.62, height: h * 0.60)), transform: turn)
            }
            let red = k.piece & 15 > 8
            c.saveGState()  // 盛り上がった漆が、木の面に落とす影
            c.setShadow(offset: CGSize(width: 0, height: -0.010 * s), blur: 0.014 * s, color: rgb(0.20, 0.09, 0, 0.75))
            c.addPath(ink); c.setFillColor(red ? rgb(0.62, 0.07, 0.04) : rgb(0.07, 0.045, 0.035)); c.fillPath()
            c.restoreGState()
            c.saveGState()  // 漆のつや：字の上側の縁だけを明るくする
            c.addPath(ink); c.clip()
            c.translateBy(x: 0, y: 0.007 * s)
            c.setShadow(offset: .zero, blur: 0.008 * s, color: red ? rgb(1, 0.62, 0.52, 0.8) : rgb(1, 0.95, 0.88, 0.62))
            let outside = CGMutablePath()
            outside.addRect(CGRect(x: -s, y: -s, width: 2 * s, height: 2 * s))
            outside.addPath(ink)
            c.addPath(outside); c.setFillColor(red ? rgb(0.80, 0.22, 0.15) : rgb(0.30, 0.27, 0.25)); c.fillPath(using: .evenOdd)
            c.restoreGState()
        }
    }
}
