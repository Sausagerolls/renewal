// Reads what renewal.py saw and runs its commands. The background job does the renewing, whether this app is open or not.
import AppKit
import ServiceManagement
import SwiftUI

struct Snapshot: Codable {
    struct Device: Codable, Identifiable {
        var udid: String, name: String, monitored: Bool, reachable: Bool, seen: Date?
        var apps: [Installed], others: [String]
        var id: String { udid }
    }
    struct Installed: Codable, Identifiable {
        var id: String, name: String, version: String, end: Date, changed: Bool
        var days: Int { Int((end.timeIntervalSinceNow / 86400).rounded(.down)) }
    }
    struct Stored: Codable, Identifiable { var id: String, name: String, version: String, size: Int, icon: String?, files: Int? }

    var time: Date, last_check: Date?, certificate_end: Date?
    var place: String, folder: String, renew_days: Int
    var devices: [Device], library: [Stored]
}

@MainActor
final class Model: ObservableObject {
    @Published var snapshot: Snapshot?
    @Published var activity: String?
    @Published var problem: String?
    @Published var job = true
    @Published var blocked = false          // macOS has not let this app use the local network
    @Published var atLogin = SMAppService.mainApp.status == .enabled

    nonisolated static let support = NSHomeDirectory() + "/Library/Application Support/Renewal"
    nonisolated static let tool = support + "/renewal.py"
    private var icons: [String: NSImage] = [:]
    static let log = NSHomeDirectory() + "/Library/Logs/Renewal.log"
    static let service = "io.github.sausagerolls.renewal"

    init() {
        if !UserDefaults.standard.bool(forKey: "started") {      // the first start: open at login from now on, until switched off
            UserDefaults.standard.set(true, forKey: "started")
            setLogin(true)
        }
        read()
        refresh()
        // The background job writes the file too, so look at it now and then. Devices are asked again only every half hour.
        Timer.scheduledTimer(withTimeInterval: 30, repeats: true) { [weak self] _ in
            Task { @MainActor in
                guard let self else { return }
                self.read()
                if self.activity == nil, self.blocked || (self.snapshot?.time.timeIntervalSinceNow ?? -9999) < -1800 { self.refresh() }
            }
        }
    }

    var monitored: [Snapshot.Device] { snapshot?.devices.filter(\.monitored) ?? [] }

    /// What needs the user, most pressing first.
    var warnings: [String] {
        guard let snapshot else { return [] }
        var out: [String] = []
        if !job { out.append("The background job is not running. Run install.sh again.") }
        if let end = snapshot.certificate_end {
            if end.timeIntervalSinceNow < 45 * 86400 { out.append("Your signing certificate ends \(end.formatted(date: .long, time: .omitted)). In Xcode, open Settings > Accounts > Manage Certificates and add an Apple Development certificate.") }
        } else { out.append("No valid signing certificate was found on this Mac.") }
        for device in monitored {
            for app in device.apps {
                if app.days < 0 { out.append("\(app.name) on \(device.name) has expired.") }
                else if app.changed && app.days < snapshot.renew_days { out.append("\(app.name) on \(device.name) is a different build from the library. Add that build so it can be renewed.") }
                else if app.days < snapshot.renew_days / 2 { out.append("\(app.name) on \(device.name) expires in \(app.days) days and has not been renewed yet.") }
            }
        }
        return out
    }

    func read() {
        let decoder = JSONDecoder()
        decoder.dateDecodingStrategy = .iso8601
        if let data = FileManager.default.contents(atPath: Self.support + "/status.json"), let new = try? decoder.decode(Snapshot.self, from: data) { snapshot = new }
    }

    /// The icon of an app in the library. Its file has a new name when the app changes.
    func icon(_ id: String) -> NSImage? {
        guard let path = snapshot?.library.first(where: { $0.id == id })?.icon else { return nil }
        if let known = icons[path] { return known }
        let image = NSImage(contentsOfFile: path)
        icons[path] = image
        return image
    }

    func files(_ id: String) -> Int { snapshot?.library.first { $0.id == id }?.files ?? 0 }
    func missing(on device: Snapshot.Device) -> [Snapshot.Stored] { snapshot?.library.filter { app in !device.apps.contains { $0.id == app.id } } ?? [] }

