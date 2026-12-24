import AppKit
import Security
import CoreServices

extension Treex {
    // One explicit request. Only inspect the requested bundle identifier.
    static func printPackageFacts(identifier: String, paths: ArraySlice<String>) {
        let packages: [[String: Any]] = paths.map { path in
            var facts = [String: Any]()
            if let team = signingInfo(path)?[kSecCodeInfoTeamIdentifier as String] as? String {
                facts["team"] = team
            }
            if let item = MDItemCreate(nil, path as CFString),
               let used = MDItemCopyAttribute(item, kMDItemLastUsedDate) as? Date {
                facts["last_used"] = used.timeIntervalSince1970
            }
            return facts
        }
        let checked = Date().timeIntervalSince1970
        let instances: [[String: Any]] = NSRunningApplication.runningApplications(withBundleIdentifier: identifier).map { app in
            var facts = [String: Any]()
            facts["bundle"] = app.bundleURL?.resolvingSymlinksInPath().path
            facts["executable"] = app.executableURL?.resolvingSymlinksInPath().path
            facts["launched"] = app.launchDate?.timeIntervalSince1970
            return facts
        }
        let result: [String: Any] = ["packages": packages, "instances": instances, "checked": checked]
        if let data = try? JSONSerialization.data(withJSONObject: result) {
            FileHandle.standardOutput.write(data)
        }
    }

    private static func signingInfo(_ path: String) -> [String: Any]? {
        var code: SecStaticCode?
        let url = URL(fileURLWithPath: path, isDirectory: true)
        guard SecStaticCodeCreateWithPath(url as CFURL, [], &code) == errSecSuccess, let code else { return nil }
        var info: CFDictionary?
        guard SecCodeCopySigningInformation(code, SecCSFlags(rawValue: kSecCSSigningInformation),
                                            &info) == errSecSuccess else { return nil }
        return info as? [String: Any]
    }

    static func printAppGroups(at path: String) {
        guard let values = signingInfo(path),
              let entitlements = values[kSecCodeInfoEntitlementsDict as String] as? [String: Any],
              let groups = entitlements["com.apple.security.application-groups"] as? [String] else { return }
        for group in groups { print(group) }
    }
}
