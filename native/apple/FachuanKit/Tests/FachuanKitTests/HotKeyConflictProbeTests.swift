#if os(macOS)
import Carbon.HIToolbox
import XCTest
@testable import FachuanKit

final class HotKeyConflictProbeTests: XCTestCase {
    func testEnabledOptionSpaceSymbolicHotKeyConflicts() {
        let entries = [HotKeyConflictProbe.SymbolicHotKey(keyCode: Int(kVK_Space), carbonModifiers: Int(optionKey))]
        XCTAssertTrue(HotKeyConflictProbe.hasEnabledSymbolicConflict(in: entries))
    }

    func testOtherModifiersOnSpaceDoNotConflict() {
        let entries = [
            HotKeyConflictProbe.SymbolicHotKey(keyCode: Int(kVK_Space), carbonModifiers: Int(cmdKey)),
            HotKeyConflictProbe.SymbolicHotKey(keyCode: Int(kVK_Space), carbonModifiers: Int(controlKey)),
            HotKeyConflictProbe.SymbolicHotKey(keyCode: Int(kVK_Space), carbonModifiers: Int(controlKey | optionKey))
        ]
        XCTAssertFalse(HotKeyConflictProbe.hasEnabledSymbolicConflict(in: entries))
    }

    func testExtraModifierBitsAreIgnored() {
        let entries = [HotKeyConflictProbe.SymbolicHotKey(keyCode: Int(kVK_Space), carbonModifiers: Int(optionKey) | 0x20000)]
        XCTAssertTrue(HotKeyConflictProbe.hasEnabledSymbolicConflict(in: entries))
    }

    func testNSEventStyleModifiersAlsoConflict() {
        // 本机 com.apple.symbolichotkeys plist 原始值是 NSEvent 位：option = 1<<19。
        let conflict = [HotKeyConflictProbe.SymbolicHotKey(keyCode: Int(kVK_Space), carbonModifiers: 1 << 19)]
        XCTAssertTrue(HotKeyConflictProbe.hasEnabledSymbolicConflict(in: conflict))
        let nonConflicts = [
            HotKeyConflictProbe.SymbolicHotKey(keyCode: Int(kVK_Space), carbonModifiers: 1 << 20),
            HotKeyConflictProbe.SymbolicHotKey(keyCode: Int(kVK_Space), carbonModifiers: 1 << 18),
            HotKeyConflictProbe.SymbolicHotKey(keyCode: Int(kVK_Space), carbonModifiers: (1 << 18) | (1 << 19)),
            HotKeyConflictProbe.SymbolicHotKey(keyCode: Int(kVK_Space), carbonModifiers: (1 << 20) | (1 << 19))
        ]
        XCTAssertFalse(HotKeyConflictProbe.hasEnabledSymbolicConflict(in: nonConflicts))
    }

    func testDifferentKeyDoesNotConflict() {
        let entries = [HotKeyConflictProbe.SymbolicHotKey(keyCode: Int(kVK_Tab), carbonModifiers: Int(optionKey))]
        XCTAssertFalse(HotKeyConflictProbe.hasEnabledSymbolicConflict(in: entries))
    }

    func testRegistrationClassification() {
        XCTAssertEqual(HotKeyConflictProbe.classifyRegistration(noErr), .active)
        XCTAssertEqual(HotKeyConflictProbe.classifyRegistration(OSStatus(eventHotKeyExistsErr)), .registrationConflict)
        XCTAssertEqual(HotKeyConflictProbe.classifyRegistration(OSStatus(-50)), .failed(-50))
    }

    func testSandboxOptionBugBlocksOnly15_0And15_1() {
        func isBlocked(_ major: Int, _ minor: Int, sandboxed: Bool = true) -> Bool {
            HotKeyConflictProbe.isBlockedBySandboxOptionBug(
                carbonModifiers: Int(optionKey),
                isSandboxed: sandboxed,
                osVersion: OperatingSystemVersion(majorVersion: major, minorVersion: minor, patchVersion: 0)
            )
        }
        XCTAssertTrue(isBlocked(15, 0))
        XCTAssertTrue(isBlocked(15, 1))
        XCTAssertFalse(isBlocked(15, 2))
        XCTAssertFalse(isBlocked(14, 0))
        XCTAssertFalse(isBlocked(26, 0))
        XCTAssertFalse(isBlocked(15, 0, sandboxed: false))
    }

    func testCommandOptionIsNotBlockedByOptionOnlyBug() {
        XCTAssertFalse(HotKeyConflictProbe.isBlockedBySandboxOptionBug(
            carbonModifiers: Int(cmdKey | optionKey),
            isSandboxed: true,
            osVersion: OperatingSystemVersion(majorVersion: 15, minorVersion: 1, patchVersion: 0)
        ))
    }
}
#endif
