import Foundation
import Testing
@testable import FreefallCore

/// Public #1508: on macOS 27.3 the Accessibility link opens "System & App
/// Protection Override", while Freefall still said Accessibility and gave no
/// word on limiting it to chosen apps.
@Suite struct ControlPermissionTests {
    func v(_ major: Int, _ minor: Int) -> OperatingSystemVersion {
        OperatingSystemVersion(majorVersion: major, minorVersion: minor, patchVersion: 0)
    }

    @Test func olderMacOSKeepsAccessibilityAndNoNote() {
        for version in [v(14, 0), v(26, 6), v(27, 0), v(27, 2)] {
            #expect(ControlPermission.name(version) == "Accessibility")
            #expect(ControlPermission.note(version) == nil)
            #expect(ControlPermission.missingNote(version) == nil)
        }
    }

    @Test func macOS27Point3AndLaterNameTheOverridePage() {
        for version in [v(27, 3), v(27, 4), v(28, 0)] {
            #expect(ControlPermission.name(version) == "System & App Protection Override")
            let note = ControlPermission.note(version) ?? ""
            #expect(note.contains("System & App Protection Override"))
            #expect(note.contains("choose only the apps Freefall may control"))
            #expect(note.contains("instead of Bypass System Protections"))
            // The page only lists apps Apple has designated, so a user staring
            // at a missing entry is told why instead of hunting for an Add button.
            let missing = ControlPermission.missingNote(version) ?? ""
            #expect(missing.contains("accessibility designation"))
            #expect(missing.contains("will not appear here"))
            #expect(note.contains(missing))
        }
    }

    @Test func theAccessibilityProblemMatchesThePageOn27Point3() {
        let old = InputReadiness.accessibility(controlName: "Accessibility", version: v(26, 6))
        #expect(old.full.contains("turn on Freefall (not your terminal)"))
        #expect(!old.full.contains("designated"))

        let new = InputReadiness.accessibility(controlName: "System & App Protection Override", version: v(27, 3))
        #expect(new.full.contains("System & App Protection Override"))
        #expect(new.full.contains("Ask First or At Any Time"))
        #expect(new.full.contains("If Freefall is not listed there"))
        #expect(!new.full.contains("remove Freefall with -"))
    }
}
