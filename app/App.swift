import AppKit
import SwiftUI

@main
struct RenewalApp: App {
    @NSApplicationDelegateAdaptor(Delegate.self) private var delegate
    @ObservedObject private var model = Delegate.model

    var body: some Scene {
        MenuBarExtra {
            Panel(model: model) { delegate.show() }
        } label: {
            Image(systemName: model.warnings.isEmpty && model.problem == nil ? "arrow.triangle.2.circlepath" : "exclamationmark.arrow.triangle.2.circlepath")
                .accessibilityLabel(model.warnings.isEmpty ? "Renewal" : "Renewal needs attention")
        }
        .menuBarExtraStyle(.window)
    }
}

@MainActor
final class Delegate: NSObject, NSApplicationDelegate, NSWindowDelegate {
    static let model = Model()
    private var window: NSWindow?

    func applicationDidFinishLaunching(_: Notification) {
        let event = NSAppleEventManager.shared().currentAppleEvent
        let atLogin = event?.eventID == kAEOpenApplication && event?.paramDescriptor(forKeyword: keyAEPropData)?.enumCodeValue == keyAELaunchedAsLogInItem
        if !atLogin { show() }
    }

    func applicationShouldHandleReopen(_: NSApplication, hasVisibleWindows _: Bool) -> Bool { show(); return false }

    func show() {
        if window == nil {
            let new = NSWindow(contentViewController: NSHostingController(rootView: MainView(model: Self.model)))
            new.title = "Renewal"
            new.setContentSize(NSSize(width: 620, height: 680))
            new.isReleasedWhenClosed = false
            new.delegate = self
            new.center()
            window = new
        }
        NSApp.setActivationPolicy(.regular)          // in the Dock only while the window is open
        NSApp.activate()
        window?.makeKeyAndOrderFront(nil)
    }

    func windowWillClose(_: Notification) { NSApp.setActivationPolicy(.accessory) }
}
