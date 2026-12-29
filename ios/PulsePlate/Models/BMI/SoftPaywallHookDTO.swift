import Foundation

/// Soft paywall hook DTO.
///
/// Contract: `null` when disabled, full object when enabled (never `{enabled: false}`).
public struct SoftPaywallHookDTO: Decodable, Sendable {

    public let id: String
    public let kind: String
    public let position: String
    public let priority: Int
    public let message: SoftPaywallMessageDTO
    public let availability: SoftPaywallAvailabilityDTO
    public let target: String

    enum CodingKeys: String, CodingKey {
        case id
        case kind
        case position
        case priority
        case message
        case availability
        case target
    }
}

public struct SoftPaywallMessageDTO: Decodable, Sendable {

    /// Preserve the language tag supplied by the server, including regional variants.
    public let lang: String

    /// i18n keys
    public let titleKey: String?
    public let bodyKey: String?
    public let ctaKey: String?

    /// localized fallback text
    public let defaultTitle: String?
    public let defaultBody: String?
    public let defaultCta: String?

    enum CodingKeys: String, CodingKey {
        case lang
        case titleKey
        case bodyKey
        case ctaKey
        case defaultTitle
        case defaultBody
        case defaultCta
    }

    // The wire contract requires every string. Keep the optional presentation API for existing views.
    public init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        lang = try container.decode(String.self, forKey: .lang)
        titleKey = try container.decode(String.self, forKey: .titleKey)
        bodyKey = try container.decode(String.self, forKey: .bodyKey)
        ctaKey = try container.decode(String.self, forKey: .ctaKey)
        defaultTitle = try container.decode(String.self, forKey: .defaultTitle)
        defaultBody = try container.decode(String.self, forKey: .defaultBody)
        defaultCta = try container.decode(String.self, forKey: .defaultCta)
    }
}

public struct SoftPaywallAvailabilityDTO: Decodable, Sendable {

    public let proAvailable: Bool
    public let reasonKey: String?

    enum CodingKeys: String, CodingKey {
        case proAvailable
        case reasonKey
    }
}
