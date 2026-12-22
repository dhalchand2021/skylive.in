// Ported from PauliBot (https://github.com/cybopal/PauliBot), Copyright 2026 CyboPal,
// licensed under the Apache License 2.0. Adapted for Freefall's public API and tests.

import Foundation

/// Matches a requested option name against the options a pop-up menu, menu
/// button or combo box lists.
///
/// The match prefers an exact normalized name, then treats durations as the
/// same value ("5 minutes" and "300 seconds"), then allows a unique substring
/// match. Anything ambiguous returns nil: the caller reports the choices
/// rather than guessing one.
public enum OptionMatch {
    /// Comparison form: full-width characters folded to half-width, lowercased,
    /// common Chinese wordings mapped to English, then only letters and numbers
    /// kept.
    public static func norm(_ s: String) -> String {
        var t = (s.applyingTransform(.fullwidthToHalfwidth, reverse: false) ?? s).lowercased()
        for (from, to) in synonyms { t = t.replacingOccurrences(of: from, with: to) }
        return t.filter { $0.isLetter || $0.isNumber }
    }

    private static let synonyms: [(String, String)] = [
        ("永不", "never"), ("从不", "never"), ("永远不", "never"), ("立即", "immediately"), ("立刻", "immediately"),
        ("马上", "immediately"),
    ]

    private static let chineseDigits: [Character: Int] = [
        "零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5,
        "六": 6, "七": 7, "八": 8, "九": 9,
    ]

    /// Converts simple Chinese numerals (up to 99) to Arabic digits and expands
    /// half-unit phrases to `.5` / `0.5`.
    public static func arabic(_ s: String) -> String {
        var out = ""
        let chars = Array(s)
        var i = 0
        while i < chars.count {
            let c = chars[i]
            if chineseDigits[c] != nil || c == "十" {
                var j = i
                var value = 0
                var current = 0
                while j < chars.count, chineseDigits[chars[j]] != nil || chars[j] == "十" {
                    if chars[j] == "十" { value += (current == 0 ? 1 : current) * 10; current = 0 }
                    else { current = chineseDigits[chars[j]]! }
                    j += 1
                }
                value += current
                // Pattern "<number> + half-unit marker" (e.g., 1.5 hours)
                if j + 1 < chars.count, chars[j] == "个", chars[j + 1] == "半" { out += "\(value).5"; j += 2 }
                else { out += "\(value)" }
                i = j
                continue
            }
            if c == "半", (i + 1 < chars.count && (chars[i + 1] == "小" || chars[i + 1] == "分")) {
                out += "0.5"; i += 1; continue
            }
            out.append(c)
            i += 1
        }
        return out
    }

    /// Parses a duration phrase into seconds (e.g., "For 2 hours, 30 minutes",
    /// "After 5 minutes", or Chinese equivalents); nil when no duration is found.
    public static func seconds(_ s: String) -> Double? {
        var text = (s.applyingTransform(.fullwidthToHalfwidth, reverse: false) ?? s).lowercased()
        // Collapse "<digits> + half-unit" into ".5" before arabic() so the half marker is not converted separately
        text = text.replacingOccurrences(of: #"(\d+(?:\.\d+)?)个半"#, with: "$1.5", options: .regularExpression)
        text = arabic(text)
        // Trailing half marker after an hour/minute unit (e.g., "1 hour and a half")
        text = text.replacingOccurrences(of: #"(\d+(?:\.\d+)?)\s*(个小时|小时|钟头|分钟)半"#, with: "$1.5$2", options: .regularExpression)
        let units: [(String, Double)] = [
            ("seconds", 1), ("second", 1), ("secs", 1), ("sec", 1), ("秒钟", 1), ("秒", 1),
            ("minutes", 60), ("minute", 60), ("mins", 60), ("min", 60), ("分钟", 60), ("分", 60),
            ("hours", 3600), ("hour", 3600), ("hrs", 3600), ("hr", 3600), ("个小时", 3600), ("小时", 3600), ("钟头", 3600),
            ("days", 86400), ("day", 86400), ("天", 86400), ("weeks", 604800), ("week", 604800), ("周", 604800),
        ]
        let alternation = units.map { NSRegularExpression.escapedPattern(for: $0.0) }.joined(separator: "|")
        guard let re = try? NSRegularExpression(pattern: "(\\d+(?:\\.\\d+)?)\\s*(\(alternation))") else { return nil }
        var total = 0.0
        var found = false
        for m in re.matches(in: text, range: NSRange(text.startIndex..., in: text)) {
            guard let nr = Range(m.range(at: 1), in: text), let ur = Range(m.range(at: 2), in: text),
                  let n = Double(text[nr]), let unit = units.first(where: { $0.0 == String(text[ur]) }) else { continue }
            total += n * unit.1
            found = true
        }
        return found ? total : nil
    }

    /// True when `part` occurs in `whole` without splitting a contiguous run of
    /// digits (so "1" does not match inside "15").
    public static func containsWhole(_ whole: String, _ part: String) -> Bool {
        var from = whole.startIndex
        while let r = whole.range(of: part, range: from..<whole.endIndex) {
            let before = r.lowerBound > whole.startIndex ? whole[whole.index(before: r.lowerBound)] : nil
            let after = r.upperBound < whole.endIndex ? whole[r.upperBound] : nil
            let digitEdge = (part.first?.isNumber == true && before?.isNumber == true)
                || (part.last?.isNumber == true && after?.isNumber == true)
            if !digitEdge { return true }
            from = whole.index(after: r.lowerBound)
        }
        return false
    }

    /// Heuristic for menu items with external or irreversible side effects:
    /// the safety gate asks before such an option is selected.
    public static func risky(_ title: String) -> Bool {
        title.range(of: #"删除|移到废纸篓|移至废纸篓|清空|抹掉|退出登录|注销|卸载|发送|发布|付款|购买|delete|remove|trash|erase|sign out|log out|uninstall|\bsend\b|publish|purchase"#,
                    options: [.regularExpression, .caseInsensitive]) != nil
    }

    /// The index in `options` that `want` unambiguously names, or nil.
    public static func best(_ want: String, _ options: [String]) -> Int? {
        let w = norm(want)
        guard !w.isEmpty else { return nil }
        let normed = options.map(norm)
        let exact = normed.indices.filter { normed[$0] == w }
        if exact.count == 1 { return exact[0] }
        // When matching a duration, compare strictly by seconds so "15 minutes" never falls back to "5 minutes"
        if let ws = seconds(want) {
            let same = options.indices.filter { seconds(options[$0]) == ws }
            return same.count == 1 ? same[0] : nil
        }
        let containing = normed.indices.filter { !normed[$0].isEmpty && containsWhole(normed[$0], w) }
        if containing.count == 1 { return containing[0] }
        let within = normed.indices.filter { !normed[$0].isEmpty && containsWhole(w, normed[$0]) }
        if within.count == 1 { return within[0] }
        if within.count > 1 {
            let longest = within.max { normed[$0].count < normed[$1].count }!
            if within.filter({ normed[$0].count == normed[longest].count }).count == 1 { return longest }
        }
        return nil
    }
}
