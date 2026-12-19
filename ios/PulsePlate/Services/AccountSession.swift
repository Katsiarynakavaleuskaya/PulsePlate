import Foundation

nonisolated struct AppleAttempt: Decodable, Sendable {
    let state: String
    let nonce: String
    let expiresAt: Int
}

nonisolated struct AppleExchange: Encodable, Sendable {
    let state: String
    let code: String
    let identityToken: String
}

nonisolated struct AccountSession: Sendable {
    let owner: String
    private let token: String
    var headers: [String: String] { ["Authorization": "Bearer \(token)"] }

    private struct Access: Decodable {
        let tokenType: String
        let accessToken: String
        let expiresAt: Int
    }

    private struct Principal: Decodable {
        let accountRef: String
        let status: String
    }

    static func verified(token: String, client: any APIClientProtocol) async throws -> Self {
        guard token.count == 43, token.allSatisfy({
            $0.isASCII && ($0.isLetter || $0.isNumber || $0 == "-" || $0 == "_")
        }) else { throw APIError.api(statusCode: 401, message: "Invalid session") }
        let principal: Principal = try await client.get(
            path: "/api/v1/account/me", headers: ["Authorization": "Bearer \(token)"]
        )
        guard principal.status == "active", !principal.accountRef.isEmpty else {
            throw APIError.invalidResponse
        }
        return Self(owner: principal.accountRef, token: token)
    }

    static func login(_ exchange: AppleExchange, client: any APIClientProtocol) async throws -> Self {
        let access: Access = try await client.post(path: "/api/v1/auth/apple/exchange", body: exchange)
        guard access.tokenType == "Bearer", Double(access.expiresAt) > Date().timeIntervalSince1970 else {
            throw APIError.invalidResponse
        }
        return try await verified(token: access.accessToken, client: client)
    }

    func save(in vault: AccountVault) throws { try vault.write(token) }

    func logout(client: any APIClientProtocol) async throws {
        do {
            let _: String = try await client.postRaw(
                path: "/api/v1/auth/logout", body: Data(), headers: headers
            )
            throw APIError.invalidResponse
        } catch APIError.emptyResponse(statusCode: 204) {
            return
        }
    }
}

nonisolated struct AccountVault: Sendable {
    let read: @Sendable () throws -> String?
    let write: @Sendable (String) throws -> Void
    let clear: @Sendable () throws -> Void

    static func keychain(origin: URL) -> Self {
        let storage = KeychainStore(service: "com.pulseplate.account.session.v1")
        let key = origin.absoluteString
        return Self(
            read: { try storage.getString(account: key) },
            write: { try storage.setString($0, account: key) },
            clear: { try storage.delete(account: key) }
        )
    }
}
