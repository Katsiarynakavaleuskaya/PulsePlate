import Foundation
import Observation

struct ProfileDraft: Equatable {
    var age = ""
    var sex: ProProfileSex?
    var height = ""
    var weight = ""
    var activity: ProProfileActivity?
    var goal: ProProfileGoal?
    var units = AccountNutrition.Units.metric
    var dietFlags: [AccountNutrition.Diet]?
    var dietEdited = false
    var newGoal = false
    var startsOn = Date()
    var endsBefore = Date()
    var resume = false
    var grant = false

    init(_ profile: AccountNutrition? = nil) {
        guard let profile else { return }
        age = String(profile.age)
        sex = profile.sex
        height = String(profile.heightCm)
        weight = String(profile.weightKg)
        activity = profile.activity
        goal = profile.goal
        units = profile.units
        dietFlags = profile.dietFlags
    }

    // Keep only deliberate edits across a conflicting revision. An untouched
    // field on this device must never overwrite a newer edit on another device.
    mutating func rebase(from old: ProfileDraft, onto latest: ProfileDraft) {
        if age == old.age { age = latest.age }
        if height == old.height { height = latest.height }
        if weight == old.weight { weight = latest.weight }
        if sex == old.sex { sex = latest.sex }
        if activity == old.activity { activity = latest.activity }
        if goal == old.goal { goal = latest.goal }
        if units == old.units { units = latest.units }
        if !dietEdited { dietFlags = latest.dietFlags }
        grant = false
        resume = false
    }

    // Canonical input never round-trips through the rounded display conversion.
    static func number(_ text: String) -> Double? {
        let normalized = text.trimmingCharacters(in: .whitespacesAndNewlines)
            .replacingOccurrences(of: ",", with: ".")
        guard normalized.range(of: #"^[0-9]+(?:\.[0-9]{1,3})?$"#, options: .regularExpression) != nil,
              let value = Double(normalized), value.isFinite, value > 0 else { return nil }
        return value
    }

    static func day(_ date: Date) -> String {
        date.ISO8601Format(.iso8601.year().month().day())
    }

    func proposal(from snapshot: AccountSnapshot?, today: Date = Date()) -> AccountProposal? {
        guard let age = Int(age), age > 0, let sex, let activity, let goal,
              let height = Self.number(height), let weight = Self.number(weight) else { return nil }
        let original = snapshot?.profile
        let date = original.flatMap { $0.age == age ? $0.ageObservedOn : nil } ?? Self.day(today)
        let profile = AccountNutrition(
            age: age, ageObservedOn: date, sex: sex, heightCm: height, weightKg: weight,
            activity: activity, goal: goal, units: units, dietFlags: dietFlags
        )
        let changed = profile != original || dietEdited
        guard changed || newGoal || resume || grant else { return nil }
        return AccountProposal(
            baseRevision: snapshot?.revision ?? 0,
            profile: changed ? AccountEdit(values: profile, original: original, dietEdited: dietEdited) : nil,
            newGoal: newGoal ? MealPlanningGoal(
                code: .meals, startsOn: Self.day(startsOn), endsBefore: Self.day(endsBefore)
            ) : nil,
            resume: resume,
            grant: grant ? .prompts : nil
        )
    }
}

@MainActor @Observable
final class AccountProfileModel {
    #if DEBUG
    static func trustedOrigin(_ raw: String?, appBase: URL) -> URL? {
        // The Debug plist normally points to loopback. Only explicit opt-in to
        // the canonical HTTPS origin may replace it for account requests.
        let allowed: String
        if appBase.absoluteString == "http://127.0.0.1:8000" {
            allowed = "https://pulseplate.app"
        } else {
            allowed = appBase.absoluteString
        }
        guard let raw, raw == allowed,
              let url = AppConfig.validateReleaseBaseURL(raw),
              url.user == nil, url.password == nil, url.query == nil, url.fragment == nil,
              url.path.isEmpty || url.path == "/" else { return nil }
        return url
    }
    #endif

    static func live() -> AccountProfileModel? {
        #if DEBUG
        let process = ProcessInfo.processInfo
        guard !AppStoreScreenshotContext.isEnabled,
              process.environment["XCODE_RUNNING_FOR_PREVIEWS"] != "1" else { return nil }
        if process.arguments.contains("-account-profile-ui-test") {
            // A disconnected draft, without credentials, networking or keychain access.
            let draft = AccountProfileModel(service: nil, vault: nil)
            draft.loaded = true
            draft.writesEnabled = true
            return draft
        }
        guard process.environment["FEATURE_ACCOUNT_PROFILE"] == "1",
              let configured = Bundle.main.object(forInfoDictionaryKey: "BASE_URL") as? String,
              let appBase = URL(string: configured),
              let url = trustedOrigin(process.environment["ACCOUNT_BASE_URL"], appBase: appBase)
        else { return nil }
        let client = APIClient(baseURL: url, httpClient: HTTPClient.isolated())
        return AccountProfileModel(
            service: AccountProfileService(client: client), vault: .keychain(origin: url)
        )
        #else
        return nil
        #endif
    }

