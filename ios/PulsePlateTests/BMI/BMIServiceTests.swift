import XCTest
import Foundation
@testable import PulsePlate


final class BMIServiceTests: XCTestCase {
    // Test double stores mutable state; safe in tests (single-threaded usage).
    private final class FakeAPIClient: APIClientProtocol, @unchecked Sendable {
        var lastPath: String?
        var lastBody: Any?
        var nextResponseData: Data?
        var nextError: Error?

        func postRaw<Response: Decodable>(
            path: String,
            body: Data,
            headers: [String: String]
        ) async throws -> Response {
            throw APIError.api(statusCode: 500, message: "FakeAPIClient.postRaw not implemented")
        }

        func post<Response: Decodable, Body: Encodable>(
            path: String,
            body: Body,
            headers: [String: String]
        ) async throws -> Response {
            lastPath = path
            lastBody = body

            if let nextError {
                throw nextError
            }
            guard let data = nextResponseData else {
                throw APIError.api(statusCode: 500, message: "FakeAPIClient response not set")
            }
            let decoder = JSONDecoder()
            // Keep this service double aligned with the production HTTPClient strategy.
            decoder.keyDecodingStrategy = .convertFromSnakeCase
            return try decoder.decode(Response.self, from: data)
        }

        func get<Response: Decodable>(
            path: String,
            headers: [String: String]
        ) async throws -> Response {
            throw APIError.api(statusCode: 500, message: "FakeAPIClient.get not implemented")
        }
    }

    func test_serviceReturnsSuccess() async throws {
        let apiClient = FakeAPIClient()
        apiClient.nextResponseData = BMIFixtures.successJSON()
        let service = BMIService(apiClient: apiClient)

        let request = BMICalculateRequestDTO(weightKg: 70, heightCm: 175, age: 30, lang: "en")
        let response = try await service.calculateBMI(request: request)

        XCTAssertEqual(apiClient.lastPath, "/api/v1/bmi/calculate")
        XCTAssertEqual(response.bmi, 22.86, accuracy: 0.0001)
        XCTAssertEqual(response.group, "general")
        XCTAssertEqual(response.groupDisplay, "General")
    }

    func test_serviceHandles422Validation() async throws {
        let apiClient = FakeAPIClient()
        let validation = try JSONDecoder().decode(ValidationErrorResponse.self, from: BMIFixtures.validation422JSON())
        apiClient.nextError = APIError.validation(validation)
        let service = BMIService(apiClient: apiClient)

        let request = BMICalculateRequestDTO(weightKg: -1, heightCm: 175, age: 30)

        do {
            _ = try await service.calculateBMI(request: request)
            XCTFail("Expected APIError.validation")
        } catch let error as APIError {
            switch error {
            case .validation(let response):
                XCTAssertFalse(response.detail.isEmpty)
                XCTAssertTrue(response.detail.first?.msg.contains("greater than 0") ?? false)
            default:
                XCTFail("Expected validation error, got: \(error)")
            }
        }
    }

    func test_serviceHandles400DomainError() async throws {
        let apiClient = FakeAPIClient()
        apiClient.nextError = APIError.api(statusCode: 400, message: "Bad request")
        let service = BMIService(apiClient: apiClient)

        let request = BMICalculateRequestDTO(weightKg: 70, heightCm: 175, age: 30)

        do {
            _ = try await service.calculateBMI(request: request)
            XCTFail("Expected APIError.api(400)")
        } catch let error as APIError {
            switch error {
            case .api(let statusCode, _):
                XCTAssertEqual(statusCode, 400)
            default:
                XCTFail("Expected http error, got: \(error)")
            }
        }
    }

    func test_serviceWrapsTransportError() async throws {
        let (service, session, host) = try makeHTTPService(
            data: Data(), transportError: .notConnectedToInternet
        )
        defer {
            session.invalidateAndCancel()
            BMIResponseURLProtocol.remove(host: host)
        }
        let request = BMICalculateRequestDTO(weightKg: 70, heightCm: 175, age: 30)
        do {
            _ = try await service.calculateBMI(request: request)
            XCTFail("Expected APIError.transport")
        } catch let error as APIError {
            guard case .transport(let message) = error else {
                return XCTFail("Expected transport error, got: \(error)")
            }
            XCTAssertTrue(message.contains("\(URLError.notConnectedToInternet.rawValue)"))
        }
    }

