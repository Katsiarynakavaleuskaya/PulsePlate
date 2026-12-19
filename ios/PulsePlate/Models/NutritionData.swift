import Foundation
import HealthKit
import Combine
import os

// MARK: - Nutrition Models
struct NutritionData: Codable {
  let date: String
  let segments: [NutritionSegmentData]
  let totalProgress: Double
  let dailyGoals: DailyGoals
}

struct NutritionSegmentData: Codable {
  let name: String
  let currentValue: Double
  let targetValue: Double
  let percentage: Double
  let color: String
  let icon: String
}

struct DailyGoals: Codable {
  let vegetables: Double
  let protein: Double
  let carbs: Double
  let fats: Double
}

// MARK: - API Service
private let plateLogger = Logger(
  subsystem: Bundle.main.bundleIdentifier ?? "com.pulseplate.ios",
  category: "plate"
)

enum PlateIssuePrimaryAction: Equatable, Sendable {
  case none
  case retry
  case openProfile
  case openProSetup
}

enum PlateLoadIssue: Equatable, Sendable {
  case missingProKey
  case missingProfile
  case unauthorized
  case forbidden
  case validation(message: String)
  case api(statusCode: Int, message: String)
  case transport(message: String)
  case decoding(message: String)
  case unknown(message: String)

  @MainActor
  private static func l(_ key: String) -> String {
    LocalizationManager.shared.localized(key)
  }

  @MainActor
  var title: String {
    switch self {
    case .missingProKey:
      return Self.l("plate_issue_title_missing_pro_key")
    case .missingProfile:
      return Self.l("plate_issue_title_missing_profile")
    case .unauthorized:
      return Self.l("plate_issue_title_unauthorized")
    case .forbidden:
      return Self.l("plate_issue_title_forbidden")
    case .validation:
      return Self.l("plate_issue_title_validation")
    case .api(let statusCode, _):
      return String(format: Self.l("plate_issue_title_api_format"), statusCode)
    case .transport:
      return Self.l("plate_issue_title_transport")
    case .decoding:
      return Self.l("plate_issue_title_decoding")
    case .unknown:
      return Self.l("plate_issue_title_unknown")
    }
  }

  @MainActor
  var message: String {
    switch self {
    case .missingProKey:
      return Self.l("plate_issue_message_missing_pro_key")
    case .missingProfile:
      return Self.l("plate_issue_message_missing_profile")
    case .unauthorized:
      return Self.l("plate_issue_message_unauthorized")
    case .forbidden:
      return Self.l("plate_issue_message_forbidden")
    case .validation:
      return Self.l("plate_issue_message_validation_generic")
    case .api:
      return Self.l("plate_issue_message_api_generic")
    case .transport:
      return Self.l("plate_issue_message_transport_generic")
    case .decoding:
      return Self.l("plate_issue_message_decoding_generic")
    case .unknown:
      return Self.l("plate_issue_message_unknown_generic")
    }
  }

  var primaryAction: PlateIssuePrimaryAction {
    switch self {
    case .missingProfile:
      return .openProfile
    case .missingProKey, .unauthorized, .forbidden:
      // Retry can't fix this until the key/access changes.
      return .openProSetup
    case .validation:
      return .openProfile
    case .api, .transport, .decoding, .unknown:
      return .retry
    }
  }

  func logRawIfNeeded() {
    // Important: log raw only once at mapping time (not in computed properties used by UI).
    // We also avoid logging keys/URLs; any raw payload is private+hashed.
    switch self {
    case .api(let statusCode, let raw):
      plateLogger.error(
        "Plate issue api status=\(statusCode) raw=\(raw, privacy: .private(mask: .hash))"
      )
    case .validation(let raw):
      plateLogger.error("Plate issue validation raw=\(raw, privacy: .private(mask: .hash))")
    case .transport(let raw):
      plateLogger.error("Plate issue transport raw=\(raw, privacy: .private(mask: .hash))")
    case .decoding(let raw):
      plateLogger.error("Plate issue decoding raw=\(raw, privacy: .private(mask: .hash))")
    case .unknown(let raw):
      plateLogger.error("Plate issue unknown raw=\(raw, privacy: .private(mask: .hash))")
    case .missingProKey, .missingProfile, .unauthorized, .forbidden:
      break
    }
  }
}

@MainActor
class NutritionService: ObservableObject {
  @Published var nutritionData: NutritionData?
  @Published var isLoading = false
  @Published var issue: PlateLoadIssue?

  private let healthKitManager = HealthKitManager()
  private let apiClient: APIClientProtocol
  private let profileProvider: ProfileProviding
  private let apiKeyProvider: @Sendable () -> String?
  private let dailyService: ProDailyNutritionServicing

  init(
    apiClient: APIClientProtocol? = nil,
    profileProvider: ProfileProviding? = nil,
    apiKeyProvider: @escaping @Sendable () -> String? = { AppStoreScreenshotContext.previewProKey ?? ProKeyProvider.value() },
    dailyService: ProDailyNutritionServicing? = nil
  ) {
    let resolvedAPIClient = apiClient ?? APIClient(baseURL: AppConfig.baseURL(), httpClient: HTTPClient.isolated())
    self.apiClient = resolvedAPIClient
    self.profileProvider = profileProvider ?? DefaultProfileProvider()
    self.apiKeyProvider = apiKeyProvider
    self.dailyService = dailyService ?? DefaultProDailyNutritionService(apiClient: resolvedAPIClient)
  }

