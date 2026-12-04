import SwiftUI
#if canImport(ActivityKit)
import ActivityKit
#endif

@main
struct DotIOSApp: App {
    var body: some Scene {
        WindowGroup {
            DotHomeView()
                .preferredColorScheme(.dark)
        }
    }
}

struct DotHomeView: View {
    @Environment(\.openURL) private var openURL
    @State private var inputText: String = ""
    @State private var hudState: String = "DORMANT"
    @State private var statusText: String = "Tap the dot, type a command, or say \"Hey Siri, Ask Dot\"."
    @State private var pendingConfirm: String? = nil

    private let bg = Color(red: 0.043, green: 0.051, blue: 0.059)
    private let surface = Color(red: 0.067, green: 0.075, blue: 0.082)
    private let cobalt = Color(red: 0.114, green: 0.306, blue: 0.847)

    var body: some View {
        ZStack {
            bg.ignoresSafeArea()
            VStack(spacing: 24) {
                HStack {
                    Circle()
                        .fill(cobalt)
                        .frame(width: 12, height: 12)
                    Text("Dot")
                        .font(.headline.weight(.bold))
                    Text("iOS • v0.2.0")
                        .font(.caption.monospaced())
                        .foregroundStyle(.secondary)
                    Spacer()
                }

                Spacer()

                // Central Dot indicator mirroring 5-state HUD
                VStack(spacing: 14) {
                    Circle()
                        .fill(hudState == "ACTING" ? cobalt : surface)
                        .overlay(Circle().stroke(cobalt, lineWidth: 2))
                        .frame(width: 64, height: 64)
                    Text(hudState)
                        .font(.caption.monospaced())
                        .foregroundStyle(.secondary)
                    Text(statusText)
                        .font(.subheadline)
                        .multilineTextAlignment(.center)
                        .foregroundStyle(.white)
                        .padding(.horizontal, 12)
                }

                if let confirmSummary = pendingConfirm {
                    VStack(spacing: 12) {
                        Text("Tier 2 Confirmation Required")
                            .font(.caption.monospaced())
                            .foregroundStyle(.orange)
                        Text(confirmSummary)
                            .font(.footnote)
                            .multilineTextAlignment(.center)
                        HStack(spacing: 12) {
                            Button("Cancel") {
                                pendingConfirm = nil
                                hudState = "DORMANT"
                                statusText = "Cancelled."
                            }
                            .buttonStyle(.bordered)
                            Button("Approve") {
                                pendingConfirm = nil
                                hudState = "DORMANT"
                                statusText = "Approved by Admin."
                            }
                            .buttonStyle(.borderedProminent)
                            .tint(cobalt)
                        }
                    }
                    .padding(16)
                    .background(surface)
                    .clipShape(RoundedRectangle(cornerRadius: 10))
                }

                Spacer()

                // Quick Command Console
                HStack(spacing: 10) {
                    TextField("e.g. Watch MrBeast recent video", text: $inputText)
                        .textFieldStyle(.plain)
                        .padding(12)
                        .background(surface)
                        .clipShape(RoundedRectangle(cornerRadius: 8))
                        .onSubmit { runCommand() }
                    Button("Go") { runCommand() }
                        .buttonStyle(.borderedProminent)
                        .tint(cobalt)
                }

                Text("Tip: Bind \"Ask Dot\" to your iPhone Action Button or say \"Hey Siri, Ask Dot\".")
                    .font(.caption2)
                    .foregroundStyle(.secondary)
                    .multilineTextAlignment(.center)
            }
            .padding(24)
        }
    }

    private func runCommand() {
        let cmd = inputText.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !cmd.isEmpty else { return }
        inputText = ""
        hudState = "ACTING"
        statusText = "Working on \"\(cmd)\"…"
        updateLiveActivity(state: "ACTING", verb: cmd)

        Task {
            let outcome = await DotCommandEngine.shared.execute(command: cmd)
            await MainActor.run {
                if outcome.requiresConfirm {
                    hudState = "CONFIRM"
                    pendingConfirm = outcome.message
                    statusText = outcome.verb
                    updateLiveActivity(state: "CONFIRM", verb: outcome.verb, confirm: true)
                } else {
                    hudState = "DORMANT"
                    statusText = outcome.message
                    updateLiveActivity(state: "DORMANT", verb: outcome.verb)
                    if let url = outcome.openURL {
                        openURL(url)
                    }
                }
            }
        }
    }

    private func updateLiveActivity(state: String, verb: String, confirm: Bool = false) {
        #if canImport(ActivityKit)
        if #available(iOS 16.2, *), ActivityAuthorizationInfo().areActivitiesEnabled {
            let content = DotActivityAttributes.ContentState(
                hudState: state,
                actionVerb: verb,
                requiresConfirm: confirm
            )
            if let existing = Activity<DotActivityAttributes>.activities.first {
                Task { await existing.update(ActivityContent(state: content, staleDate: nil)) }
            } else {
                _ = try? Activity<DotActivityAttributes>.request(
                    attributes: DotActivityAttributes(sessionTitle: "Dot"),
                    content: ActivityContent(state: content, staleDate: nil)
                )
            }
        }
        #endif
    }
}
