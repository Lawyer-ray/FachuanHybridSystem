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
            path: "Sources/FachuanKitUI"
        ),
        .testTarget(
            name: "FachuanKitTests",
            dependencies: ["FachuanKit"],
            path: "Tests/FachuanKitTests"
        ),
    ]
)
