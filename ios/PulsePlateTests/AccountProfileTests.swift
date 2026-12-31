import Foundation
import XCTest
@testable import PulsePlate

@MainActor
final class AccountProfileTests: XCTestCase {
    private let owner = #"{"account_ref":"A","status":"active"}"#
    private let empty = #"{"status":"empty","state":null,"writes_enabled":true}"#
    private let profile = """
    {"age":32,"age_observed_on":"2026-10-02","sex":"female","height_cm":171.125,"weight_kg":81.9,
     "activity":"moderate","goal":"maintain","units":"metric","diet_flags":["GF"]}
    """
    private let goal = #"{"code":"meal_planning","starts_on":"2026-10-01","ends_before":"2027-01-01"}"#

    private func state(_ revision: Int, coaching: String = "null") -> String {
        #"{"revision":\#(revision),"profile":\#(profile),"coaching":\#(coaching)}"#
    }

    private func read(_ revision: Int, coaching: String = "null") -> String {
        #"{"status":"confirmed","state":\#(state(revision, coaching: coaching)),"writes_enabled":true}"#
    }

    private var preview: String {
        """
        {"base_revision":0,"profile":\(profile),"preview_ref":"proposal","prior_goal_version":null,
         "new_goal":null,"resume":false,"grant":null,"notice_version":"planning-v1",
         "expires_at":"2026-12-20T12:03:56Z"}
        """
    }

    private func model(_ http: AccountHTTPStub, storage: TestSessionStore = TestSessionStore()) throws -> AccountProfileModel {
        let base = try XCTUnwrap(URL(string: "https://account.invalid"))
        return AccountProfileModel(
            service: AccountProfileService(client: APIClient(baseURL: base, httpClient: http)),
            vault: storage.vault
        )
    }

    private func fill(_ model: AccountProfileModel) {
        model.draft.sex = .female
        model.draft.age = "32"
        model.draft.height = "171,125"
        model.draft.weight = "81,9"
        model.draft.activity = .moderate
        model.draft.goal = .maintain
    }

    private func body(_ request: URLRequest) throws -> [String: Any] {
        let data = try XCTUnwrap(request.httpBody)
        return try XCTUnwrap(JSONSerialization.jsonObject(with: data) as? [String: Any])
    }

    func testRequiresExplicitChoicesAndPreservesDecimalsAcrossUnitChanges() throws {
        var draft = ProfileDraft()
        draft.sex = .female
        draft.age = "32"
        draft.height = "171,125"
        draft.weight = "81,9"
        XCTAssertNil(draft.proposal(from: nil))
        draft.activity = .moderate
        XCTAssertNil(draft.proposal(from: nil))
        draft.goal = .maintain
        let first = try XCTUnwrap(draft.proposal(from: nil)?.profile?.values)
        draft.units = .imperial
        XCTAssertEqual(draft.proposal(from: nil)?.profile?.values.heightCm, 171.125)
        draft.units = .metric
        draft.weight = "81.9"
        XCTAssertEqual(draft.proposal(from: nil)?.profile?.values, first)
        XCTAssertEqual(first.weightKg, 81.9)
        for invalid in ["", "0", "-1", "true", "NaN", "Infinity", "81.9001", "8,1.9", "1e2"] {
            XCTAssertNil(ProfileDraft.number(invalid))
        }
        XCTAssertEqual(ProfileDraft.day(Date(timeIntervalSince1970: 86_399)), "1970-01-01")
        XCTAssertEqual(ProfileDraft.day(Date(timeIntervalSince1970: 86_400)), "1970-01-02")
    }

    func testPartialEditsOmitUnchangedFieldsAndDistinguishNullAndEmptyDiet() async throws {
        let http = AccountHTTPStub([.json(owner), .json(read(4))])
        let account = try model(http)
        await account.start()
        account.draft.units = .imperial
        for _ in 0..<3 {
            http.enqueue(.failure(.api(statusCode: 422, message: "test")))
            await account.preview()
            account.draft.dietFlags = account.draft.dietEdited ? [] : nil
            account.draft.dietEdited = true
        }
        let edits = try http.requests.suffix(3).map { try XCTUnwrap(body($0)["profile"] as? [String: Any]) }
        XCTAssertEqual(Set(edits[0].keys), ["units"])
        XCTAssertTrue(edits[1]["diet_flags"] is NSNull)
        XCTAssertEqual(edits[2]["diet_flags"] as? [String], [])
        XCTAssertEqual(account.snapshot?.revision, 4)
        XCTAssertEqual(account.message, "account.invalid")
    }

