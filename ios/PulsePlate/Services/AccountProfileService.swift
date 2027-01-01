import Foundation

nonisolated struct AccountNutrition: Codable, Equatable, Sendable {
    let age: Int
    let ageObservedOn: String
    let sex: ProProfileSex
    let heightCm: Double
    let weightKg: Double
    let activity: ProProfileActivity
    let goal: ProProfileGoal
    let units: Units
    let dietFlags: [Diet]?

    enum Units: String, Codable, Sendable { case metric, imperial }
    enum Diet: String, Codable, CaseIterable, Sendable {
        case vegetarian = "VEG", glutenFree = "GF", dairyFree = "DAIRY_FREE"
        case budget = "LOW_COST", highProtein = "HIGH_PROTEIN", lowCarb = "LOW_CARB"
        case mediterranean = "MEDITERRANEAN", vegan = "VEGAN", keto = "KETO", paleo = "PALEO"
    }

    var plate: ProNutritionProfile {
        ProNutritionProfile(sex: sex, age: age, heightCm: heightCm, weightKg: weightKg,
                            activity: activity, goal: goal)
    }
}

nonisolated struct MealPlanningGoal: Codable, Equatable, Sendable {
    enum Code: String, Codable, Sendable { case meals = "meal_planning" }
    let code: Code
    let startsOn: String
    let endsBefore: String
}

nonisolated enum AccountPurpose: String, Codable, Sendable {
    case prompts = "planning_prompts"
}

nonisolated struct AccountGoalVersion: Decodable, Sendable {
    enum Status: String, Decodable, Sendable { case active, paused, withdrawn }
    struct Permission: Decodable, Sendable {
        let permissionRef: String
        let noticeVersion: String
        let purpose: AccountPurpose
    }

    let versionRef: String
    let goal: MealPlanningGoal
    let status: Status
    let permission: Permission?
}

nonisolated struct AccountSnapshot: Decodable, Sendable {
    let revision: Int
    let profile: AccountNutrition
    let coaching: AccountGoalVersion?
}

nonisolated struct AccountRead: Decodable, Sendable {
    enum Status: String, Decodable, Sendable { case empty, confirmed }
    let status: Status
    let state: AccountSnapshot?
    let writesEnabled: Bool
}

// The server merges omitted fields. A null dietary preference and an explicit
// empty selection are distinct user choices.
nonisolated struct AccountEdit: Encodable, Sendable {
    let values: AccountNutrition
    let original: AccountNutrition?
    let dietEdited: Bool

    enum CodingKeys: String, CodingKey {
        case age, ageObservedOn, sex, heightCm, weightKg, activity, goal, units, dietFlags
    }

    func encode(to encoder: Encoder) throws {
        var fields = encoder.container(keyedBy: CodingKeys.self)
        if original?.age != values.age {
            try fields.encode(values.age, forKey: .age)
            try fields.encode(values.ageObservedOn, forKey: .ageObservedOn)
        }
        if original?.sex != values.sex { try fields.encode(values.sex, forKey: .sex) }
        if original?.heightCm != values.heightCm { try fields.encode(values.heightCm, forKey: .heightCm) }
        if original?.weightKg != values.weightKg { try fields.encode(values.weightKg, forKey: .weightKg) }
        if original?.activity != values.activity { try fields.encode(values.activity, forKey: .activity) }
        if original?.goal != values.goal { try fields.encode(values.goal, forKey: .goal) }
        if original?.units != values.units { try fields.encode(values.units, forKey: .units) }
        if dietEdited { try fields.encode(values.dietFlags, forKey: .dietFlags) }
    }
}

nonisolated struct AccountProposal: Encodable, Sendable {
    let baseRevision: Int
    let profile: AccountEdit?
    let newGoal: MealPlanningGoal?
    let resume: Bool
    let grant: AccountPurpose?
}

nonisolated struct AccountPreview: Decodable, Sendable {
    let previewRef: String
    let expiresAt: String
    let baseRevision: Int
    let priorGoalVersion: String?
    let profile: AccountNutrition
    let newGoal: MealPlanningGoal?
    let resume: Bool
    let grant: AccountPurpose?
    let noticeVersion: String
}

nonisolated struct AccountConfirm: Encodable, Equatable, Sendable {
    let previewRef: String
    let operationId: String
}

nonisolated struct AccountReceipt: Decodable, Sendable {
    let operationId: String
    let acceptedRevision: Int
    let current: AccountSnapshot
}

nonisolated struct AccountRestriction: Encodable, Sendable {
    enum Action: String, Encodable, Sendable {
        case pause, withdraw, revoke = "revoke_permission"
    }
    let baseRevision: Int
    let action: Action
    let goalVersionRef: String
    let permissionRef: String?
}

nonisolated struct AccountProfileService: Sendable {
    let client: any APIClientProtocol
    private let path = "/api/v1/account/profile"

    func read(_ session: AccountSession) async throws -> AccountRead {
        let result: AccountRead = try await client.get(path: path, headers: session.headers)
        guard (result.status == .empty) == (result.state == nil) else { throw APIError.invalidResponse }
        return result
    }

    func preview(_ input: AccountProposal, _ session: AccountSession) async throws -> AccountPreview {
        try await client.post(path: path + "/preview", body: input, headers: session.headers)
    }

    func confirm(_ input: AccountConfirm, _ session: AccountSession) async throws -> AccountReceipt {
        try await client.post(path: path + "/confirm", body: input, headers: session.headers)
    }

    func restrict(_ input: AccountRestriction, _ session: AccountSession) async throws -> AccountSnapshot {
        try await client.post(path: path + "/restrict", body: input, headers: session.headers)
    }
}
