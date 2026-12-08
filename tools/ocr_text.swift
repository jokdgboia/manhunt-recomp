// Reads the text in pictures with macOS's own text recognition (Vision), for
// tools/textures.py: which textures carry text, and whether an upscaled picture
// still reads the same. Built on demand by textures.py (swiftc, no packages).
//
//   ocr_text FILE.png [FILE.png ...]
// prints one line per file:  path<TAB>confidence<TAB>text   (text "" if none)
// Small pictures are read at 4x (Lanczos-like scaling by Core Image) so the
// recognizer sees letters a few pixels tall.
import AppKit
import CoreImage
import Foundation
import Vision

let context = CIContext(options: nil)

func readText(_ path: String) -> (Float, String) {
    guard let image = CIImage(contentsOf: URL(fileURLWithPath: path)) else { return (0, "") }
    var input = image
    let longest = max(image.extent.width, image.extent.height)
    if longest < 512 {
        // Letters in a 128x128 texture are 4-8 pixels tall: scale them up first.
        let factor = 512.0 / longest
        let filter = CIFilter(name: "CILanczosScaleTransform")!
        filter.setValue(image, forKey: kCIInputImageKey)
        filter.setValue(factor, forKey: kCIInputScaleKey)
        filter.setValue(1.0, forKey: kCIInputAspectRatioKey)
        if let out = filter.outputImage { input = out }
    }
    // Text in textures is light on dark as often as dark on light, and alpha
    // must not hide it: flatten onto mid grey.
    let grey = CIImage(color: CIColor(red: 0.5, green: 0.5, blue: 0.5)).cropped(to: input.extent)
    let flat = input.composited(over: grey)
    guard let cg = context.createCGImage(flat, from: flat.extent) else { return (0, "") }
    let request = VNRecognizeTextRequest()
    request.recognitionLevel = .accurate
    request.usesLanguageCorrection = false
    request.minimumTextHeight = 0.02
    let handler = VNImageRequestHandler(cgImage: cg, options: [:])
    do { try handler.perform([request]) } catch { return (0, "") }
    var words: [String] = []
    var confidence: Float = 0
    var count: Float = 0
    for observation in request.results ?? [] {
        guard let best = observation.topCandidates(1).first else { continue }
        words.append(best.string)
        confidence += best.confidence
        count += 1
    }
    return (count > 0 ? confidence / count : 0, words.joined(separator: " "))
}

for path in CommandLine.arguments.dropFirst() {
    autoreleasepool {
        let (confidence, text) = readText(path)
        let clean = text.replacingOccurrences(of: "\t", with: " ").replacingOccurrences(of: "\n", with: " ")
        print("\(path)\t\(String(format: "%.2f", confidence))\t\(clean)")
    }
}
