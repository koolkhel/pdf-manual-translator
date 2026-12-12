// OCR an image with macOS Vision; prints one JSON object per text line:
// {"text": ..., "conf": ..., "box": [x0, y0, x1, y1]} in pixels, top-left origin.
// usage: swift ocr.swift image.png [lang ...]   (default langs: zh-Hans en-US)
import Foundation
import Vision
import AppKit

let args = CommandLine.arguments
guard args.count > 1, let img = NSImage(contentsOfFile: args[1]),
      let cg = img.cgImage(forProposedRect: nil, context: nil, hints: nil) else {
    FileHandle.standardError.write("cannot read image\n".data(using: .utf8)!)
    exit(1)
}
let w = Double(cg.width), h = Double(cg.height)
let req = VNRecognizeTextRequest()
req.recognitionLevel = .accurate
req.recognitionLanguages = args.count > 2 ? Array(args[2...]) : ["zh-Hans", "en-US"]
req.usesLanguageCorrection = true
req.minimumTextHeight = 0.002
try VNImageRequestHandler(cgImage: cg, options: [:]).perform([req])
for obs in req.results ?? [] {
    guard let top = obs.topCandidates(1).first else { continue }
    let b = obs.boundingBox                     // normalized, bottom-left origin
    let box = [b.minX * w, (1 - b.maxY) * h, b.maxX * w, (1 - b.minY) * h]
    let rec: [String: Any] = ["text": top.string, "conf": top.confidence, "box": box]
    let data = try JSONSerialization.data(withJSONObject: rec)
    print(String(data: data, encoding: .utf8)!)
}
