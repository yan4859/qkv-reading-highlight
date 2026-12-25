// 介面文字：和網頁讀同一份 strings.json（建置時放進 App）。規則和 i18n/__init__.py 的 fill() 一樣。
import Foundation

enum Strings {
    static let table: [String: [String: String]] = {
        guard let url = Bundle.main.url(forResource: "strings", withExtension: "json"), let data = try? Data(contentsOf: url),
              let t = try? JSONDecoder().decode([String: [String: String]].self, from: data) else { return [:] }
        return t
    }()

    static var lang: String {
        for tag in Locale.preferredLanguages.map({ $0.lowercased() }) {
            if tag.hasPrefix("zh") { return "zh-Hant" }
            if tag.hasPrefix("en") { return "en" }
        }
        return "en"
    }

    static func fill(_ text: String, _ params: [String: Any]) -> String {
        let re = try! NSRegularExpression(pattern: #"\{(\w+)(?:\|([^|{}]*)\|([^|{}]*))?\}"#)
        var out = "", last = text.startIndex
        for m in re.matches(in: text, range: NSRange(text.startIndex..., in: text)) {
            let whole = Range(m.range, in: text)!, name = String(text[Range(m.range(at: 1), in: text)!])
            out += text[last..<whole.lowerBound]
            if let one = Range(m.range(at: 2), in: text), let other = Range(m.range(at: 3), in: text) {
                out += (params[name] as? Int) == 1 ? text[one] : text[other]
            } else if let v = params[name] { out += "\(v)" }
            last = whole.upperBound
        }
        return out + text[last...]
    }
}

func t(_ key: String, _ params: [String: Any] = [:]) -> String {
    guard let s = Strings.table[key]?[Strings.lang] else { return key }
    return Strings.fill(s, params)
}