    func testLostConfirmationRetriesExactPairAndUsesLatestState() async throws {
        let http = AccountHTTPStub([.json(owner), .json(empty), .json(preview), .failure(.transport("offline"))])
        let account = try model(http)
        await account.start()
        XCTAssertNil(account.plateProfile)
        fill(account)
        await account.preview()
        XCTAssertNil(account.snapshot)
        let pending = try XCTUnwrap(account.pending)
        await account.confirm()
        XCTAssertEqual(account.message, "account.offline")
        XCTAssertNil(account.snapshot)
        XCTAssertTrue(account.confirmationUncertain)
        http.enqueue(.json(read(2)))
        await account.foreground()
        XCTAssertEqual(account.snapshot?.revision, 2)
        XCTAssertEqual(account.pending, pending)
        XCTAssertNotNil(account.review)
        XCTAssertFalse(account.conflict)
        await account.preview()
        XCTAssertEqual(http.requests.count, 5)
        http.enqueue(.json("""
            {"operation_id":"\(pending.operationId)","accepted_revision":1,"current":\(state(3))}
            """))
        await account.confirm()
        XCTAssertEqual(account.snapshot?.revision, 3)
        XCTAssertEqual(account.plateProfile?.weightKg, 81.9)
        XCTAssertNil(account.pending)
        XCTAssertFalse(account.confirmationUncertain)
        XCTAssertEqual(http.requests.count, 6)
        let attempts = http.requests.filter { $0.url?.path == "/api/v1/account/profile/confirm" }
        XCTAssertEqual(attempts.count, 2)
        for request in attempts {
            let json = try body(request)
            XCTAssertEqual(json as? [String: String], [
                "operation_id": pending.operationId, "preview_ref": "proposal"
            ])
            XCTAssertNil(request.value(forHTTPHeaderField: "X-API-Key"))
            XCTAssertNil(request.url?.query)
        }
        http.enqueue(.json(owner))
        http.enqueue(.json(read(3)))
        let secondDevice = try model(http)
        await secondDevice.start()
        XCTAssertEqual(secondDevice.snapshot?.revision, account.snapshot?.revision)
        XCTAssertEqual(secondDevice.plateProfile, account.plateProfile)
    }

    func testUncertainConfirmationCanBeAbandonedOrResolvedByConflict() async throws {
        for abandon in [true, false] {
            let http = AccountHTTPStub([
                .json(owner), .json(empty), .json(preview), .failure(.transport("offline")),
                .json(read(2)), .failure(.api(statusCode: 409, message: "expired")), .json(read(3))
            ])
            let account = try model(http)
            await account.start()
            fill(account)
            await account.preview()
            await account.confirm()
            await account.refresh()
            XCTAssertTrue(account.confirmationUncertain)
            if abandon { account.discard() }
            await account.confirm()
            XCTAssertNil(account.pending)
            XCTAssertNil(account.review)
            XCTAssertFalse(account.confirmationUncertain)
            XCTAssertEqual(account.snapshot?.revision, abandon ? 2 : 3)
            XCTAssertEqual(account.conflict, !abandon)
            XCTAssertEqual(http.requests.count, abandon ? 5 : 7)
        }
    }

    func testConflictPreservesOnlyIntentAndRequiresFreshReview() async throws {
        let changed = read(2).replacingOccurrences(of: "171.125", with: "173.5")
        let http = AccountHTTPStub([
            .json(owner), .json(read(1)), .failure(.api(statusCode: 409, message: "changed")), .json(changed)
        ])
        let account = try model(http)
        await account.start()
        account.draft.weight = "77,35"
        account.draft.newGoal = true
        account.draft.grant = true
        await account.preview()
        XCTAssertTrue(account.conflict)
        XCTAssertEqual(account.draft.weight, "77,35")
        XCTAssertEqual(account.draft.height, "173.5")
        XCTAssertFalse(account.draft.grant)
        XCTAssertEqual(account.snapshot?.revision, 2)
        XCTAssertNil(account.pending)
        await account.confirm()
        XCTAssertEqual(http.requests.count, 4)
        let input = try body(http.requests[2])
        XCTAssertEqual(input["grant"] as? String, "planning_prompts")
        XCTAssertEqual((input["new_goal"] as? [String: String])?["code"], "meal_planning")
    }

