import Foundation

/// Replacements affect speech only. The written reply stays unchanged.
public enum SpeechPronunciations {
    public static func apply(_ rules: String, to text: String) -> String {
        let text = text.precomposedStringWithCanonicalMapping
        var words: [String: String] = [:]
        for line in rules.split(whereSeparator: \.isNewline) {
            let parts = line.split(separator: "=", maxSplits: 1).map {
                String($0).trimmingCharacters(in: .whitespacesAndNewlines)
                    .precomposedStringWithCanonicalMapping
            }
            guard parts.count == 2, !parts[0].isEmpty, !parts[1].isEmpty else { continue }
            words[parts[0].lowercased()] = parts[1]
        }
        guard !words.isEmpty else { return text }
        let alternatives = words.keys.sorted {
            $0.count == $1.count ? $0 < $1 : $0.count > $1.count
        }.map(NSRegularExpression.escapedPattern(for:)).joined(separator: "|")
        let pattern = #"(?<![\p{L}\p{N}_])(?:"# + alternatives + #")(?![\p{L}\p{N}_])"#
        guard let regex = try? NSRegularExpression(pattern: pattern, options: .caseInsensitive) else { return text }
        let original = text as NSString
        let result = NSMutableString(string: text)
        let matches = regex.matches(in: text, range: NSRange(location: 0, length: original.length))
        for match in matches.reversed() {
            let key = original.substring(with: match.range).lowercased()
            if let spoken = words[key] { result.replaceCharacters(in: match.range, with: spoken) }
        }
        return result as String
    }
}

final class PronouncedSpeech: SpeechEngine {
    let engine: SpeechEngine
    let rules: String
    var name: String { engine.name }
    init(engine: SpeechEngine, rules: String) { self.engine = engine; self.rules = rules }
    func speak(_ text: String) { engine.speak(SpeechPronunciations.apply(rules, to: text)) }
    func stop() { engine.stop() }
}
