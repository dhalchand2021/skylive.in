import Testing
@testable import FreefallApp

@Test func dailyTasksDemoLaunchAndQuitStayInLocalState() {
    var demo = DailyTasksDemoState()

    demo.startWorkday()
    #expect(demo.runningApps == Set(DailyTasksDemoState.apps.map(\.id)))

    demo.toggleApp("mail")
    #expect(!demo.runningApps.contains("mail"))
    #expect(demo.runningApps.contains("calendar"))

    demo.endWorkday()
    #expect(demo.runningApps.isEmpty)
    #expect(demo.completedTasks == ["review"])
}

@Test func dailyTasksDemoChecklistAndDraftAreIndependent() {
    var demo = DailyTasksDemoState()

    demo.toggleTask("reply")
    demo.saveDraft()

    #expect(demo.completedTasks == ["review", "reply"])
    #expect(demo.draftSaved)
    #expect(demo.runningApps == ["calendar", "mail"])
}