    func testInactiveDatesDoNotConflictWithAnotherDeviceRevision() async throws {
        let http = AccountHTTPStub([.json(owner), .json(read(1)), .json(read(2))])
        let account = try model(http)
        await account.start()
        account.draft.newGoal = true
        account.draft.startsOn = Date(timeIntervalSince1970: 1_800_000_000)
        account.draft.endsBefore = account.draft.startsOn.addingTimeInterval(86_400)
        XCTAssertTrue(account.hasDraft)
        account.draft.newGoal = false
        XCTAssertFalse(account.hasDraft)

        await account.refresh()
        XCTAssertEqual(account.snapshot?.revision, 2)
        XCTAssertFalse(account.conflict)
        XCTAssertFalse(account.hasDraft)
        account.draft.grant = true
        XCTAssertTrue(account.hasDraft)
        account.draft.grant = false
        account.draft.weight = "77,35"
        XCTAssertTrue(account.hasDraft)
    }

    func testPauseRebaseLeavesNoDraftWhenOnlyPermissionWasEdited() async throws {
        let active = #"{"version_ref":"goal1","goal":\#(goal),"status":"active","permission":null}"#
        let paused = active.replacingOccurrences(of: "active", with: "paused")
        let http = AccountHTTPStub([
            .json(owner), .json(read(4, coaching: active)), .json(state(5, coaching: paused)),
            .json(read(6, coaching: paused))
        ])
        let account = try model(http)
        await account.start()
        account.draft.startsOn = Date(timeIntervalSince1970: 1_800_000_000)
        account.draft.grant = true
        await account.restrict(.pause)
        XCTAssertEqual(account.snapshot?.revision, 5)
        XCTAssertFalse(account.draft.grant)
        XCTAssertFalse(account.hasDraft)
        await account.refresh()
        XCTAssertEqual(account.snapshot?.revision, 6)
        XCTAssertFalse(account.conflict)
    }

    func testRepeatedPauseRebasesDraftOntoNewerProfileWithoutSavingEdits() async throws {
        let active = #"{"version_ref":"goal1","goal":\#(goal),"status":"active","permission":null}"#
        let paused = active.replacingOccurrences(of: "active", with: "paused")
        let newer = state(6, coaching: paused).replacingOccurrences(of: "171.125", with: "173.5")
        let http = AccountHTTPStub([
            .json(owner), .json(read(4, coaching: active)), .json(newer),
            .failure(.api(statusCode: 422, message: "invalid"))
        ])
        let account = try model(http)
        await account.start()
        account.draft.weight = "77,35"
        account.draft.grant = true
        await account.restrict(.pause)
        XCTAssertEqual(account.message, "account.restricted")
        XCTAssertEqual(account.draft.weight, "77,35")
        XCTAssertEqual(account.draft.height, "173.5")
        XCTAssertEqual(account.plateProfile?.weightKg, 81.9)
        XCTAssertFalse(account.draft.grant)
        XCTAssertTrue(account.conflict)
        await account.preview()
        let request = try body(try XCTUnwrap(http.requests.last))
        XCTAssertEqual(request["base_revision"] as? Int, 6)
        XCTAssertEqual(request["profile"] as? [String: Double], ["weight_kg": 77.35])
        XCTAssertNil(request["grant"])
    }

    func testPermissionRevocationIndependentOfWriteAvailability() async throws {
        let permission = #"{"permission_ref":"permission","notice_version":"planning-v1","purpose":"planning_prompts"}"#
        let version = #"{"version_ref":"goal1","goal":\#(goal),"status":"active","permission":\#(permission)}"#
        let initial = read(6, coaching: version).replacingOccurrences(of: "true", with: "false")
        let updated = state(7, coaching: version.replacingOccurrences(of: permission, with: "null"))
        let http = AccountHTTPStub([.json(owner), .json(initial), .json(updated)])
        let account = try model(http)
        await account.start()
        XCTAssertFalse(account.writesEnabled)
        await account.restrict(.revoke)
        let command = try body(try XCTUnwrap(http.requests.last))
        XCTAssertEqual(command["permission_ref"] as? String, "permission")
        XCTAssertEqual(command["goal_version_ref"] as? String, "goal1")
        XCTAssertEqual(command["base_revision"] as? Int, 6)
        XCTAssertEqual(command["action"] as? String, "revoke_permission")
        XCTAssertEqual(account.snapshot?.coaching?.status, .active)
        XCTAssertNil(account.snapshot?.coaching?.permission)
    }

