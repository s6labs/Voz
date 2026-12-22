// Draws Voz's icon: an open book with sound waves, 1024 px PNG.
// Usage: swift scripts/make_icon.swift out.png
import AppKit

let size = 1024.0
let out = CommandLine.arguments.count > 1 ? CommandLine.arguments[1] : "icon.png"
let rep = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: Int(size), pixelsHigh: Int(size),
                           bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true, isPlanar: false,
                           colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)!
NSGraphicsContext.saveGraphicsState()
NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: rep)

// Rounded square in the app's ember colours (macOS icon grid: 824 px body).
let inset = 100.0
let body = NSRect(x: inset, y: inset, width: size - 2 * inset, height: size - 2 * inset)
let shape = NSBezierPath(roundedRect: body, xRadius: 185, yRadius: 185)
NSGradient(starting: NSColor(red: 0.80, green: 0.40, blue: 0.20, alpha: 1),
           ending: NSColor(red: 0.53, green: 0.22, blue: 0.10, alpha: 1))!.draw(in: shape, angle: -90)

func symbol(_ name: String, _ pt: CGFloat, _ color: NSColor) -> NSImage? {
    let cfg = NSImage.SymbolConfiguration(pointSize: pt, weight: .semibold)
        .applying(NSImage.SymbolConfiguration(paletteColors: [color]))
    return NSImage(systemSymbolName: name, accessibilityDescription: nil)?.withSymbolConfiguration(cfg)
}

let cream = NSColor(red: 0.99, green: 0.96, blue: 0.90, alpha: 1)
if let book = symbol("book.fill", 380, cream) {
    let s = book.size
    book.draw(in: NSRect(x: (size - s.width) / 2, y: 430, width: s.width, height: s.height))
}
if let wave = symbol("waveform", 210, cream.withAlphaComponent(0.92)) {
    let s = wave.size
    wave.draw(in: NSRect(x: (size - s.width) / 2, y: 190, width: s.width, height: s.height))
}
NSGraphicsContext.restoreGraphicsState()
try! rep.representation(using: .png, properties: [:])!.write(to: URL(fileURLWithPath: out))
print("wrote \(out)")