    private let service: AccountProfileService?
    private let vault: AccountVault?
    private var session: AccountSession?
    private var started = false
    private(set) var generation = UUID()
    private(set) var dataID = UUID()
    private(set) var busy = false
    private(set) var loaded = false
    private(set) var writesEnabled = false
    private(set) var snapshot: AccountSnapshot?
    private(set) var review: AccountPreview?
    private(set) var pending: AccountConfirm?
    private(set) var confirmationUncertain = false
    private(set) var challenge: AppleAttempt?
    private(set) var message: String?
    private(set) var conflict = false
    private var baseline = ProfileDraft()
    var draft = ProfileDraft()
    var signedIn: Bool { session != nil }
    var hasDraft: Bool {
        // A disabled goal sends no dates. Keep the pickers' values for a later toggle.
        var candidate = draft
        if !candidate.newGoal {
            candidate.startsOn = baseline.startsOn
            candidate.endsBefore = baseline.endsBefore
        }
        return candidate != baseline
    }
    var plateProfile: ProNutritionProfile? { loaded ? snapshot?.profile.plate : nil }

    var isUITest: Bool { service == nil }
    var logoutPending: Bool { vault?.pendingCleanup() == true }
    var dailyService: ProDailyNutritionServicing? {
        guard loaded, signedIn, let service else { return nil }
        return DefaultProDailyNutritionService(apiClient: service.client)
    }

    init(service: AccountProfileService?, vault: AccountVault?) {
        self.service = service
        self.vault = vault
        draft = baseline
    }

    func start() async {
        guard !started else { return }
        started = true
        await restore()
    }

    func restore() async {
        guard !busy, session == nil, let service, let vault else { return }
        let epoch = generation
        busy = true
        defer { if generation == epoch { busy = false } }
        do {
            guard let token = try vault.read() else {
                if vault.pendingCleanup() {
                    await finishLogout(vault, service, epoch: epoch)
                }
                return
            }
            let verified = try await AccountSession.verified(token: token, client: service.client)
            guard generation == epoch else { return }
            await enter(verified)
        } catch {
            guard generation == epoch else { return }
            report(error)
        }
    }

    func prepareLogin() async {
        guard !busy, session == nil, let service, let vault else { return }
        if vault.pendingCleanup() {
            await restore()
            guard !busy, session == nil, !vault.pendingCleanup() else { return }
        }
        challenge = nil
        message = nil
        busy = true
        let epoch = generation
        defer { if generation == epoch { busy = false } }
        do {
            let attempt: AppleAttempt = try await service.client.postRaw(
                path: "/api/v1/auth/apple/start", body: Data()
            )
            guard generation == epoch else { return }
            challenge = attempt
        } catch {
            guard generation == epoch else { return }
            message = "account.loginError"
        }
    }

    func exchange(_ result: AppleExchange?, attempt: AppleAttempt) async {
        guard !busy, let service, let vault, session == nil,
              attempt.state == challenge?.state else { return }
        challenge = nil
        guard let result, result.state == attempt.state,
              Double(attempt.expiresAt) > Date().timeIntervalSince1970 else {
            message = "account.loginError"
            return
        }
        busy = true
        let epoch = generation
        defer { if generation == epoch { busy = false } }
        do {
            let verified = try await AccountSession.login(result, client: service.client)
            guard epoch == generation else { return }
            try verified.save(in: vault)
            await enter(verified)
        } catch {
            guard epoch == generation else { return }
            message = "account.loginError"
        }
    }

    private func enter(_ verified: AccountSession) async {
        reset()
        session = verified
        await refresh()
    }

    private func reset() {
        generation = UUID()
        dataID = UUID()
        session = nil
        busy = false
        loaded = false
        writesEnabled = false
        snapshot = nil
        message = nil
        challenge = nil
        discard()
    }

    func logout() async {
        guard let session, let vault, let service else { return }
        session.beginLogout(in: vault)
        reset()
        let epoch = generation
        busy = true
        defer { if generation == epoch { busy = false } }
        await finishLogout(vault, service, epoch: epoch)
    }

    private func finishLogout(
        _ vault: AccountVault, _ service: AccountProfileService, epoch: UUID
    ) async {
        do {
            try await vault.finishLogout(client: service.client)
            guard epoch == generation else { return }
            message = nil
        } catch {
            guard epoch == generation else { return }
            message = error is APIError ? "account.logoutOffline" : "account.storageError"
        }
    }

