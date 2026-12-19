import AuthenticationServices
import SwiftUI

struct AccountProfileForm: View {
    @Bindable var model: AccountProfileModel
    @ObservedObject private var localization = LocalizationManager.shared

    private func text(_ key: String) -> String { localization.localized(key) }

    var body: some View {
        Section(text("account.title")) {
            if model.signedIn {
                Button(text("account.logout"), role: .destructive) {
                    Task { await model.logout() }
                }
                Button(text("account.refresh")) { Task { await model.refresh() } }
                    .disabled(model.busy)
            } else if !model.loaded {
                login
            }
            if model.busy { ProgressView(text("account.loading")) }
            if let message = model.message {
                Text(text(message)).accessibilityIdentifier("account.message")
            }
        }

        if model.loaded {
            Group {
                if model.conflict {
                    Section {
                        Text(text("account.conflict"))
                        if let current = model.snapshot { summary(current.profile) }
                    } header: { Text(text("account.current")) }
                }
                if let preview = model.review, model.writesEnabled || model.confirmationUncertain {
                    review(preview)
                } else {
                    if let goal = model.snapshot?.coaching { currentGoal(goal) }
                    if model.writesEnabled {
                        fields
                        preferences
                        coaching
                        controls
                    } else {
                        Section(text("account.readOnly")) {
                            if let current = model.snapshot { summary(current.profile) }
                        }
                    }
                }
            }
            .disabled(model.busy)
        }
    }

    @ViewBuilder private var login: some View {
        if model.logoutPending {
            Button(text("account.retryLogout")) { Task { await model.restore() } }
                .disabled(model.busy)
        } else if let attempt = model.challenge {
            SignInWithAppleButton(.signIn) { request in
                request.state = attempt.state
                request.nonce = attempt.nonce
            } onCompletion: { result in
                let input: AppleExchange?
                if case let .success(authorization) = result,
                   let credential = authorization.credential as? ASAuthorizationAppleIDCredential,
                   let state = credential.state, let code = credential.authorizationCode,
                   let token = credential.identityToken,
                   let rawCode = String(data: code, encoding: .utf8),
                   let rawToken = String(data: token, encoding: .utf8) {
                    input = AppleExchange(state: state, code: rawCode, identityToken: rawToken)
                } else {
                    input = nil
                }
                Task { await model.exchange(input, attempt: attempt) }
            }
            .frame(minHeight: 44)
        } else {
            Button(text("account.login")) { Task { await model.prepareLogin() } }
                .disabled(model.busy)
            if model.message != nil {
                Button(text("account.retry")) { Task { await model.restore() } }
                    .disabled(model.busy)
            }
        }
    }

    private var fields: some View {
        Section(text(model.snapshot == nil ? "account.empty" : "pro.profile.header")) {
            Text(text("account.draft")).font(.footnote)
            Picker(text("pro.profile.sex"), selection: $model.draft.sex) {
                Text(text("common.not_set")).tag(nil as ProProfileSex?)
                ForEach(ProProfileSex.allCases) { item in
                    Text(text("sex." + item.rawValue)).tag(Optional(item))
                }
            }
            numberField("pro.profile.age_years", $model.draft.age, .numberPad)
            numberField("pro.profile.height_cm", $model.draft.height, .decimalPad)
            numberField("pro.profile.weight_kg", $model.draft.weight, .decimalPad)
            Picker(text("account.units"), selection: $model.draft.units) {
                Text(text("account.metric")).tag(AccountNutrition.Units.metric)
                Text(text("account.imperial")).tag(AccountNutrition.Units.imperial)
            }
            if model.draft.units == .imperial,
               let height = ProfileDraft.number(model.draft.height),
               let weight = ProfileDraft.number(model.draft.weight) {
                imperial(height, weight)
            }
            Picker(text("pro.profile.activity"), selection: $model.draft.activity) {
                Text(text("common.not_set")).tag(nil as ProProfileActivity?)
                ForEach(ProProfileActivity.allCases) { item in
                    Text(text("activity." + item.rawValue)).tag(Optional(item))
                }
            }
            .accessibilityIdentifier("account.activity")
            Picker(text("account.nutritionGoal"), selection: $model.draft.goal) {
                Text(text("common.not_set")).tag(nil as ProProfileGoal?)
                ForEach(ProProfileGoal.allCases) { item in
                    Text(text("goal." + item.rawValue)).tag(Optional(item))
                }
            }
            .accessibilityIdentifier("account.goal")
        }
    }

    private func numberField(_ key: String, _ value: Binding<String>, _ keyboard: UIKeyboardType) -> some View {
        VStack(alignment: .leading) {
            Text(text(key)).font(.caption)
            TextField(text(key), text: value)
                .keyboardType(keyboard)
                .accessibilityIdentifier(key)
                .frame(minHeight: 44)
        }
    }

    private func imperial(_ height: Double, _ weight: Double) -> some View {
        let inches = Measurement(value: height, unit: UnitLength.centimeters).converted(to: .inches)
        let pounds = Measurement(value: weight, unit: UnitMass.kilograms).converted(to: .pounds)
        return VStack(alignment: .leading) {
            Text(inches.formatted(.measurement(width: .abbreviated, usage: .asProvided)))
            Text(pounds.formatted(.measurement(width: .abbreviated, usage: .asProvided)))
        }
    }

