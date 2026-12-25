// swift-tools-version: 6.0
import PackageDescription

let package = Package(
    name: "FachuanKit",
    platforms: [
        .iOS(.v17),
        .macOS(.v14),
    ],
    products: [
        .library(name: "FachuanKit", targets: ["FachuanKit"]),
        .library(name: "FachuanKitUI", targets: ["FachuanKitUI"]),
    ],
    targets: [
        .target(
            name: "FachuanKit",
            path: "Sources/FachuanKit"
        ),
        .target(
            name: "FachuanKitUI",
            dependencies: ["FachuanKit"],
            path: "Sources/FachuanKitUI",
            resources: [.process("Resources/Brand.xcassets"), .process("Resources/MenuBar.xcassets")]
        ),
        .testTarget(
            name: "FachuanKitTests",
            dependencies: ["FachuanKit", "FachuanKitUI"],
            path: "Tests/FachuanKitTests"
        ),
    ]
)
