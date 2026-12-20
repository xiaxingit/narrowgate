import Cocoa
import Foundation

final class NotificationDelegate: NSObject, NSUserNotificationCenterDelegate {
    let openPath: String

    init(openPath: String) {
        self.openPath = openPath
    }

    func userNotificationCenter(_ center: NSUserNotificationCenter, shouldPresent notification: NSUserNotification) -> Bool {
        return true
    }

    func userNotificationCenter(_ center: NSUserNotificationCenter, didActivate notification: NSUserNotification) {
        openDetail()
    }

    func openDetail() {
        guard !openPath.isEmpty else {
            NSApp.terminate(nil)
            return
        }
        NSWorkspace.shared.open(URL(fileURLWithPath: openPath))
        NSApp.terminate(nil)
    }
}

struct Arguments {
    var shouldNotify = false
    var title = "THS Monitor"
    var subtitle = "THS Monitor"
    var message = ""
    var sound = "Glass"
    var openPath = ""

    init(_ args: [String]) {
        var index = 0
        while index < args.count {
            let key = args[index]
            let value = index + 1 < args.count ? args[index + 1] : ""
            switch key {
            case "--notify":
                shouldNotify = true
                index += 1
                continue
            case "--title":
                title = value
            case "--subtitle":
                subtitle = value
            case "--message":
                message = value
            case "--sound":
                sound = value
            case "--open":
                openPath = value
            default:
                break
            }
            index += key.hasPrefix("--") ? 2 : 1
        }
    }
}

let parsed = Arguments(Array(CommandLine.arguments.dropFirst()))
guard parsed.shouldNotify else {
    exit(0)
}

let app = NSApplication.shared
app.setActivationPolicy(.accessory)

let delegate = NotificationDelegate(openPath: parsed.openPath)
let center = NSUserNotificationCenter.default
center.delegate = delegate

let notification = NSUserNotification()
notification.title = parsed.title
notification.subtitle = parsed.subtitle
notification.informativeText = parsed.message
notification.soundName = parsed.sound
notification.hasActionButton = true
notification.actionButtonTitle = "显示"
notification.otherButtonTitle = "关闭"
notification.userInfo = ["openPath": parsed.openPath]

center.deliver(notification)

Timer.scheduledTimer(withTimeInterval: 300, repeats: false) { _ in
    NSApp.terminate(nil)
}

app.run()
