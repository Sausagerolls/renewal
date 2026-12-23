// Draws the app icon. usage: swift icon.swift <file.png>
import AppKit
let size = 1024.0
let rep = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: 1024, pixelsHigh: 1024, bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)!
NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: rep)
let box = NSRect(x: 100, y: 100, width: size - 200, height: size - 200)
NSGradient(starting: NSColor(red: 0.10, green: 0.62, blue: 0.56, alpha: 1), ending: NSColor(red: 0.04, green: 0.33, blue: 0.42, alpha: 1))!
    .draw(in: NSBezierPath(roundedRect: box, xRadius: 185, yRadius: 185), angle: -90)
let mark = NSImage(systemSymbolName: "arrow.triangle.2.circlepath", accessibilityDescription: nil)!
    .withSymbolConfiguration(.init(pointSize: 430, weight: .semibold).applying(.init(paletteColors: [.white])))!
mark.draw(in: NSRect(x: (size - mark.size.width) / 2, y: (size - mark.size.height) / 2, width: mark.size.width, height: mark.size.height))
try! rep.representation(using: .png, properties: [:])!.write(to: URL(fileURLWithPath: CommandLine.arguments[1]))
