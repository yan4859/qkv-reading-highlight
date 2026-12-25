// 畫 App 圖示：幾行字，重點的粗而深、不重要的淡。用法：swift Icon.swift 輸出資料夾.iconset
import AppKit

let out = URL(fileURLWithPath: CommandLine.arguments[1])
try? FileManager.default.createDirectory(at: out, withIntermediateDirectories: true)
let ink = NSColor(srgbRed: 0.114, green: 0.110, blue: 0.102, alpha: 1), accent = NSColor(srgbRed: 0.239, green: 0.353, blue: 0.502, alpha: 1)

func draw(_ px: Int) -> Data {
    let rep = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: px, pixelsHigh: px, bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true, isPlanar: false,
                               colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)!
    NSGraphicsContext.saveGraphicsState()
    let g = NSGraphicsContext(bitmapImageRep: rep)!
    NSGraphicsContext.current = g
    g.cgContext.scaleBy(x: CGFloat(px) / 1024, y: CGFloat(px) / 1024)
    // 圖示格線：1024 裡面的 824，圓角 186
    let page = NSBezierPath(roundedRect: NSRect(x: 100, y: 100, width: 824, height: 824), xRadius: 186, yRadius: 186)
    let shadow = NSShadow()
    shadow.shadowColor = NSColor.black.withAlphaComponent(0.25)
    shadow.shadowBlurRadius = 24
    shadow.shadowOffset = NSSize(width: 0, height: -10 * CGFloat(px) / 1024)
    NSGraphicsContext.saveGraphicsState()
    shadow.set()
    NSColor(srgbRed: 0.984, green: 0.980, blue: 0.965, alpha: 1).setFill()
    page.fill()
    NSGraphicsContext.restoreGraphicsState()
    // (x, 第幾行, 寬, 是不是重點, 深淺)
    let rows: [(CGFloat, Int, CGFloat, Bool, CGFloat)] = [
        (220, 0, 190, false, 0.26), (440, 0, 364, true, 1), (220, 1, 300, true, 1), (550, 1, 254, false, 0.26),
        (220, 2, 130, false, 0.45), (380, 2, 200, false, 0.26), (610, 2, 194, false, 0.45), (220, 3, 240, false, 0.26), (490, 3, 230, true, 1)]
    for (x, row, w, bold, a) in rows {
        let h: CGFloat = bold ? 84 : 56, y = 716 - CGFloat(row) * 146 - h / 2 + 20
        (bold ? accent : ink.withAlphaComponent(a)).setFill()
        NSBezierPath(roundedRect: NSRect(x: x, y: y, width: w, height: h), xRadius: h / 2.6, yRadius: h / 2.6).fill()
    }
    NSGraphicsContext.restoreGraphicsState()
    return rep.representation(using: .png, properties: [:])!
}

for s in [16, 32, 128, 256, 512] {
    try! draw(s).write(to: out.appendingPathComponent("icon_\(s)x\(s).png"))
    try! draw(s * 2).write(to: out.appendingPathComponent("icon_\(s)x\(s)@2x.png"))
}
