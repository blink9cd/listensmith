// Listensmith Monitor's executable. Excluded from coverage as a real-host seam, so it holds
// no logic a test could reach: it makes the process a menu-bar-only app and runs it.
import AppKit
import MonitorLive

// No Dock icon and no app menu, even when run outside its bundle (whose Info.plist says
// the same with LSUIElement).
NSApplication.shared.setActivationPolicy(.accessory)
MonitorApp.main()