    private var preferences: some View {
        Section(text("account.preferences")) {
            Toggle(text("account.specify"), isOn: Binding(
                get: { model.draft.dietFlags != nil },
                set: { model.draft.dietFlags = $0 ? [] : nil; model.draft.dietEdited = true }
            ))
            if model.draft.dietFlags != nil {
                ForEach(AccountNutrition.Diet.allCases, id: \.self) { item in
                    Toggle(text("account.diet." + item.rawValue), isOn: Binding(
                        get: { model.draft.dietFlags?.contains(item) == true },
                        set: { selected in
                            model.draft.dietEdited = true
                            model.draft.dietFlags?.removeAll { $0 == item }
                            if selected { model.draft.dietFlags?.append(item) }
                        }
                    ))
                }
            }
        }
    }

    private var coaching: some View {
        Section(text("account.coaching")) {
            Toggle(text("account.newGoal"), isOn: $model.draft.newGoal)
                .accessibilityIdentifier("account.newGoal")
                .onChange(of: model.draft.newGoal) {
                    model.draft.resume = false
                    model.draft.grant = false
                }
            if model.draft.newGoal {
                DatePicker(text("account.start"), selection: $model.draft.startsOn, displayedComponents: .date)
                DatePicker(text("account.end"), selection: $model.draft.endsBefore, displayedComponents: .date)
                Text(text("account.utc")).font(.footnote)
            } else if model.snapshot?.coaching?.status == .paused {
                Toggle(text("account.resume"), isOn: $model.draft.resume)
            }
            if model.draft.newGoal || (model.snapshot?.coaching != nil && model.snapshot?.coaching?.status != .withdrawn) {
                Text(text("account.notice")).font(.footnote)
                Toggle(text("account.grant"), isOn: $model.draft.grant)
                    .accessibilityIdentifier("account.grant")
            }
        }
        .environment(\.timeZone, .gmt)
    }

    private var controls: some View {
        Section {
            Button(text("account.review")) { Task { await model.preview() } }
                .accessibilityIdentifier("account.review")
                .disabled(model.draft.proposal(from: model.snapshot) == nil)
            Button(text("account.discard"), role: .destructive) { model.discard() }
                .accessibilityIdentifier("account.discard")
        }
    }

    private func currentGoal(_ version: AccountGoalVersion) -> some View {
        Section(text("account.coaching")) {
            Text(text("account." + version.status.rawValue))
            dates(version.goal)
            if version.status != .withdrawn {
                if version.permission != nil {
                    Button(text("account.revoke"), role: .destructive) {
                        Task { await model.restrict(.revoke) }
                    }
                } else {
                    Text(text("account.noPermission"))
                }
                if version.status == .active {
                    Button(text("account.pause")) { Task { await model.restrict(.pause) } }
                }
                Button(text("account.withdraw"), role: .destructive) {
                    Task { await model.restrict(.withdraw) }
                }
            }
        }
    }

    private func dates(_ goal: MealPlanningGoal) -> some View {
        VStack(alignment: .leading) {
            Text(text("account.meals"))
            LabeledContent(text("account.start"), value: goal.startsOn)
            LabeledContent(text("account.end"), value: goal.endsBefore)
            Text(text("account.utc")).font(.footnote)
        }
    }

    private func summary(_ profile: AccountNutrition) -> some View {
        Group {
            LabeledContent(text("pro.profile.sex"), value: text("sex." + profile.sex.rawValue))
            LabeledContent(text("pro.profile.age_years"), value: String(profile.age))
            LabeledContent(text("account.observed"), value: profile.ageObservedOn)
            LabeledContent(text("pro.profile.height_cm"), value: profile.heightCm.formatted())
            LabeledContent(text("pro.profile.weight_kg"), value: profile.weightKg.formatted())
            LabeledContent(text("account.units"), value: text("account." + profile.units.rawValue))
            if profile.units == .imperial { imperial(profile.heightCm, profile.weightKg) }
            LabeledContent(text("pro.profile.activity"), value: text("activity." + profile.activity.rawValue))
            LabeledContent(text("account.nutritionGoal"), value: text("goal." + profile.goal.rawValue))
            LabeledContent(text("account.preferences"), value: dietSummary(profile))
        }
    }

    private func dietSummary(_ profile: AccountNutrition) -> String {
        guard let flags = profile.dietFlags else { return text("common.not_set") }
        return flags.isEmpty ? text("account.none") :
            flags.map { text("account.diet." + $0.rawValue) }.joined(separator: ", ")
    }

    private func review(_ preview: AccountPreview) -> some View {
        Section(text("account.review")) {
            summary(preview.profile)
            if let goal = preview.newGoal { dates(goal) }
            if preview.resume { Text(text("account.resume")) }
            if preview.grant != nil {
                Text(text("account.notice"))
                Text(text("account.grant"))
            } else if preview.newGoal != nil {
                Text(text("account.noPermission"))
            }
            if model.confirmationUncertain {
                Text(text("account.uncertain"))
                Button(text("account.retryConfirm")) { Task { await model.confirm() } }
                    .disabled(!model.writesEnabled)
                Button(text("account.abandon"), role: .destructive) {
                    model.discard()
                    Task { await model.refresh() }
                }
            } else {
                Button(text("account.confirm")) { Task { await model.confirm() } }
                    .accessibilityIdentifier("account.confirm")
                Button(text("account.edit")) { model.edit() }
            }
        }
    }
}
