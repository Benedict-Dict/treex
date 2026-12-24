import AppKit

let source = URL(fileURLWithPath: CommandLine.arguments[1])
let output = URL(fileURLWithPath: CommandLine.arguments[2])
guard let image = NSImage(contentsOf: source) else { throw CocoaError(.fileReadCorruptFile) }

func renderBitmap(size: Int) throws -> NSBitmapImageRep {
    guard let bitmap = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: size, pixelsHigh: size,
                                        bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true, isPlanar: false,
                                        colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0),
          let context = NSGraphicsContext(bitmapImageRep: bitmap) else { throw CocoaError(.fileWriteUnknown) }
    NSGraphicsContext.saveGraphicsState()
    NSGraphicsContext.current = context
    let bounds = NSRect(x: 0, y: 0, width: size, height: size)
    NSColor.clear.setFill()
    bounds.fill(using: .copy)
    image.draw(in: bounds)
    NSGraphicsContext.restoreGraphicsState()
    return bitmap
}

func renderPNG(size: Int) throws -> Data {
    let bitmap = try renderBitmap(size: size)
    guard let png = bitmap.representation(using: .png, properties: [:]) else { throw CocoaError(.fileWriteUnknown) }
    return png
}

func icnsBlock(_ type: String, _ payload: Data) -> Data {
    var block = Data(type.utf8)
    withUnsafeBytes(of: UInt32(payload.count + 8).bigEndian) { block.append(contentsOf: $0) }
    block.append(payload)
    return block
}

func smallIcon(size: Int, pixels: String, mask: String) throws -> Data {
    let bitmap = try renderBitmap(size: size)
    var red = Data(), green = Data(), blue = Data(), alpha = Data()
    func byte(_ component: CGFloat) -> UInt8 {
        UInt8((max(0, min(1, component)) * 255).rounded())
    }

    for y in 0..<size {
        for x in 0..<size {
            guard let color = bitmap.colorAt(x: x, y: y)?.usingColorSpace(.deviceRGB) else {
                throw CocoaError(.fileReadCorruptFile)
            }
            red.append(byte(color.redComponent))
            green.append(byte(color.greenComponent))
            blue.append(byte(color.blueComponent))
            alpha.append(byte(color.alphaComponent))
        }
    }
    // Legacy RGB icons accept literal runs of up to 128 bytes, separately for each channel.
    var rgb = Data()
    for channel in [red, green, blue] {
        for start in stride(from: 0, to: channel.count, by: 128) {
            let end = min(start + 128, channel.count)
            rgb.append(UInt8(end - start - 1))
            rgb.append(contentsOf: channel[start..<end])
        }
    }
    return icnsBlock(pixels, rgb) + icnsBlock(mask, alpha)
}

// Finder can scramble small PNG-backed ICNS entries. Use RGB and separate masks for the list icons.
var icons = try smallIcon(size: 16, pixels: "is32", mask: "s8mk")
icons += try smallIcon(size: 32, pixels: "il32", mask: "l8mk")
for (type, size) in [("ic07", 128), ("ic08", 256), ("ic09", 512), ("ic10", 1024)] {
    icons += try icnsBlock(type, renderPNG(size: size))
}
try icnsBlock("icns", icons).write(to: output)
