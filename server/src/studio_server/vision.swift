import Foundation
import AppKit
import PDFKit
import Vision
import CoreImage

enum InputError: Error { case unreadable, tooLarge, noSubject }

func recognize(_ image: CGImage) throws -> String {
    let request = VNRecognizeTextRequest()
    request.recognitionLevel = .accurate
    request.recognitionLanguages = ["de-DE", "en-US"]
    try VNImageRequestHandler(cgImage: image).perform([request])
    return (request.results ?? []).compactMap { $0.topCandidates(1).first?.string }.joined(separator: "\n")
}

func process(_ data: Data) throws -> Data {
    let action = CommandLine.arguments.last ?? "ocr"
    let remove = action != "ocr"
    if !remove, data.starts(with: Data("%PDF".utf8)), let pdf = PDFDocument(data: data) {
        guard pdf.pageCount <= 25, !pdf.isLocked else { throw InputError.tooLarge }
        var pages = [String]()
        for index in 0..<pdf.pageCount {
            let text = try autoreleasepool {
                guard let page = pdf.page(at: index) else { throw InputError.unreadable }
                let thumbnail = page.thumbnail(of: NSSize(width: 2200, height: 2200), for: .mediaBox)
                guard let image = thumbnail.cgImage(forProposedRect: nil, context: nil, hints: nil)
                    else { throw InputError.unreadable }
                return try recognize(image)
            }
            if !text.isEmpty { pages.append("[\(index + 1)]\n\(text)") }
        }
        return Data(pages.joined(separator: "\n\n").utf8)
    }
    guard let source = CGImageSourceCreateWithData(data as CFData, nil) else { throw InputError.unreadable }
    let facts = CGImageSourceCopyPropertiesAtIndex(source, 0, nil) as? [CFString: Any]
    let pixels = (facts?[kCGImagePropertyPixelWidth] as? Double ?? 0) * (facts?[kCGImagePropertyPixelHeight] as? Double ?? 0)
    guard pixels <= 250_000_000 else { throw InputError.tooLarge }  // the largest camera of a phone has 200 million
    guard let image = CGImageSourceCreateThumbnailAtIndex(source, 0, [
              kCGImageSourceCreateThumbnailFromImageAlways: true,
              kCGImageSourceCreateThumbnailWithTransform: true,
              kCGImageSourceThumbnailMaxPixelSize: 4096
          ] as CFDictionary) else { throw InputError.unreadable }
    if !remove { return Data(try recognize(image).utf8) }
    if action == "faces" {
        let request = VNDetectFaceRectanglesRequest()
        try VNImageRequestHandler(cgImage: image).perform([request])
        let boxes = (request.results ?? []).prefix(32).map { observation -> [Double] in
            let b = observation.boundingBox
            return [Double(b.minX), Double(1-b.maxY), Double(b.width), Double(b.height)]
        }
        return try JSONEncoder().encode(boxes)
    }
    if action == "pose" {
        let request = VNDetectHumanBodyPoseRequest()
        try VNImageRequestHandler(cgImage: image).perform([request])
        let size = CGRect(x: 0, y: 0, width: image.width, height: image.height)
        let space = CGColorSpace(name: CGColorSpace.sRGB)!
        guard let ctx = CGContext(data: nil, width: image.width, height: image.height, bitsPerComponent: 8,
              bytesPerRow: 0, space: space, bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)
            else { throw InputError.unreadable }
        ctx.setFillColor(gray: 0, alpha: 1)
        ctx.fill(size)
        let joints: [VNHumanBodyPoseObservation.JointName] = [.nose,.neck,.rightShoulder,.rightElbow,.rightWrist,
            .leftShoulder,.leftElbow,.leftWrist,.rightHip,.rightKnee,.rightAnkle,.leftHip,.leftKnee,.leftAnkle,
            .rightEye,.leftEye,.rightEar,.leftEar]
        let links = [(1,2),(1,5),(2,3),(3,4),(5,6),(6,7),(1,8),(8,9),(9,10),(1,11),
                     (11,12),(12,13),(1,0),(0,14),(14,16),(0,15),(15,17)]
        let radius = max(2, max(size.width, size.height) / 128)
        var count = 0
        for person in request.results ?? [] {
            let points = try person.recognizedPoints(.all)
            func point(_ index: Int) -> CGPoint? {
                guard let p = points[joints[index]], p.confidence >= 0.25 else { return nil }
                return CGPoint(x: p.x * size.width, y: p.y * size.height)
            }
            ctx.setLineWidth(radius * 2)
            ctx.setLineCap(.round)
            for (i,pair) in links.enumerated() {
                guard let a = point(pair.0), let b = point(pair.1) else { continue }
                ctx.setStrokeColor(NSColor(calibratedHue: CGFloat(i)/18, saturation: 1, brightness: 0.6, alpha: 1).cgColor)
                ctx.strokeLineSegments(between: [a,b])
                count += 1
            }
            for i in joints.indices {
                guard let p = point(i) else { continue }
                ctx.setFillColor(NSColor(calibratedHue: CGFloat(i)/18, saturation: 1, brightness: 1, alpha: 1).cgColor)
                ctx.fillEllipse(in: CGRect(x:p.x-radius, y:p.y-radius, width:radius*2, height:radius*2))
            }
        }
        guard count > 0, let map = ctx.makeImage(),
              let data = CIContext().pngRepresentation(of: CIImage(cgImage:map), format:.RGBA8, colorSpace:space)
            else { throw InputError.noSubject }
        return data
    }
    if #available(macOS 14, *) {
        let handler = VNImageRequestHandler(cgImage: image)
        let request = VNGenerateForegroundInstanceMaskRequest()
        try handler.perform([request])
        guard let result = request.results?.first, !result.allInstances.isEmpty else { throw InputError.noSubject }
        var instances = result.allInstances
        if let n = Int(action.dropFirst(7)) {
            guard instances.contains(n) else { throw InputError.noSubject }
            instances = IndexSet(integer: n)
        }
        let pixelBuffer = try result.generateMaskedImage(ofInstances: instances, from: handler,
                                                         croppedToInstancesExtent: false)
        guard let png = CIContext().pngRepresentation(of: CIImage(cvPixelBuffer: pixelBuffer),
                format: .RGBA8, colorSpace: CGColorSpaceCreateDeviceRGB()) else { throw InputError.unreadable }
        return png
    }
    throw InputError.noSubject
}

func readExact(_ count: Int) throws -> Data {
    var data = Data()
    while data.count < count {
        let bytes = FileHandle.standardInput.readData(ofLength: count-data.count)
        if bytes.isEmpty {
            if data.isEmpty && count == 4 { return Data() }
            throw InputError.unreadable
        }
        data.append(bytes)
    }
    return data
}

do {
    if CommandLine.arguments.last == "faces" {
        while true {
            let header = try readExact(4)
            if header.isEmpty { break }
            let size = Int(header.withUnsafeBytes { UInt32(littleEndian: $0.loadUnaligned(as: UInt32.self)) })
            guard (8...4194304).contains(size) else { throw InputError.tooLarge }
            let frame = try readExact(size)
            let result = try autoreleasepool { try process(frame) }
            FileHandle.standardOutput.write(result + Data([10]))
        }
    } else {
        let output = try process(FileHandle.standardInput.readDataToEndOfFile())
        FileHandle.standardOutput.write(output)
    }
} catch InputError.noSubject {
    exit(2)
} catch {
    exit(1)
}
