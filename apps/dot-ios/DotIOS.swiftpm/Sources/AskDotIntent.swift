import Foundation
#if canImport(AppIntents)
import AppIntents

/// Native Apple App Intent: triggers via "Hey Siri, Ask Dot" or the iPhone Action Button.
@available(iOS 17.0, *)
struct AskDotIntent: AppIntent {
    static var title: LocalizedStringResource = "Ask Dot"
    static var description = IntentDescription("Run a voice or text command with Dot (e.g. 'Watch MrBeast recent video').")
    static var openAppWhenRun: Bool = true

    @Parameter(title: "Command")
    var command: String

    func perform() async throws -> some IntentResult & ProvidesDialog {
        let outcome = await DotCommandEngine.shared.execute(command: command)
        return .result(dialog: IntentDialog(stringLiteral: outcome.message))
    }
}

@available(iOS 17.0, *)
struct DotShortcutsProvider: AppShortcutsProvider {
    static var appShortcuts: [AppShortcut] {
        AppShortcut(
            intent: AskDotIntent(),
            phrases: [
                "Ask \(.applicationName)",
                "Run \(.applicationName) command",
                "Hey \(.applicationName)",
            ],
            shortTitle: "Ask Dot",
            systemImageName: "circle.fill"
        )
    }
}
#endif
