// swift-tools-version: 5.8
// Freefall macOS client, manifest for the Swift 5.8 Command Line Tools that
// ship for macOS 13. SwiftPM picks this file over Package.swift on a 5.8
// toolchain. The test targets need swift-testing (Swift 6) and are left out.
import PackageDescription

let package = Package(
    name: "Freefall",
    platforms: [.macOS("13.3")],
    products: [
        .library(name: "FreefallCore", targets: ["FreefallCore"]),
        .library(name: "FreefallClient", targets: ["FreefallClient"]),
        .executable(name: "FreefallApp", targets: ["FreefallApp"]),
        .executable(name: "freefall-client", targets: ["freefall-client"]),
        .executable(name: "FixtureApp", targets: ["FixtureApp"]),
    ],
    targets: [
        .target(name: "FreefallCore"),
        .target(
            name: "FreefallClient",
            dependencies: ["FreefallCore"],
            linkerSettings: [
                .linkedFramework("ScreenCaptureKit"),
                .linkedFramework("AVFoundation"),
                .linkedFramework("ApplicationServices"),
                .linkedFramework("AppKit"),
                .linkedFramework("Carbon"),
                .linkedFramework("CoreAudio"),
                .linkedFramework("AudioToolbox"),
                .linkedFramework("ServiceManagement"),
            ]
        ),
        .executableTarget(
            name: "FreefallApp",
            dependencies: ["FreefallCore", "FreefallClient"],
            linkerSettings: [.linkedFramework("Carbon"), .linkedFramework("Security")]
        ),
        .executableTarget(name: "freefall-client", dependencies: ["FreefallCore", "FreefallClient"]),
        .executableTarget(name: "FixtureApp"),
    ]
)
