# Dot for iOS (`apps/dot-ios`)

Native SwiftUI iOS 17+ companion for **Dot** built strictly within Apple's platform model:

- **Dynamic Island & Live Activity (`DotLiveActivityWidget.swift`):** Apple's native equivalent of Dot's floating pill.
- **Siri & iPhone Action Button (`AskDotIntent.swift`):** Say *"Hey Siri, Ask Dot"* or map **Ask Dot** to the iPhone Action Button via Apple Shortcuts.
- **Direct Media Playback & Tier 2 Safety Gate (`DotCommandEngine.swift`, `DotSafetyGate.swift`):** Resolves natural commands like *"Watch MrBeast recent video"* straight to YouTube in ~1s and enforces deterministic Tier 2 confirmation before any destructive/send/post action.

## Build & Install on Your iPhone (Xcode)

```zsh
cd apps/dot-ios
brew install xcodegen   # once
xcodegen generate
open DotIOS.xcodeproj
```

1. Select your Apple Team under **Signing & Capabilities** for both `DotIOS` and `DotLiveActivityExtension`.
2. Connect your iPhone and press **Run (`Cmd+R`)** — or archive to **TestFlight** for public iOS beta testers.
