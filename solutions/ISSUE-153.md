# Upstream #153: One-click diagnostics bundle for bug reports, with secrets removed

https://github.com/walidboulanouar/freefall/issues/153 · Status: **already fixed on main**

---

**Evidence:** `app/Sources/FreefallApp/AppState+Report.swift` (`DiagnosticReport`, `diagnosticReport()`, `copyReport()`, `brainLogsForReport`) + Settings UI (`SettingsView.swift`), secrets scrubbed (`secrets:` argument). README/Settings expose the one-click report.