    func test_serviceMapsRequestEncodingError() async throws {
        let apiClient = FakeAPIClient()
        apiClient.nextError = APIError.encodingFailed("Encode failed")
        let service = BMIService(apiClient: apiClient)

        let request = BMICalculateRequestDTO(weightKg: Double.nan, heightCm: 175, age: 30)

        do {
            _ = try await service.calculateBMI(request: request)
            XCTFail("Expected APIError.encodingFailed")
        } catch let error as APIError {
            switch error {
            case .encodingFailed(let message):
                XCTAssertFalse(message.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
            default:
                XCTFail("Expected encoding error, got: \(error)")
            }
        }
    }

    func test_actualHTTPClientDecodesCompleteGraphAndPreservesRequest() async throws {
        let (service, session, host) = try makeHTTPService(data: BMIDecoderRegressionPayload.data())
        defer {
            session.invalidateAndCancel()
            BMIResponseURLProtocol.remove(host: host)
        }
        let request = BMICalculateRequestDTO(weightKg: 70, heightCm: 175, age: 30, lang: "en")
        let dto = try await service.calculateBMI(request: request)
        try BMIDecoderRegressionPayload.assertFullGraph(dto)
        let captured = try XCTUnwrap(BMIResponseURLProtocol.capturedRequest(host: host))
        XCTAssertEqual(captured.url?.host, host)
        XCTAssertEqual(captured.url?.path, "/api/v1/bmi/calculate")
        XCTAssertEqual(captured.httpMethod, "POST")
        XCTAssertEqual(captured.value(forHTTPHeaderField: "Content-Type"), "application/json")
        XCTAssertEqual(captured.value(forHTTPHeaderField: "Accept"), "application/json")
        XCTAssertNil(captured.value(forHTTPHeaderField: "Authorization"))
        XCTAssertNil(captured.value(forHTTPHeaderField: "X-API-Key"))
        let body = try XCTUnwrap(captured.httpBody)
        let object = try XCTUnwrap(JSONSerialization.jsonObject(with: body) as? [String: Any])
        XCTAssertEqual(Set(object.keys), Set(["weight_kg", "height_cm", "age", "lang"]))
        XCTAssertEqual(object["weight_kg"] as? Double, 70)
        XCTAssertEqual(object["height_cm"] as? Double, 175)
        XCTAssertEqual(object["age"] as? Int, 30)
        XCTAssertEqual(object["lang"] as? String, "en")
    }

    func test_actualHTTPClientPreservesLocalizedCategoryAndIndependentRatios() async throws {
        let data = try BMIDecoderRegressionPayload.data(changes: [
            ("category", "Нормальный вес"),
            ("soft_paywall.message.lang", "en-US"),
            ("wht_ratio", 0.47),
            ("waist_risk.wht_ratio", 0.51),
        ])
        let (service, session, host) = try makeHTTPService(data: data)
        defer {
            session.invalidateAndCancel()
            BMIResponseURLProtocol.remove(host: host)
        }
        let request = BMICalculateRequestDTO(weightKg: 70, heightCm: 175, age: 30, lang: "ru")
        let dto = try await service.calculateBMI(request: request)
        XCTAssertEqual(dto.category, "Нормальный вес")
        XCTAssertEqual(dto.softPaywall?.message.lang, "en-US")
        XCTAssertEqual(dto.whtRatio, 0.47)
        XCTAssertEqual(dto.waistRisk?.whtRatio, 0.51)
    }

    func test_actualHTTPClientRejectsWrongRequiredField() async throws {
        try await assertHTTPDecodingFailure(at: "group_display")
        try await assertHTTPDecodingFailure(at: "soft_paywall.message.lang")
        try await assertHTTPDecodingFailure(at: "soft_paywall.message.default_cta")
    }

    func test_actualHTTPClientRejectsMalformedOptionalReasonKey() async throws {
        try await assertHTTPDecodingFailure(at: "soft_paywall.availability.reason_key")
    }

    private func assertHTTPDecodingFailure(at wirePath: String) async throws {
        // Change one value in the successful production-path fixture.
        let data = try BMIDecoderRegressionPayload.data(changes: [(wirePath, 7)])
        let (service, session, host) = try makeHTTPService(data: data)
        defer {
            session.invalidateAndCancel()
            BMIResponseURLProtocol.remove(host: host)
        }
        do {
            _ = try await service.calculateBMI(
                request: BMICalculateRequestDTO(weightKg: 70, heightCm: 175, age: 30)
            )
            XCTFail("Expected APIError.decodingFailed")
        } catch let error as APIError {
            guard case .decodingFailed(let message) = error else {
                return XCTFail("Expected decoding failure, got: \(error)")
            }
            XCTAssertFalse(message.isEmpty)
        }
    }

    private func makeHTTPService(data: Data, transportError: URLError.Code? = nil) throws
        -> (BMIService, URLSession, String) {
        let host = "bmi-\(UUID().uuidString.lowercased()).invalid"
        let baseURL = try XCTUnwrap(URL(string: "https://\(host)"))
        BMIResponseURLProtocol.configure(host: host, data: data, transportError: transportError)
        let configuration = URLSessionConfiguration.ephemeral
        configuration.protocolClasses = [BMIResponseURLProtocol.self]
        configuration.httpCookieStorage = nil
        configuration.urlCredentialStorage = nil
        configuration.urlCache = nil
        let session = URLSession(configuration: configuration)
        let api = APIClient(baseURL: baseURL, httpClient: HTTPClient(session: session))
        return (BMIService(apiClient: api), session, host)
    }
}

// Test-only URLProtocol state is locked and keyed by a unique per-test host.
// Each test removes only its entry; no global registration or shared-session mutation.
private final class BMIResponseURLProtocol: URLProtocol, @unchecked Sendable {
    private struct Entry {
        let data: Data
        let transportError: URLError.Code?
        var request: URLRequest?
    }
    private static let lock = NSLock()
    nonisolated(unsafe) private static var entries: [String: Entry] = [:]

