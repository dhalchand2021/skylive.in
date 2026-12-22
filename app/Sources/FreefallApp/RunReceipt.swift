import AppKit
import Foundation
import ImageIO

/// Stored inside the task so pruning History also removes its local receipt.
struct RunReceipt: Codable, Equatable {
    struct Decision: Codable, Equatable {
        let command: String
        var verdict: String
        var approved: Bool?

        var label: String {
            if let approved { return approved ? "Approved" : "Declined or timed out" }
            switch verdict {
            case "allow": return "Allowed"
            case "block": return "Blocked"
            case "confirm": return "Confirmation requested"
            default: return "Unknown"
            }
        }
    }

    var model: String
    var decisions: [Decision] = []
    var before: Data?
    var after: Data?

    mutating func record(_ command: String, verdict: String) {
        if let i = decisions.firstIndex(where: { $0.command == command }) {
            decisions[i].verdict = verdict
        } else {
            decisions.append(Decision(command: command, verdict: verdict))
        }
    }

    mutating func answer(_ command: String, approved: Bool) {
        guard let i = decisions.firstIndex(where: { $0.command == command }) else { return }
        decisions[i].approved = approved
    }

    static func thumbnail(_ jpeg: Data) -> Data? {
        guard let source = CGImageSourceCreateWithData(jpeg as CFData, nil),
              let image = CGImageSourceCreateThumbnailAtIndex(source, 0, [
                  kCGImageSourceCreateThumbnailFromImageAlways: true,
                  kCGImageSourceThumbnailMaxPixelSize: 480
              ] as CFDictionary) else { return nil }
        return NSBitmapImageRep(cgImage: image).representation(using: .jpeg, properties: [.compressionFactor: 0.65])
    }

    private static func escaped(_ text: String) -> String {
        text.replacingOccurrences(of: "&", with: "&amp;")
            .replacingOccurrences(of: "<", with: "&lt;")
            .replacingOccurrences(of: ">", with: "&gt;")
            .replacingOccurrences(of: "\"", with: "&quot;")
    }

    private static func verb(_ line: String) -> String {
        let word = String(line.prefix { !$0.isWhitespace })
        let known = ["move", "click", "double", "drag", "scroll", "type", "press", "hold", "release",
                     "wait", "inspect", "say", "done", "task", "note", "point", "focus", "open", "ink", "copy"]
        return known.contains(word) ? word : "Command"
    }

    /// Free-form fields and pixels have separate, explicit export permissions.
    static func html(_ task: TaskRecord, includeText: Bool = false, includeImages: Bool = false) -> String {
        let receipt = task.receipt
        let mode = ["dry-run", "drive", "background", "guide"].contains(task.mode) ? task.mode : "Unknown mode"
        let state = ["done", "stopped", "active", "queued"].contains(task.state) ? task.state : "Unknown status"
        var page = """
        <!doctype html><html lang="en"><meta charset="utf-8">
        <meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; img-src data:">
        <title>Freefall task receipt</title>
        <style>body{font:16px/1.5 system-ui;max-width:900px;margin:4% auto;padding:1rem;color:#183043}
        table{border-collapse:collapse;width:100%}td,th{text-align:left;padding:8px;border-bottom:1px solid #ddd}
        code,p{overflow-wrap:anywhere}figure{display:inline-block;width:46%;margin:1%}img{width:100%}</style>
        <body><h1>Freefall task receipt</h1><p>\(mode) · \(state) · \(task.steps.count) recorded actions</p>
        """
        if includeText {
            page += "<h2>\(escaped(task.title))</h2>"
            if let receipt { page += "<p>Configured model: \(escaped(receipt.model))</p>" }
            for note in task.notes { page += "<p>\(escaped(note))</p>" }
        } else {
            page += "<p>Request, model name, notes and command arguments hidden.</p>"
        }
        if includeImages, let receipt {
            for (caption, data) in [("First frame", receipt.before), ("Last frame", receipt.after)] {
                if let data {
                    page += "<figure><img alt=\"\(caption)\" src=\"data:image/jpeg;base64,\(data.base64EncodedString())\"><figcaption>\(caption)</figcaption></figure>"
                }
            }
        }
        page += "<table><tr><th>Command</th><th>Decision</th><th>Result</th><th>Total (ms)</th></tr>"
        let decisions = receipt?.decisions ?? []
        for step in task.steps {
            let command = includeText ? escaped(step.line) : verb(step.line)
            let decision = decisions.first { $0.command == step.id }?.label ?? "—"
            let result = step.ok ? (mode == "dry-run" ? "Simulated" : "OK") : "Failed"
            let total = String(format: "%.1f", step.totalMs)
            page += "<tr><td><code>\(command)</code></td><td>\(decision)</td><td>\(result)</td><td>\(total)</td></tr>"
        }
        for decision in decisions where !task.steps.contains(where: { $0.id == decision.command }) {
            page += "<tr><td>Command</td><td>\(decision.label)</td><td>No recorded result</td><td>—</td></tr>"
        }
        return page + "</table></body></html>"
    }
}

/// Bound to one active run. Only the first and most recent frame are held,
/// and only frames the client already sent through its normal capture path.
struct ReceiptFrames {
    private var run: String?
    private var first: Data?
    private var last: Data?

    mutating func observe(_ jpeg: Data, for key: String) {
        if run != key {
            self = ReceiptFrames()
            run = key
        }
        if first == nil { first = jpeg } else { last = jpeg }
    }

    mutating func finish(_ key: String, into receipt: inout RunReceipt) {
        guard run == key else { return }
        receipt.before = first.flatMap(RunReceipt.thumbnail)
        receipt.after = last.flatMap(RunReceipt.thumbnail)
        self = ReceiptFrames()
    }
}
