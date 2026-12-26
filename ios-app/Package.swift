// swift-tools-version: 5.9
import PackageDescription

let package = Package(
    name: "UniversalLANCaster",
    platforms: [
        .iOS(.v16),
    ],
    products: [
        .library(name: "UniversalLANCaster", targets: ["UniversalLANCaster"]),
    ],
    targets: [
        .target(
            name: "UniversalLANCaster",
            path: "UniversalLANCaster",
            exclude: ["Info.plist"]
        ),
    ]
)
