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
            vault: storage.vault, allowsPlate: true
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
        http.enqueue(.json("""
            {"operation_id":"\(pending.operationId)","accepted_revision":1,"current":\(state(3))}
            """))
        await account.confirm()
        XCTAssertEqual(account.snapshot?.revision, 3)
        XCTAssertEqual(account.plateProfile?.weightKg, 81.9)
        XCTAssertNil(account.pending)
        XCTAssertEqual(http.requests.count, 5)
        for request in http.requests.suffix(2) {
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

    func testDailyQueryKeepsDecimalValuesAndDoesNotEscapeQuestionMark() async throws {
        let http = AccountHTTPStub([.json(owner), .json(read(2)), .failure(.transport("offline"))])
        let account = try model(http)
        await account.start()
        let base = try XCTUnwrap(URL(string: "https://account.invalid"))
        let nutrition = NutritionService(
            apiClient: APIClient(baseURL: base, httpClient: http), apiKeyProvider: { "synthetic" }
        )
        await nutrition.fetchNutritionData(account: account)
        let request = try XCTUnwrap(http.requests.last)
        XCTAssertEqual(request.url?.path, "/api/v1/pro/nutrition/daily")
        XCTAssertTrue(request.url?.query?.contains("height_cm=171.125&weight_kg=81.9") == true)
        XCTAssertNil(request.value(forHTTPHeaderField: "Authorization"))
    }
}

private nonisolated final class TestSessionStore: @unchecked Sendable {
    private let lock = NSLock()
    private var token: String? = String(repeating: "t", count: 43)

    var vault: AccountVault {
        AccountVault(
            read: { self.lock.withLock { self.token } },
            write: { value in self.lock.withLock { self.token = value } },
            clear: { self.lock.withLock { self.token = nil } }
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
