import Foundation

/// Deterministic Tier 0 / Tier 1 / Tier 2 classifier enforced outside any LLM.
public enum SafetyTier: String, Codable {
    case t0Auto
    case t1Reversible
    case t2Confirm
}

public enum DotSafetyGate {
    private static let tier2Regex = try! NSRegularExpression(
        pattern: #"\b(delete|remove|trash|send|post|publish|pay|payment|transfer|purchase|buy|password)\b"#,
        options: [.caseInsensitive]
    )

    public static func classify(kind: String, summary: String) -> SafetyTier {
        let range = NSRange(summary.startIndex..., in: summary)
        if tier2Regex.firstMatch(in: summary, range: range) != nil {
            return .t2Confirm
        }
        switch kind {
        case "content.research_draft", "clipboard.read":
            return .t0Auto
        case "media.play", "url.open", "social.compose", "clipboard.write":
            return .t1Reversible
        default:
            return .t2Confirm
        }
    }
}
