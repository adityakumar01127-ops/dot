# Dot for iOS (`apps/dot-ios`)

Native SwiftUI iOS 17+ companion for **Dot** built strictly within Apple's platform model:

- **Dynamic Island & Live Activity (`DotLiveActivityWidget.swift`):** Apple's native equivalent of Dot's floating pill.
- **Siri & iPhone Action Button (`AskDotIntent.swift`):** Say *"Hey Siri, Ask Dot"* or map **Ask Dot** to the iPhone Action Button via Apple Shortcuts.
- **Direct Media Playback & Tier 2 Safety Gate (`DotCommandEngine.swift`, `DotSafetyGate.swift`):** Resolves natural commands like *"Watch MrBeast recent video"* straight to YouTube in ~1s and enforces deterministic Tier 2 confirmation before any destructive/send/post action.

## Build & Install on Your iPhone (Zero Dependencies — Just Xcode!)

```zsh
open ~/dot/apps/dot-ios/DotIOS.swiftpm
```

1. Xcode opens **Dot** directly (no Homebrew or `xcodegen` required).
2. Select your Apple ID (**Personal Team**) under **Signing & Capabilities**.
3. Connect your iPhone and press **Run (`Cmd+R`)**!