    func testAuthenticationConsumesChallengeOnceAndClearsOffline() async throws {
        let challenge = #"{"state":"login","nonce":"nonce","expires_at":4102444800}"#
        let token = String(repeating: "z", count: 43)
        let access = #"{"access_token":"\#(token)","token_type":"Bearer","expires_at":4102444800}"#
        let http = AccountHTTPStub([
            .json(challenge), .json(challenge), .json(access), .json(owner), .json(read(2)),
            .failure(.transport("offline"))
        ])
        let storage = TestSessionStore()
        let account = try model(http, storage: storage)
        await account.prepareLogin()
        let attempt = try XCTUnwrap(account.challenge)
        await account.exchange(AppleExchange(state: "other", code: "test", identityToken: "test"), attempt: attempt)
        XCTAssertNil(account.challenge)
        XCTAssertEqual(http.requests.count, 1)
        await account.prepareLogin()
        let valid = try XCTUnwrap(account.challenge)
        let input = AppleExchange(state: valid.state, code: "test", identityToken: "test")
        await account.exchange(input, attempt: valid)
        await account.exchange(input, attempt: valid)
        XCTAssertTrue(account.signedIn)
        XCTAssertTrue(try storage.vault.read() == token)
        XCTAssertEqual(http.requests.map(\.url?.path), [
            "/api/v1/auth/apple/start", "/api/v1/auth/apple/start", "/api/v1/auth/apple/exchange",
            "/api/v1/account/me", "/api/v1/account/profile"
        ])
        XCTAssertTrue(http.requests.prefix(3).allSatisfy { $0.value(forHTTPHeaderField: "Authorization") == nil })
        XCTAssertNotNil(http.requests[3].value(forHTTPHeaderField: "Authorization"))
        await account.logout()
        XCTAssertNil(try storage.vault.read())
        XCTAssertNil(account.plateProfile)
        XCTAssertFalse(account.signedIn)
        XCTAssertEqual(account.message, "account.logoutOffline")
        XCTAssertEqual(http.requests.last?.url?.path, "/api/v1/auth/logout")
    }

    func testFailedLogoutOnlyRetriesRevocationAcrossRestartAndKeychainFailures() async throws {
        let http = AccountHTTPStub([
            .json(owner), .json(read(1)), .failure(.transport("offline")),
            .failure(.transport("offline")), .failure(.emptyResponse(statusCode: 204)),
            .failure(.emptyResponse(statusCode: 204))
        ])
        let storage = TestSessionStore()
        let account = try model(http, storage: storage)
        await account.start()
        storage.setLocked(true)
        await account.logout()
        XCTAssertFalse(account.signedIn)
        XCTAssertTrue(account.logoutPending)
        XCTAssertNil(try storage.vault.read())
        let restarted = try model(http, storage: storage)
        await restarted.start()
        XCTAssertTrue(restarted.logoutPending)
        await restarted.foreground()
        XCTAssertTrue(restarted.logoutPending)
        XCTAssertEqual(restarted.message, "account.storageError")
        storage.setLocked(false)
        await restarted.foreground()
        XCTAssertFalse(restarted.logoutPending)
        XCTAssertFalse(restarted.signedIn)
        XCTAssertNil(try storage.vault.read())
        XCTAssertEqual(http.requests.count, 6)
        for request in http.requests.dropFirst(2) {
            XCTAssertEqual(request.url?.path, "/api/v1/auth/logout")
            XCTAssertTrue(request.value(forHTTPHeaderField: "Authorization") != nil)
        }
    }

