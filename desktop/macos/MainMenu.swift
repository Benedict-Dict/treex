import AppKit
import WebKit

struct MenuState {
    var english = true
    var commands = Set<String>()
    var currentView = ""
    var sidebarVisible = true
    var detailsVisible = false
    var firstScan = true
}

extension AppDelegate: NSMenuItemValidation {
    func local(_ ru: String, _ en: String) -> String { menuState.english ? en : ru }

    func updateWindow(_ state: [String: Any]) {
        menuState.commands = Set(state["enabled"] as? [String] ?? [])
        menuState.currentView = state["view"] as? String ?? ""
        menuState.sidebarVisible = state["expanded"] as? Bool ?? true
        menuState.detailsVisible = state["details"] as? Bool ?? false
        menuState.firstScan = state["first"] as? Bool ?? true
        if let rect = state["canvas"] as? [Double], rect.count == 4 {
            window?.canvas = NSRect(x: rect[0], y: rect[1], width: rect[2], height: rect[3])
        } else {
            window?.canvas = .zero
        }
        let useEnglish = state["language"] as? String == "en"
        if useEnglish != menuState.english {
            menuState.english = useEnglish
            NSApp.mainMenu = menu()
        }
    }

    @objc private func performCommand(_ sender: NSMenuItem) {
        guard let command = sender.representedObject as? String, menuState.commands.contains(command),
              let browser = window?.contentView as? WKWebView else { return }
        browser.callAsyncJavaScript("window.treexCommand?.(command)", arguments: ["command": command],
                                    in: nil, in: .page, completionHandler: nil)
    }

    func validateMenuItem(_ item: NSMenuItem) -> Bool {
        guard let command = item.representedObject as? String else { return true }
        switch command {
        case "sidebar":
            item.title = menuState.sidebarVisible ? local("Свернуть боковую панель", "Collapse Sidebar")
                                        : local("Развернуть боковую панель", "Expand Sidebar")
        case "details":
            item.title = menuState.detailsVisible ? local("Скрыть сведения", "Hide Details") : local("Показать сведения", "Show Details")
        case "scan":
            item.title = menuState.firstScan ? local("Начать сканирование", "Start Scan") : local("Сканировать заново", "Scan Again")
        default:
            item.state = command == menuState.currentView ? .on : .off
        }
        return !quitting && menuState.commands.contains(command)
    }

    func menu() -> NSMenu {
        let main = NSMenu()
        func section(_ title: String) -> NSMenu {
            let item = main.addItem(withTitle: title, action: nil, keyEquivalent: "")
            let submenu = NSMenu(title: title)
            item.submenu = submenu
            return submenu
        }
        func add(_ menu: NSMenu, _ command: String, _ title: String, _ key: String = "",
                 _ modifiers: NSEvent.ModifierFlags = .command) {
            let item = menu.addItem(withTitle: title, action: #selector(performCommand(_:)), keyEquivalent: key)
            item.target = self
            item.representedObject = command
            item.keyEquivalentModifierMask = modifiers
        }

        let app = section("Treex")
        app.addItem(withTitle: local("О программе Treex", "About Treex"),
                    action: #selector(NSApplication.orderFrontStandardAboutPanel(_:)), keyEquivalent: "")
        app.addItem(.separator())
        add(app, "settings", local("Настройки…", "Settings…"), ",")
        app.addItem(.separator())
        app.addItem(withTitle: local("Скрыть Treex", "Hide Treex"), action: #selector(NSApplication.hide(_:)), keyEquivalent: "h")
        app.addItem(withTitle: local("Скрыть остальные", "Hide Others"), action: #selector(NSApplication.hideOtherApplications(_:)),
                    keyEquivalent: "h").keyEquivalentModifierMask = [.command, .option]
        app.addItem(withTitle: local("Показать все", "Show All"), action: #selector(NSApplication.unhideAllApplications(_:)), keyEquivalent: "")
        app.addItem(.separator())
        app.addItem(withTitle: local("Завершить Treex", "Quit Treex"), action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")

        let file = section(local("Файл", "File"))
        add(file, "scan", local("Начать сканирование", "Start Scan"))
        add(file, "cancel", local("Отменить сканирование", "Cancel Scan"), ".")
        file.addItem(.separator())
        file.addItem(withTitle: local("Закрыть окно", "Close Window"), action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")

        let edit = section(local("Правка", "Edit"))
        edit.addItem(withTitle: local("Отменить", "Undo"), action: Selector(("undo:")), keyEquivalent: "z")
        edit.addItem(withTitle: local("Повторить", "Redo"), action: Selector(("redo:")), keyEquivalent: "z")
            .keyEquivalentModifierMask = [.command, .shift]
        edit.addItem(.separator())
        edit.addItem(withTitle: local("Вырезать", "Cut"), action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        edit.addItem(withTitle: local("Скопировать", "Copy"), action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        edit.addItem(withTitle: local("Вставить", "Paste"), action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        edit.addItem(withTitle: local("Выбрать всё", "Select All"), action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        edit.addItem(.separator())
        add(edit, "find", local("Найти…", "Find…"), "f")
        add(edit, "summary", local("Скопировать сводку", "Copy Summary"), "c", [.command, .shift])

        let view = section(local("Вид", "View"))
        add(view, "sidebar", local("Боковая панель", "Sidebar"), "s", [.command, .option])
        add(view, "details", local("Сведения", "Details"), "i")
        view.addItem(.separator())
        add(view, "zoomIn", local("Увеличить", "Zoom In"), "=")
        add(view, "zoomOut", local("Уменьшить", "Zoom Out"), "-")
        add(view, "fit", local("Вписать дерево в окно", "Fit Tree to Window"), "0")
        view.addItem(.separator())
        view.addItem(withTitle: local("Перейти в полноэкранный режим", "Enter Full Screen"),
                     action: #selector(NSWindow.toggleFullScreen(_:)), keyEquivalent: "f")
            .keyEquivalentModifierMask = [.command, .control]

        let go = section(local("Переход", "Go"))
        add(go, "back", local("Назад", "Back"), "[")
        add(go, "parent", local("В родительскую папку", "Enclosing Folder"), String(UnicodeScalar(NSUpArrowFunctionKey)!))
        go.addItem(.separator())
        add(go, "overview", local("Обзор", "Overview"), "1")
        add(go, "tree", local("Дерево", "Tree"), "2")
        add(go, "apps", local("Приложения", "Applications"), "3")
        add(go, "history", local("Изменения", "Changes"), "4")
        add(go, "review", local("Сохранённое", "Saved"), "5")
        add(go, "generated", local("Данные проектов", "Project Data"), "6")

        let windows = section(local("Окно", "Window"))
        windows.addItem(withTitle: local("Свернуть", "Minimize"), action: #selector(NSWindow.performMiniaturize(_:)), keyEquivalent: "m")
        windows.addItem(withTitle: local("Масштабировать", "Zoom"), action: #selector(NSWindow.performZoom(_:)), keyEquivalent: "")
        NSApp.windowsMenu = windows
        return main
    }
}