  @Published private(set) var dataID: UUID?
  private var requestID = UUID()

  func fetchNutritionData(for date: Date = Date(), account: AccountProfileModel? = nil) async {
    let request = UUID()
    requestID = request
    let source = account?.dataID
    dataID = source
    isLoading = true
    issue = nil
    nutritionData = nil
    defer { if request == requestID { isLoading = false } }
    if AppStoreScreenshotContext.isEnabled {
      loadMockData()
      return
    }
    guard let apiKey = apiKeyProvider(), !apiKey.isEmpty else {
      issue = .missingProKey
      return
    }
    let currentProfile = account == nil ? profileProvider.proNutritionProfile() : account?.plateProfile
    guard let profile = currentProfile else {
      issue = .missingProfile
      return
    }
    let transport: ProDailyNutritionServicing
    if let account {
      // Use the account's verified origin and isolated HTTP client. The daily
      // service supplies only its own PRO credential, never the account bearer.
      guard let scoped = account.dailyService else {
        issue = .missingProfile
        return
      }
      transport = scoped
    } else {
      transport = dailyService
    }
    do {
      let result = try await transport.fetchDailyNutrition(
        date: date, profile: profile, lang: profileProvider.languageCode(), apiKey: apiKey
      )
      guard request == requestID, source == account?.dataID, !Task.isCancelled else { return }
      nutritionData = result
    } catch let apiError as APIError {
      guard request == requestID, source == account?.dataID, !Task.isCancelled else { return }
      let mapped: PlateLoadIssue
      switch apiError {
      case .api(let statusCode, let message):
        if statusCode == 401 {
          mapped = .unauthorized
        } else if statusCode == 403 {
          mapped = .forbidden
        } else {
          mapped = .api(statusCode: statusCode, message: message)
        }
      case .validation(let validation):
        let firstMessage = validation.detail.first?.msg ?? "Validation error"
        mapped = .validation(message: firstMessage)
      case .transport(let message):
        mapped = .transport(message: message)
      case .decodingFailed(let message):
        mapped = .decoding(message: message)
      case .emptyResponse(let statusCode):
        mapped = .api(statusCode: statusCode, message: "Empty response")
      default:
        mapped = .unknown(message: apiError.localizedDescription)
      }
      if account == nil { mapped.logRawIfNeeded() }
      issue = mapped
    } catch {
      guard request == requestID, source == account?.dataID, !Task.isCancelled else { return }
      issue = .unknown(message: "Request failed")
    }
  }

  func updateSegmentValue(_ segmentName: String, newValue: Double) async {
    // TODO: Implement API call to update segment value
    print("Updating \(segmentName) to \(newValue)")
  }
}

// MARK: - Mock Data for Development
extension NutritionService {
  func loadMockData() {
    nutritionData = NutritionData(
      date: "2025-01-27",
      segments: [
        NutritionSegmentData(
          name: NSLocalizedString("plate.segment.vegetables", comment: ""),
          currentValue: 3.2,
          targetValue: 4.0,
          percentage: 40,
          color: "green",
          icon: "leaf.fill"
        ),
        NutritionSegmentData(
          name: NSLocalizedString("plate.segment.protein", comment: ""),
          currentValue: 1.8,
          targetValue: 2.0,
          percentage: 25,
          color: "red",
          icon: "fish.fill"
        ),
        NutritionSegmentData(
          name: NSLocalizedString("plate.segment.carbs", comment: ""),
          currentValue: 1.2,
          targetValue: 1.5,
          percentage: 25,
          color: "orange",
          icon: "grain.fill"
        ),
        NutritionSegmentData(
          name: NSLocalizedString("plate.segment.fats", comment: ""),
          currentValue: 0.6,
          targetValue: 0.8,
          percentage: 10,
          color: "yellow",
          icon: "drop.fill"
        )
      ],
      totalProgress: 0.68,
      dailyGoals: DailyGoals(
        vegetables: 4.0,
        protein: 2.0,
        carbs: 1.5,
        fats: 0.8
      )
    )
  }

  func loadFromHealthKit(for date: Date = Date()) async {
    await MainActor.run {
      isLoading = true
      issue = nil
    }

    do {
      let totals = try await healthKitManager.fetchDailyTotals(for: date)
      // Process HealthKit totals and convert to NutritionData
      // This would integrate with your backend API
      _ = totals // Placeholder to silence unused variable warning for now
      await MainActor.run {
        self.loadMockData() // For now, use mock data
        self.isLoading = false
      }
    } catch {
      await MainActor.run {
        let mapped: PlateLoadIssue = .unknown(message: error.localizedDescription)
        mapped.logRawIfNeeded()
        self.issue = mapped
        self.isLoading = false
      }
    }
  }
}