    func testPendingKeychainItemCannotRestoreAfterMarkerReset() async throws {
        let http = AccountHTTPStub([
            .json(owner), .json(read(1)), .failure(.transport("offline")),
            .failure(.emptyResponse(statusCode: 204))
        ])
        let storage = TestSessionStore()
        let account = try model(http, storage: storage)
        await account.start()
        await account.logout()
        storage.vault.markCleanup(false)
        let restarted = try model(http, storage: storage)
        await restarted.start()
        XCTAssertFalse(restarted.signedIn)
        XCTAssertFalse(restarted.logoutPending)
        XCTAssertEqual(http.requests.last?.url?.path, "/api/v1/auth/logout")
        XCTAssertEqual(http.requests.count, 4)
    }

    func testLateReadAndExpiredResponseCannotCrossSessionEvenForSameOwner() async throws {
        for nextOwner in ["A", "B"] {
            let gate = AccountGate()
            let http = AccountHTTPStub([
                .json(owner), .json(read(1)), .wait(gate),
                .failure(.emptyResponse(statusCode: 204)),
                .json(owner.replacingOccurrences(of: "A", with: nextOwner)), .json(read(8))
            ])
            let store = TestSessionStore()
            let account = try model(http, storage: store)
            await account.start()
            account.draft.age = "55"
            let delayed = Task { await account.refresh() }
            await gate.waitUntilStarted()
            await account.logout()
            try store.vault.write(String(repeating: "t", count: 43))
            await account.restore()
            await gate.complete(nextOwner == "A" ? .failure(.api(statusCode: 401, message: "expired")) : .json(read(2)))
            await delayed.value
            XCTAssertEqual(account.snapshot?.revision, 8)
            XCTAssertEqual(account.draft.age, "32")
            XCTAssertNil(account.message)
            XCTAssertTrue(account.signedIn)
        }
    }

    #if DEBUG
    func testDebugAccountOriginRequiresExplicitTrustedHTTPS() throws {
        let loopback = try XCTUnwrap(URL(string: "http://127.0.0.1:8000"))
        let trusted = try XCTUnwrap(URL(string: "https://staging.invalid"))
        let canonical = "https://pulseplate.app"
        XCTAssertEqual(AccountProfileModel.trustedOrigin(canonical, appBase: loopback)?.absoluteString, canonical)
        XCTAssertEqual(AccountProfileModel.trustedOrigin(trusted.absoluteString, appBase: trusted), trusted)
        XCTAssertNil(AccountProfileModel.trustedOrigin(canonical, appBase: trusted))
        XCTAssertNil(AccountProfileModel.trustedOrigin(nil, appBase: loopback))
        for invalid in [loopback.absoluteString, trusted.absoluteString, canonical + ".invalid",
                        canonical + "@bad.invalid", canonical + "/api", canonical + "?a=b"] {
            XCTAssertNil(AccountProfileModel.trustedOrigin(invalid, appBase: loopback))
        }
    }
    #endif

    func testIsolatedValidationUsesOpenProfileWithoutReflectingPrivateInputs() async throws {
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [PrivateValidationStub.self]
        let session = URLSession(configuration: config)
        defer { session.invalidateAndCancel() }
        let base = try XCTUnwrap(URL(string: "https://test.invalid"))
        let http = HTTPClient(session: session, privateTransport: true)
        let accountHTTP = AccountHTTPStub([.json(owner), .json(read(2))])
        let loadedAccount = try model(accountHTTP)
        await loadedAccount.start()
        let provider = ConfirmedTestProfile(profile: try XCTUnwrap(loadedAccount.plateProfile))
        let nutrition = NutritionService(
            apiClient: APIClient(baseURL: base, httpClient: http),
            profileProvider: provider, apiKeyProvider: { "synthetic" }
        )
        await nutrition.fetchNutritionData()
        XCTAssertEqual(nutrition.issue?.primaryAction, .openProfile)
        XCTAssertEqual(nutrition.issue, .validation(message: "Invalid input"))
    }