    func discard() {
        baseline = ProfileDraft(snapshot?.profile)
        draft = baseline
        conflict = false
        edit()
    }

    func edit() {
        review = nil
        pending = nil
        confirmationUncertain = false
        message = nil
    }

    func foreground() async {
        if signedIn {
            await refresh()
        } else if vault?.pendingCleanup() == true {
            await restore()
        }
    }

    func refresh() async {
        guard !busy, let session, let service else { return }
        let epoch = generation
        busy = true
        defer { if epoch == generation { busy = false } }
        await reload(session, service, epoch: epoch)
    }

    private func reload(_ session: AccountSession, _ service: AccountProfileService, epoch: UUID) async {
        let prior = snapshot?.revision
        loaded = false
        dataID = UUID()
        do {
            let current = try await service.read(session)
            guard epoch == generation else { return }
            snapshot = current.state
            writesEnabled = current.writesEnabled
            loaded = true
            dataID = UUID()
            if confirmationUncertain {
                // A fresh read does not establish whether this operation committed.
                // Only the original pair can fetch its receipt without duplicating it.
                message = nil
            } else if conflict || ((hasDraft || review != nil) && prior != snapshot?.revision) {
                rebaseDraft()
                conflict = true
            } else if !hasDraft && review == nil {
                discard()
            } else {
                message = nil
            }
        } catch {
            guard epoch == generation else { return }
            report(error)
        }
    }

    func preview() async {
        guard writesEnabled, pending == nil, let proposal = draft.proposal(from: snapshot) else { return }
        await perform { service, session, epoch in
            let result = try await service.preview(proposal, session)
            guard epoch == self.generation else { return }
            guard result.baseRevision == proposal.baseRevision,
                  result.priorGoalVersion == self.snapshot?.coaching?.versionRef,
                  result.grant == proposal.grant,
                  result.newGoal == proposal.newGoal, result.resume == proposal.resume,
                  result.grant == nil || result.noticeVersion == "planning-v1" else {
                throw APIError.invalidResponse
            }
            self.conflict = false
            self.review = result
            self.pending = AccountConfirm(previewRef: result.previewRef, operationId: UUID().uuidString)
        }
    }

    func confirm() async {
        guard writesEnabled, let pending, let review else { return }
        await perform { service, session, epoch in
            self.confirmationUncertain = true
            let receipt = try await service.confirm(pending, session)
            guard epoch == self.generation else { return }
            guard receipt.operationId == pending.operationId,
                  receipt.acceptedRevision > review.baseRevision,
                  receipt.current.revision >= receipt.acceptedRevision else { throw APIError.invalidResponse }
            self.snapshot = receipt.current
            self.dataID = UUID()
            self.discard()
            self.message = "account.saved"
        }
    }

    func restrict(_ action: AccountRestriction.Action) async {
        guard !confirmationUncertain, let snapshot, let goal = snapshot.coaching else { return }
        let input = AccountRestriction(
            baseRevision: snapshot.revision, action: action, goalVersionRef: goal.versionRef,
            permissionRef: action == .revoke ? goal.permission?.permissionRef : nil
        )
        await perform { service, session, epoch in
            let current = try await service.restrict(input, session)
            guard epoch == self.generation else { return }
            self.snapshot = current
            self.dataID = UUID()
            if self.hasDraft {
                self.rebaseDraft()
                self.conflict = self.conflict || current.profile != snapshot.profile
            } else {
                self.discard()
            }
            self.message = "account.restricted"
        }
    }

    private func perform(
        _ operation: (AccountProfileService, AccountSession, UUID) async throws -> Void
    ) async {
        guard loaded, !busy, let session, let service else { return }
        let epoch = generation
        message = nil
        busy = true
        defer { if epoch == generation { busy = false } }
        do { try await operation(service, session, epoch) } catch {
            guard epoch == generation else { return }
            if case APIError.api(409, _) = error {
                edit()
                conflict = true
                await reload(session, service, epoch: epoch)
            } else {
                report(error)
            }
        }
    }

    private func rebaseDraft() {
        edit()
        let latest = ProfileDraft(snapshot?.profile)
        draft.rebase(from: baseline, onto: latest)
        baseline = latest
    }

    private func report(_ error: Error) {
        switch error {
        case APIError.api(401, _), APIError.api(403, _):
            reset()
            message = "account.expired"
            do { try vault?.clear() } catch { message = "account.storageError" }
        case APIError.transport:
            message = "account.offline"
        case APIError.api(422, _), APIError.validation:
            message = "account.invalid"
        default:
            message = "account.error"
        }
    }
}