    func refresh() { run("Looking at your devices…", [["status"]]) }
    func check() { run("Checking what is due…", [["check"]]) }
    func monitor(_ device: Snapshot.Device, _ on: Bool) { run("Saving…", [[on ? "monitor" : "ignore", device.udid], ["status"]]) }
    func renew(_ app: Snapshot.Installed, on device: Snapshot.Device) {
        run("Renewing \(app.name) on \(device.name)…", [["renew", app.id, "--device", device.udid], ["status"]])
    }
    func install(_ id: String, _ name: String, on device: Snapshot.Device, filesOnly: Bool) {
        run(filesOnly ? "Putting back the game files of \(name)…" : "Installing \(name) on \(device.name)…",
            [["install", id, "--device", device.udid] + (filesOnly ? ["--files-only"] : []), ["status"]])
    }
    func add(_ files: [URL]) {
        guard !files.isEmpty else { return }
        run("Adding to the library…", [["add"] + files.map(\.path), ["status"]])
    }

    func chooseApps() {
        let panel = NSOpenPanel()
        panel.allowsMultipleSelection = true
        panel.allowedContentTypes = [.applicationBundle, .init(filenameExtension: "ipa")!]
        panel.message = "Choose signed iPhone or iPad apps, or .ipa files"
        panel.prompt = "Add"
        NSApp.activate()
        if panel.runModal() == .OK { add(panel.urls) }
    }

    func setLogin(_ on: Bool) {
        do { if on { try SMAppService.mainApp.register() } else { try SMAppService.mainApp.unregister() } } catch { problem = error.localizedDescription }
        atLogin = SMAppService.mainApp.status == .enabled
    }

    private func run(_ doing: String, _ commands: [[String]]) {
        guard activity == nil else { return }
        activity = doing
        problem = nil
        Task {
            var errors: [String] = []
            for command in commands {
                let (code, text) = await Self.launch("/usr/bin/python3", [Self.tool] + command) { line in
                    // A long job says how far it is in lines that start with two spaces.
                    if line.hasPrefix("  ") { Task { @MainActor in if self.activity != nil { self.activity = line.trimmingCharacters(in: .whitespaces).capitalizedFirst } } }
                }
                let lines = text.split(separator: "\n").map(String.init)
                let found = lines.filter { $0.hasPrefix("ERROR: ") }.map { String($0.dropFirst(7)) }
                errors += found.isEmpty && code != 0 ? [lines.last ?? "renewal.py stopped."] : found
            }
            job = await Self.launch("/bin/launchctl", ["print", "gui/\(getuid())/\(Self.service)"]).0 == 0
            read()
            blocked = errors.contains { $0.contains("No route to host") }
            problem = errors.isEmpty ? nil : blocked
                ? "Renewal cannot reach your server. If macOS asks about the local network, choose Allow, or turn Renewal on in System Settings > Privacy & Security > Local Network. If it is on, check that the server is running."
                : errors.joined(separator: "\n")
            activity = nil
        }
    }

    private nonisolated static func launch(_ path: String, _ arguments: [String], line: (@Sendable (String) -> Void)? = nil) async -> (Int32, String) {
        await Task.detached {
            let process = Process(), pipe = Pipe()
            process.executableURL = URL(fileURLWithPath: path)
            process.arguments = arguments
            process.standardOutput = pipe
            process.standardError = pipe
            process.standardInput = FileHandle.nullDevice
            do { try process.run() } catch { return (1, "ERROR: " + error.localizedDescription) }
            var data = Data(), start = 0
            while case let more = pipe.fileHandleForReading.availableData, !more.isEmpty {
                data.append(more)
                while let end = data[start...].firstIndex(of: 10) {
                    line?(String(decoding: data[start..<end], as: UTF8.self))
                    start = end + 1
                }
            }
            process.waitUntilExit()
            return (process.terminationStatus, String(decoding: data, as: UTF8.self))
        }.value
    }
}

private extension String {
    var capitalizedFirst: String { prefix(1).uppercased() + dropFirst() }
}
