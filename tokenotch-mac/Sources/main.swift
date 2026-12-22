import AppKit

// Claude Code runs the app this way as its status line; answer and leave without starting the UI.
if CommandLine.arguments.contains("--statusline") {
    print(StatusLine.run(input: FileHandle.standardInput.readDataToEndOfFile()))
    exit(0)
}
if let i = CommandLine.arguments.firstIndex(of: "--live"), CommandLine.arguments.count > i + 1 {
    do { if CommandLine.arguments[i + 1] == "on" { try LiveSetup().turnOn() } else { try LiveSetup().turnOff() } }
    catch { print("Couldn't change Claude Code's settings: \(error)"); exit(1) }
    print("Live sync is \(LiveSetup().isOn ? "on" : "off")"); exit(0)
}

let app = NSApplication.shared
let delegate = MainActor.assumeIsolated { AppDelegate() }
app.delegate = delegate
app.setActivationPolicy(.accessory)
app.run()
