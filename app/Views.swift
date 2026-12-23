import SwiftUI

/// "253 days", coloured by how soon it is.
struct DaysLeft: View {
    let app: Snapshot.Installed, renewDays: Int
    var body: some View {
        Text(app.days < 0 ? "Expired" : app.days == 1 ? "1 day" : "\(app.days) days").monospacedDigit()
            .foregroundStyle(app.days < renewDays / 2 ? .red : app.days < renewDays ? .orange : .secondary)
            .help("Runs until \(app.end.formatted(date: .long, time: .shortened))")
    }
}

func reach(_ device: Snapshot.Device) -> String {
    if !device.monitored { return "Not monitored" }
    if device.reachable { return "Connected" }
    return device.seen.map { "Not reachable, last seen \($0.formatted(.relative(presentation: .named)))" } ?? "Not reachable yet"
}

@MainActor func lastCheck(_ model: Model) -> String {
    model.snapshot?.last_check.map { "Checked \($0.formatted(.relative(presentation: .named)))" } ?? "Not checked yet"
}

func symbol(_ device: Snapshot.Device) -> String { device.name.localizedCaseInsensitiveContains("ipad") ? "ipad" : "iphone" }

struct Notices: View {
    @ObservedObject var model: Model
    var body: some View {
        ForEach(model.warnings + (model.problem.map { [$0] } ?? []), id: \.self) {
            Label($0, systemImage: "exclamationmark.triangle.fill").foregroundStyle(.orange).fixedSize(horizontal: false, vertical: true).textSelection(.enabled)
        }
    }
}

/// Under the menu bar icon.
struct Panel: View {
    @ObservedObject var model: Model
    let open: () -> Void
    @Environment(\.dismiss) private var dismiss
    @State private var height: CGFloat = 1

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            Notices(model: model).font(.callout)
            if model.monitored.isEmpty { Text(model.activity ?? "No devices are monitored.").foregroundStyle(.secondary) }
            // A menu bar panel gives a scroll view no height of its own, so it gets that of its content.
            ScrollView { devices.onGeometryChange(for: CGFloat.self) { $0.size.height } action: { height = $0 } }
                .frame(height: min(height, 480)).scrollBounceBehavior(.basedOnSize)
            Divider()
            HStack {
                if model.activity != nil { ProgressView().controlSize(.small) }
                Text(model.activity ?? lastCheck(model)).font(.callout).foregroundStyle(.secondary).lineLimit(1)
                Spacer()
                Button("Check Now", action: model.check).disabled(model.activity != nil)
            }
            HStack {
                Button("Open Renewal") { dismiss(); open() }
                Spacer()
                Button("Quit") { NSApp.terminate(nil) }.help("Renewals go on in the background")
            }
        }
        .padding(14).frame(width: 330)
    }

    private var devices: some View {
        VStack(alignment: .leading, spacing: 12) {
            ForEach(model.monitored) { device in
                VStack(alignment: .leading, spacing: 4) {
                    Label(device.name, systemImage: symbol(device)).font(.headline)
                    if !device.reachable { Text(reach(device)).font(.caption).foregroundStyle(.secondary) }
                    if device.apps.isEmpty { Text("No monitored apps").foregroundStyle(.secondary) }
                    ForEach(device.apps) { app in
                        HStack { Text(app.name).lineLimit(1); Spacer(); DaysLeft(app: app, renewDays: model.snapshot?.renew_days ?? 30) }.font(.callout)
                    }
                }
            }
        }
    }
}

struct MainView: View {
    @ObservedObject var model: Model
    @State private var asked: (app: Snapshot.Installed, device: Snapshot.Device)?

    var body: some View {
        VStack(spacing: 0) {
            Form {
                if !model.warnings.isEmpty || model.problem != nil { Section { Notices(model: model) } }
                ForEach(model.snapshot?.devices ?? []) { device in section(device) }
                if model.snapshot?.devices.isEmpty ?? true { Section { Text("Connect an iPhone or iPad to this Mac and pair it in Xcode.").foregroundStyle(.secondary) } }
                library
                Section("Settings") {
                    Toggle("Open Renewal at login", isOn: Binding { model.atLogin } set: { model.setLogin($0) })
                    LabeledContent("Background job", value: model.job ? "Checks every 6 hours" : "Not running")
                    LabeledContent("Signing certificate", value: model.snapshot?.certificate_end.map { "Until \($0.formatted(date: .long, time: .omitted))" } ?? "Not found")
                    LabeledContent("Log") { Button("Show") { NSWorkspace.shared.open(URL(fileURLWithPath: Model.log)) } }
                }
            }
            .formStyle(.grouped)
            Divider()
            HStack {
                if model.activity != nil { ProgressView().controlSize(.small) }
                Text(model.activity ?? lastCheck(model)).foregroundStyle(.secondary).lineLimit(1)
                Spacer()
                Button("Refresh", action: model.refresh)
                Button("Check Now", action: model.check).keyboardShortcut(.defaultAction).help("Renews every app that is due")
            }
            .disabled(model.activity != nil).padding()
        }
        .frame(minWidth: 520, minHeight: 420)
        .dropDestination(for: URL.self) { files, _ in model.add(files); return !files.isEmpty }
        .confirmationDialog("Renew \(asked?.app.name ?? "") now?", isPresented: Binding { asked != nil } set: { if !$0 { asked = nil } }) {
            if let asked { Button("Renew") { model.renew(asked.app, on: asked.device) } }
        } message: { Text("The copy in the library is signed and installed again. If the app is open on \(asked?.device.name ?? "the device"), it closes. Its data stays.") }
    }

    private func section(_ device: Snapshot.Device) -> some View {
        Section {
            Toggle(isOn: Binding { device.monitored } set: { model.monitor(device, $0) }) {
                Label(device.name, systemImage: symbol(device)).font(.headline)
                Text(reach(device))
            }
            .disabled(model.activity != nil)
            if device.monitored {
                if device.apps.isEmpty { Text("None of the apps in the library are on this device.").foregroundStyle(.secondary) }
                ForEach(device.apps) { app in
                    LabeledContent {
                        DaysLeft(app: app, renewDays: model.snapshot?.renew_days ?? 30)
                        Button("Renew") { asked = (app, device) }.controlSize(.small).disabled(model.activity != nil || !device.reachable || app.changed)
                            .help(app.changed ? "Add the build on the device to the library first" : "Sign and install this app again now")
                    } label: {
                        Text(app.name)
                        Text(app.changed ? "Different build from the library" : "Until \(app.end.formatted(date: .abbreviated, time: .omitted))")
                    }
                }
                if !device.others.isEmpty {
                    DisclosureGroup("\(device.others.count) more of your apps, not monitored") {
                        Text(device.others.joined(separator: ", ")).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                        Text("Add a signed build to the library to monitor one.").font(.callout).foregroundStyle(.secondary)
                    }
                }
            }
        }
    }

    private var library: some View {
        Section {
            LabeledContent {
                Button("Add App…", action: model.chooseApps).disabled(model.activity != nil)
            } label: {
                let apps = model.snapshot?.library ?? []
                Text("\(apps.count) apps, \(Int64(apps.map(\.size).reduce(0, +)).formatted(.byteCount(style: .file)))")
                Text("\(model.snapshot?.folder ?? "") on \(model.snapshot?.place ?? "this Mac")").textSelection(.enabled)
            }
        } header: { Text("Library") } footer: {
            Text("Apps in the library are monitored on every device that has them. Add each new build you install, or drop it on this window.").font(.caption).foregroundStyle(.secondary)
        }
    }
}
