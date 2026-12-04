// swift-tools-version: 5.9
import PackageDescription
import AppleProductTypes

let package = Package(
    name: "DotIOS",
    platforms: [
        .iOS("17.0")
    ],
    products: [
        .iOSApplication(
            name: "Dot",
            targets: ["AppModule"],
            bundleIdentifier: "dev.dot.ios",
            teamIdentifier: "",
            displayVersion: "0.2.0",
            bundleVersion: "2",
            appIcon: .placeholder(icon: .mic),
            accentColor: .presetColor(.blue),
            supportedDeviceFamilies: [.phone, .pad],
            supportedInterfaceOrientations: [.portrait, .landscapeRight, .landscapeLeft],
            capabilities: [
                .microphone(purposeString: "Dot uses your microphone locally for voice commands."),
                .speechRecognition(purposeString: "Dot uses on-device Apple Speech Recognition."),
                .outgoingNetworkConnections()
            ]
        )
    ],
    targets: [
        .executableTarget(
            name: "AppModule",
            path: "Sources"
        )
    ]
)
