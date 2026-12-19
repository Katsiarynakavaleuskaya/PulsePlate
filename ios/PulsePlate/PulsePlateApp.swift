import SwiftUI

@main
struct PulsePlateApp: App {
    @Environment(\.scenePhase) private var scenePhase
    @State private var account = AccountProfileModel.live()
    @StateObject private var subscriptionManager = SubscriptionManager()

    init() {
        AppStoreScreenshotContext.bootstrapIfNeeded()
    }

    var body: some Scene {
        WindowGroup {
            rootView
                .environmentObject(subscriptionManager)
                .environment(account)
                .task { await account?.start() }
                .task {
                    guard AppStoreScreenshotContext.isEnabled == false else {
                        return
                    }
                    guard account?.isUITest != true else { return }
                    await subscriptionManager.bootstrap()
                }
                .onChange(of: scenePhase) { _, newPhase in
                    guard newPhase == .active else {
                        return
                    }
                    Task {
                        guard AppStoreScreenshotContext.isEnabled == false else {
                            return
                        }
                        guard account?.isUITest != true else { return }
                        await account?.foreground()
                        await subscriptionManager.refreshEntitlement(trigger: .foreground)
                    }
                }
        }
    }

    @ViewBuilder
    private var rootView: some View {
        if let scenarioView = AppStoreScreenshotContext.scenarioView() {
            scenarioView
        } else {
            if account?.isUITest == true {
                ProfileView()
            } else {
                WelcomeGateView()
            }
        }
    }
}
