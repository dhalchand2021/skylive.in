import AppKit
import FreefallCore

/// Reads the target app's element table (`ax.elements`) with the same walk
/// `ax.query` uses (`AXSearch`), and re-reads one element before acting.
///
/// Privacy: only the app the capture is bound to (pid plus start time) is
/// read, never another app; password fields and what is under them are never
/// listed; elements whose top-left is not on the frame are skipped.
public enum ElementReader {
    /// Roles the model acts on directly (listed first).
    static let actionable: Set<String> = AXNode.textRoles.union(AXNode.pressRoles).union(["AXCell", "AXRow"])

    /// What the client remembers about an element: its role, its name and
    /// where it is.
    ///
    /// `scale`: an app that reports its content scaled (a Chromium shell with
    /// its own UI zoom) hands out coordinates that are smaller than the
    /// screen; the factor that turns them back into real points is applied
    /// here, so the snapshot, the click and the re-read all speak the same
    /// coordinate space.
    public static func snapshot(_ n: AXNode, scale: Double? = nil) -> ElementSnapshot? {
        let role = n.role
        guard !role.isEmpty, let f = n.frame else { return nil }  // gone, or not on screen
        let name = [n.title, n.label, n.string("AXPlaceholderValue") ?? "", n.identifier].joined(separator: "\u{1F}")
        let real = scale.map { k in ElementReader.scaled(f, k) } ?? f
        return ElementSnapshot(role: role, name: name, frame: [Double(real.minX), Double(real.minY), Double(real.width), Double(real.height)],
                               enabled: n.enabled, pid: n.pid, scale: scale)
    }

    /// A frame scaled around the screen origin, the way an app that zooms its
    /// own content reports it: both the position and the size.
    static func scaled(_ f: CGRect, _ k: Double) -> CGRect {
        CGRect(x: f.minX * k, y: f.minY * k, width: f.width * k, height: f.height * k)
    }

    /// The numbered table for one frame: actionable and enabled first, at most `limit`.
    public static func table(of app: NSRunningApplication?, mapping: Mapping?, limit: Int = ElementOrdering.defaultLimit)
        -> (entries: [ElementEntry<AXNode>], truncated: Bool)
    {
        let (_, found) = AXSearch.collect(of: app, mapping: mapping, limit: limit * 3, maxNodes: 4000)
        let entries: [ElementEntry<AXNode>] = found.compactMap { node, info, scale in
            guard let snap = snapshot(node, scale: scale) else { return nil }
            return ElementEntry(info: info, actionable: actionable.contains(info.role), snapshot: snap, ref: node)
        }
        let (numbered, cut) = ElementOrdering.numbered(entries, limit: limit)
        return (numbered, cut || found.count >= limit * 3)
    }
}
