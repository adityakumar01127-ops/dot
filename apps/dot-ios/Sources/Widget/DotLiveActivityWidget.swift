import Foundation
import SwiftUI
#if canImport(WidgetKit) && canImport(ActivityKit)
import ActivityKit
import WidgetKit

/// Dynamic Island & Lock Screen Live Activity — Apple-compliant equivalent of Dot's floating pill.
struct DotLiveActivityWidget: Widget {
    var body: some WidgetConfiguration {
        ActivityConfiguration(for: DotActivityAttributes.self) { context in
            HStack(spacing: 12) {
                Circle()
                    .fill(context.state.requiresConfirm ? Color.orange : Color(red: 0.11, green: 0.31, blue: 0.85))
                    .frame(width: 12, height: 12)
                VStack(alignment: .leading, spacing: 2) {
                    Text("Dot • \(context.state.hudState)")
                        .font(.caption2.monospaced())
                        .foregroundStyle(.secondary)
                    Text(context.state.actionVerb)
                        .font(.subheadline.weight(.semibold))
                        .foregroundStyle(.white)
                        .lineLimit(1)
                }
                Spacer()
            }
            .padding(14)
            .activityBackgroundTint(Color(red: 0.067, green: 0.075, blue: 0.082))
        } dynamicIsland: { context in
            DynamicIsland {
                DynamicIslandExpandedRegion(.leading) {
                    Circle()
                        .fill(Color(red: 0.23, green: 0.51, blue: 0.96))
                        .frame(width: 14, height: 14)
                }
                DynamicIslandExpandedRegion(.center) {
                    Text(context.state.actionVerb)
                        .font(.subheadline.weight(.semibold))
                        .lineLimit(1)
                }
                DynamicIslandExpandedRegion(.trailing) {
                    Text(context.state.hudState)
                        .font(.caption2.monospaced())
                        .foregroundStyle(.secondary)
                }
            } compactLeading: {
                Circle()
                    .fill(Color(red: 0.23, green: 0.51, blue: 0.96))
                    .frame(width: 10, height: 10)
            } compactTrailing: {
                Text(context.state.hudState == "LISTENING" ? "REC" : "DOT")
                    .font(.caption2.monospaced())
            } minimal: {
                Circle()
                    .fill(Color(red: 0.23, green: 0.51, blue: 0.96))
                    .frame(width: 10, height: 10)
            }
        }
    }
}
#endif
