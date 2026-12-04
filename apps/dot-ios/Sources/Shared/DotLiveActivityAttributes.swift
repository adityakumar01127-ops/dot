import Foundation
#if canImport(ActivityKit)
import ActivityKit

/// Live Activity / Dynamic Island state mirroring Dot's 5-state HUD on iPhone.
public struct DotActivityAttributes: ActivityAttributes {
    public struct ContentState: Codable, Hashable {
        public var hudState: String      // DORMANT | LISTENING | ACTING | CONFIRM | INTERACT
        public var actionVerb: String
        public var requiresConfirm: Bool

        public init(hudState: String, actionVerb: String, requiresConfirm: Bool = false) {
            self.hudState = hudState
            self.actionVerb = actionVerb
            self.requiresConfirm = requiresConfirm
        }
    }

    public var sessionTitle: String

    public init(sessionTitle: String = "Dot") {
        self.sessionTitle = sessionTitle
    }
}
#endif