    static func configure(host: String, data: Data, transportError: URLError.Code?) {
        withLock { entries[host] = Entry(data: data, transportError: transportError) }
    }

    static func remove(host: String) {
        withLock { _ = entries.removeValue(forKey: host) }
    }

    static func capturedRequest(host: String) -> URLRequest? {
        withLock { entries[host]?.request }
    }

    override static func canInit(with request: URLRequest) -> Bool { true }
    override static func canonicalRequest(for request: URLRequest) -> URLRequest { request }

    override func startLoading() {
        guard let host = request.url?.host else {
            client?.urlProtocol(self, didFailWithError: URLError(.badURL))
            return
        }
        let entry: Entry? = Self.withLock {
            guard var entry = Self.entries[host] else { return nil }
            var captured = request
            if captured.httpBody == nil { captured.httpBody = Self.readBodyStream(request.httpBodyStream) }
            entry.request = captured
            Self.entries[host] = entry
            return entry
        }
        guard let entry else {
            client?.urlProtocol(self, didFailWithError: URLError(.resourceUnavailable))
            return
        }
        if let code = entry.transportError {
            client?.urlProtocol(self, didFailWithError: URLError(code))
            return
        }
        guard let url = request.url, let response = HTTPURLResponse(
            url: url, statusCode: 200, httpVersion: nil,
            headerFields: ["Content-Type": "application/json"]
        ) else {
            client?.urlProtocol(self, didFailWithError: URLError(.badServerResponse))
            return
        }
        client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: entry.data)
        client?.urlProtocolDidFinishLoading(self)
    }

    override func stopLoading() {}

    private static func withLock<T>(_ operation: () -> T) -> T {
        lock.lock()
        defer { lock.unlock() }
        return operation()
    }

    private static func readBodyStream(_ stream: InputStream?) -> Data? {
        guard let stream else { return nil }
        stream.open()
        defer { stream.close() }
        var data = Data()
        var buffer = [UInt8](repeating: 0, count: 1_024)
        while true {
            let count = stream.read(&buffer, maxLength: buffer.count)
            if count < 0 { return nil }
            if count == 0 { return data }
            data.append(buffer, count: count)
        }
    }
}
