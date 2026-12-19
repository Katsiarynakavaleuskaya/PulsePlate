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

    static func validToken(_ token: String) -> Bool {
        token.count == 43 && token.allSatisfy {
            $0.isASCII && ($0.isLetter || $0.isNumber || $0 == "-" || $0 == "_")
        }
    }

    static func verified(token: String, client: any APIClientProtocol) async throws -> Self {
        guard validToken(token) else { throw APIError.api(statusCode: 401, message: "Invalid session") }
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

    func beginLogout(in vault: AccountVault) {
        vault.markForRevocation(token)
    }
}

nonisolated struct AccountVault: Sendable {
    let readStored: @Sendable () throws -> String?
    let writeStored: @Sendable (String) throws -> Void
    let clearStored: @Sendable () throws -> Void
    let pendingCleanup: @Sendable () -> Bool
    let markCleanup: @Sendable (Bool) -> Void

    // A pending credential may only be used for the idempotent logout request.
    // Keep that distinction in the Keychain item even if preferences are reset.
    private static let revocationPrefix = "revoking:"

    static func keychain(origin: URL) -> Self {
        let storage = KeychainStore(service: "com.pulseplate.account.session.v1")
        let key = origin.absoluteString
        let marker = "account.pendingLogout." + key
        return Self(
            readStored: { try storage.getString(account: key) },
            writeStored: { try storage.setString($0, account: key) },
            clearStored: { try storage.delete(account: key) },
            pendingCleanup: { UserDefaults.standard.bool(forKey: marker) },
            markCleanup: { UserDefaults.standard.set($0, forKey: marker) }
        )
    }

    func read() throws -> String? {
        guard !pendingCleanup(), let item = try readStored() else { return nil }
        if item.hasPrefix(Self.revocationPrefix) {
            markCleanup(true)
            return nil
        }
        return item
    }

    func write(_ token: String) throws {
        guard !pendingCleanup() else { throw APIError.invalidResponse }
        try writeStored(token)
    }

    func clear() throws {
        markCleanup(true)
        try clearStored()
        markCleanup(false)
    }

    fileprivate func markForRevocation(_ token: String) {
        // Publish the block first. If the Keychain is locked, the original item
        // remains pending and the next foreground attempt can still revoke it.
        markCleanup(true)
        do {
            try writeStored(Self.revocationPrefix + token)
        } catch {
            // Keep the durable block on failure.
            return
        }
    }

    func finishLogout(client: any APIClientProtocol) async throws {
        guard pendingCleanup() else { return }
        guard let item = try readStored() else {
            markCleanup(false)
            return
        }
        let token = item.hasPrefix(Self.revocationPrefix)
            ? String(item.dropFirst(Self.revocationPrefix.count)) : item
        guard AccountSession.validToken(token) else {
            try clear()
            return
        }
        do {
            let _: String = try await client.postRaw(
                path: "/api/v1/auth/logout", body: Data(),
                headers: ["Authorization": "Bearer \(token)"]
            )
            throw APIError.invalidResponse
        } catch APIError.emptyResponse(statusCode: 204) {
            // SEC-AUTH returns 204 even if an earlier logout response was lost.
            guard pendingCleanup(), try readStored() == item else { return }
            try clear()
        }
    }
}
