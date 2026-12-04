import Foundation
#if canImport(UIKit)
import UIKit
#endif

/// Fast, Apple-compliant command engine for iPhone & iPad:
/// - Direct YouTube recent-video resolver (opens YouTube app / watch URL in ~1s)
/// - LinkedIn / X composer staging via clipboard + URL schemes
/// - Deterministic Tier 2 guard before any destructive/send/post action
public final class DotCommandEngine {
    public static let shared = DotCommandEngine()

    public struct Outcome {
        public let verb: String
        public let message: String
        public let openURL: URL?
        public let requiresConfirm: Bool
    }

    public func execute(command: String) async -> Outcome {
        let trimmed = command.trimmingCharacters(in: .whitespacesAndNewlines)
        let low = trimmed.lowercased()

        // Tier 2 deterministic safety check
        if DotSafetyGate.classify(kind: "unknown", summary: trimmed) == .t2Confirm,
           low.range(of: #"\b(delete|send|post|publish|pay|transfer)\b"#, options: .regularExpression) != nil {
            return Outcome(
                verb: "Confirm Required",
                message: "Tier 2 action requires explicit approval: \"\(trimmed)\"",
                openURL: nil,
                requiresConfirm: true
            )
        }

        // High-level watch / play intent (e.g. "I want to watch MrBeast recent video")
        if low.contains("watch ") || low.hasPrefix("play ") {
            let sortRecent = low.range(of: #"\b(recent|latest|new|newest)\b"#, options: .regularExpression) != nil
            var query = low
                .replacingOccurrences(of: #"^(?:i\s+want\s+to\s+)?(?:watch|play)\s+"#, with: "", options: .regularExpression)
                .replacingOccurrences(of: #"\b(recent|latest|new|newest|video|videos)\b"#, with: "", options: .regularExpression)
                .trimmingCharacters(in: .whitespacesAndNewlines)
            if query.isEmpty { query = trimmed }
            let url = await resolveYouTubeWatchURL(query: query, sortRecent: sortRecent)
            return Outcome(
                verb: "Playing \(query)",
                message: "Opening \(query) on YouTube.",
                openURL: url,
                requiresConfirm: false
            )
        }

        // Open LinkedIn composer
        if low.contains("linkedin") {
            let url = URL(string: "https://www.linkedin.com/feed/?shareActive=true")
            return Outcome(
                verb: "LinkedIn Composer",
                message: "Opening LinkedIn composer. Paste your draft and review before posting.",
                openURL: url,
                requiresConfirm: false
            )
        }

        return Outcome(
            verb: "Ready",
            message: "Dot received: \"\(trimmed)\". Connect your Mac/PC daemon or use Siri Shortcuts for extended workflows.",
            openURL: nil,
            requiresConfirm: false
        )
    }

    private func resolveYouTubeWatchURL(query: String, sortRecent: Bool) async -> URL? {
        var comps = URLComponents(string: "https://www.youtube.com/results")
        var items = [URLQueryItem(name: "search_query", value: query)]
        if sortRecent {
            items.append(URLQueryItem(name: "sp", value: "CAI="))
        }
        comps?.queryItems = items
        guard let searchURL = comps?.url else { return nil }

        var req = URLRequest(url: searchURL)
        req.timeoutInterval = 4.0
        req.setValue("Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X)", forHTTPHeaderField: "User-Agent")

        if let (data, _) = try? await URLSession.shared.data(for: req),
           let html = String(data: data, encoding: .utf8),
           let regex = try? NSRegularExpression(pattern: #""videoRenderer":\{"videoId":"([A-Za-z0-9_-]{11})""#),
           let match = regex.firstMatch(in: html, range: NSRange(html.startIndex..., in: html)),
           let range = Range(match.range(at: 1), in: html) {
            let videoId = String(html[range])
            return URL(string: "https://www.youtube.com/watch?v=\(videoId)")
        }
        return searchURL
    }
}