    func testDailyQueryKeepsDecimalValuesAndDoesNotEscapeQuestionMark() async throws {
        let http = AccountHTTPStub([.json(owner), .json(read(2)), .failure(.transport("offline"))])
        let account = try model(http)
        await account.start()
        let base = try XCTUnwrap(URL(string: "http://127.0.0.1:8000"))
        let local = AccountHTTPStub([])
        let nutrition = NutritionService(
            apiClient: APIClient(baseURL: base, httpClient: local), apiKeyProvider: { "synthetic" }
        )
        await nutrition.fetchNutritionData(account: account)
        XCTAssertTrue(local.requests.isEmpty)
        let request = try XCTUnwrap(http.requests.last)
        XCTAssertEqual(request.url?.host, "account.invalid")
        XCTAssertEqual(request.value(forHTTPHeaderField: "X-API-Key"), "synthetic")
        XCTAssertEqual(request.url?.path, "/api/v1/pro/nutrition/daily")
        XCTAssertTrue(request.url?.query?.contains("height_cm=171.125&weight_kg=81.9") == true)
        XCTAssertNil(request.value(forHTTPHeaderField: "Authorization"))
    }
}

// The lock protects every read and write of token, locked and pending.
private nonisolated final class TestSessionStore: @unchecked Sendable {
    private let lock = NSLock()
    private var token: String? = String(repeating: "t", count: 43)

    private var locked = false
    private var pending = false

    func setLocked(_ value: Bool) { lock.withLock { locked = value } }

    var vault: AccountVault {
        AccountVault(
            readStored: { self.lock.withLock { self.token } },
            writeStored: { value in try self.lock.withLock {
                if self.locked { throw TestVaultError.locked }
                self.token = value
            } },
            clearStored: { try self.lock.withLock {
                if self.locked { throw TestVaultError.locked }
                self.token = nil
            } },
            pendingCleanup: { self.lock.withLock { self.pending } },
            markCleanup: { value in self.lock.withLock { self.pending = value } }
        )
    }
}

private nonisolated enum AccountReply: Sendable {
    case json(String)
    case failure(APIError)
    case wait(AccountGate)
}

private actor AccountGate {
    private var pending: CheckedContinuation<AccountReply, Never>?
    private var waiter: CheckedContinuation<Void, Never>?

    func suspend() async -> AccountReply {
        await withCheckedContinuation {
            pending = $0
            waiter?.resume()
        }
    }

    func waitUntilStarted() async {
        guard pending == nil else { return }
        await withCheckedContinuation { waiter = $0 }
    }

    func complete(_ result: AccountReply) {
        pending?.resume(returning: result)
        pending = nil
    }
}

// The lock protects queue and recorded, and is released before awaiting a reply.
private nonisolated final class AccountHTTPStub: HTTPClientProtocol, @unchecked Sendable {
    private let lock = NSLock()
    private var queue: [AccountReply]
    private var recorded: [URLRequest] = []

    init(_ replies: [AccountReply]) { queue = replies }
    var requests: [URLRequest] { lock.withLock { recorded } }
    func enqueue(_ reply: AccountReply) { lock.withLock { queue.append(reply) } }

    func send<T: Decodable>(_ request: URLRequest, responseType: T.Type) async throws -> T {
        var reply = lock.withLock {
            recorded.append(request)
            return queue.isEmpty ? AccountReply.failure(.invalidResponse) : queue.removeFirst()
        }
        if case .wait(let gate) = reply { reply = await gate.suspend() }
        switch reply {
        case .failure(let error): throw error
        case .wait: throw APIError.invalidResponse
        case .json(let value):
            let decoder = JSONDecoder()
            decoder.keyDecodingStrategy = .convertFromSnakeCase
            return try decoder.decode(T.self, from: Data(value.utf8))
        }
    }
}

private enum TestVaultError: Error { case locked }

private nonisolated struct ConfirmedTestProfile: ProfileProviding {
    let profile: ProNutritionProfile
    func proNutritionProfile() -> ProNutritionProfile? { profile }
    func languageCode() -> String { "en" }
}

private final class PrivateValidationStub: URLProtocol {
    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func startLoading() {
        guard let url = request.url,
              let response = HTTPURLResponse(url: url, statusCode: 422, httpVersion: nil, headerFields: nil)
        else {
            client?.urlProtocol(self, didFailWithError: URLError(.badURL))
            return
        }
        let payload = #"{"detail":[{"type":"bad","loc":["private"],"msg":"private user value"}]}"#
        client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: Data(payload.utf8))
        client?.urlProtocolDidFinishLoading(self)
    }
    override func stopLoading() {}
}
