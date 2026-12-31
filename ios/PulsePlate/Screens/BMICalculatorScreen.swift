import SwiftUI

struct BMICalculatorScreen: View {
    @StateObject private var vm = BMICalculatorViewModel()
    @StateObject private var paywallRouter = PaywallRouter()

    @State private var weightKg = "70"
    @State private var heightCm = "175"
    @State private var age = "30"
    @State private var gender: String? = nil
    @ObservedObject private var localization = LocalizationManager.shared
    @State private var selectedLanguage: String?
    @State private var validationKey: String?

    static func defaultResultLanguage(for appLanguage: String) -> String {
        switch appLanguage {
        case "en", "ru", "es": return appLanguage
        default: return "en"
        }
    }

    private var resultLanguage: String {
        selectedLanguage ?? Self.defaultResultLanguage(for: localization.currentLanguage)
    }

    @Environment(\.horizontalSizeClass) private var horizontalSizeClass
    @Environment(\.dynamicTypeSize) private var dynamicTypeSize

    var body: some View {
        ScrollView {
            VStack(spacing: PPDesignTokens.Spacing.medium) {
                inputRegion
                calculateAction

                if let validationKey {
                    PPCaption(localization.localized(validationKey), color: .error, strong: true)
                } else if let err = vm.error {
                    ValidationErrorsView(error: err)
                } else if let res = vm.result {
                    GroupBox(localization.localized("bmi.result.title")) {
                        VStack(alignment: .leading, spacing: PPDesignTokens.Spacing.small) {
                            Text("\(localization.localized("BMI")): \(res.bmi, specifier: "%.2f")")
                            if let category = res.category {
                                Text("\(localization.localized("bmi.result.category")): \(category)")
                            }
                            Text("\(localization.localized("bmi.result.group")): \(res.groupDisplay)")
                            Text(res.interpretation)

                            if let vis = res.visualization {
                                if let kind = vis.kind {
                                    Text("\(localization.localized("bmi.result.visualization")): \(kind)")
                                }
                                Text("\(localization.localized("bmi.result.ranges")): \(vis.ranges.count)")
                            }

                            if let hook = res.softPaywall {
                                SoftPaywallHookView(hook: hook, nextBestAction: res.nextBestAction) {
                                    paywallRouter.presentPaywall(
                                        source: .bmiSoftPaywallCTA,
                                        target: PaywallTarget.resolve(
                                            softPaywallTarget: hook.target,
                                            nextBestAction: res.nextBestAction
                                        ),
                                        nextBestAction: res.nextBestAction
                                    )
                                }
                            }
                        }
                    }
                }
            }
            .padding(PPDesignTokens.Spacing.large)
            .padding(.bottom, PPDesignTokens.Spacing.touchTargetLarge)
        }
        .navigationTitle("BMI")
        .sheet(
            isPresented: $paywallRouter.isPaywallPresented,
            onDismiss: { paywallRouter.dismissPaywall() }
        ) {
            NavigationStack {
                PaywallScreen()
            }
        }
    }

    @ViewBuilder
    private var inputRegion: some View {
        if horizontalSizeClass == .regular && !dynamicTypeSize.isAccessibilitySize {
            HStack(alignment: .top, spacing: PPDesignTokens.Spacing.large) {
                inputGroup
                    .frame(maxWidth: .infinity, alignment: .topLeading)
                movementPhoto(
                    width: BMIVisualLayout.regularPhotoWidth,
                    height: BMIVisualLayout.regularPhotoHeight
                )
            }
        } else {
            VStack(spacing: PPDesignTokens.Spacing.medium) {
                inputGroup
                HStack {
                    Spacer(minLength: 0)
                    movementPhoto(
                        width: BMIVisualLayout.compactPhotoWidth,
                        height: BMIVisualLayout.compactPhotoHeight
                    )
                    Spacer(minLength: 0)
                }
            }
        }
    }

    private var inputGroup: some View {
        GroupBox(localization.localized("bmi.input.title")) {
            VStack(alignment: .leading, spacing: PPDesignTokens.Spacing.small) {
                TextField(localization.localized("pro.profile.weight_kg"), text: $weightKg)
                    .keyboardType(.decimalPad)
                TextField(localization.localized("pro.profile.height_cm"), text: $heightCm)
                    .keyboardType(.decimalPad)
                TextField(localization.localized("pro.profile.age_years"), text: $age)
                    .keyboardType(.numberPad)

                Picker(localization.localized("pro.profile.sex"), selection: Binding(
                    get: { gender ?? "" },
                    set: { gender = $0.isEmpty ? nil : $0 }
                )) {
                    Text(localization.localized("bmi.input.unspecified")).tag("")
                    Text(localization.localized("sex.female")).tag("female")
                    Text(localization.localized("sex.male")).tag("male")
                }

                Picker(localization.localized("bmi.input.result_language"), selection: Binding(
                    get: { resultLanguage },
                    set: { selectedLanguage = $0 }
                )) {
                    Text(localization.localized("language_name_en")).tag("en")
                    Text(localization.localized("language_name_ru")).tag("ru")
                    Text(localization.localized("language_name_es")).tag("es")
                }
            }
        }
    }

    private var calculateAction: some View {
        HStack(spacing: PPDesignTokens.Spacing.medium) {
            Image(ppRequiredBundleAsset: "FitChefThinking")
                .renderingMode(.original)
                .resizable()
                .scaledToFill()
                .scaleEffect(
                    BMIVisualLayout.medallionZoom,
                    anchor: UnitPoint(
                        x: BMIVisualLayout.medallionFocalX,
                        y: BMIVisualLayout.medallionFocalY
                    )
                )
                .frame(
                    width: BMIVisualLayout.medallionSide,
                    height: BMIVisualLayout.medallionSide
                )
                .clipped()
                .clipShape(Circle())
                .overlay(
                    Circle()
                        .stroke(PPDesignTokens.ColorToken.strokeSubtle, lineWidth: 1)
                )
                .accessibilityHidden(true)

            PPButton(
                localization.localized(vm.isLoading ? "bmi.calculate.loading" : "bmi.calculate.cta"),
                variant: .primary,
                size: .lg,
                fullWidth: true,
                isLoading: vm.isLoading
            ) {
                Task { await onCalculate() }
            }
        }
    }

    private func movementPhoto(width: CGFloat, height: CGFloat) -> some View {
        Image(ppRequiredBundleAsset: "photo-activity-movement-everyday-fitness-v1.jpg")
            .resizable()
            .scaledToFill()
            .frame(width: width, height: height)
            .clipped()
            .clipShape(
                RoundedRectangle(
                    cornerRadius: PPDesignTokens.Radius.large,
                    style: .continuous
                )
            )
            .accessibilityHidden(true)
    }

    private func onCalculate() async {
        validationKey = nil

        guard
            let w = parseDouble(weightKg),
            let h = parseDouble(heightCm),
            let a = Int(age)
        else {
            validationKey = "bmi.validation.invalid_input"
            return
        }

        let req = BMICalculateRequestDTO(
            weightKg: w,
            heightCm: h,
            age: a,
            gender: gender,
            pregnant: nil,
            athlete: nil,
            waistCm: nil,
            lang: resultLanguage
        )

        await vm.calculateBMI(request: req)
    }

    @MainActor
    private static let numberFormatter: NumberFormatter = {
        let formatter = NumberFormatter()
        formatter.locale = .current
        formatter.numberStyle = .decimal
        return formatter
    }()

    /// Locale-aware parsing of decimal numbers.
    /// Handles both dot (70.5) and comma (70,5) decimal separators.
    /// This is UI normalization, not BMI logic.
    @MainActor
    private func parseDouble(_ text: String) -> Double? {
        Self.numberFormatter.number(from: text)?.doubleValue
    }
}

private enum BMIVisualLayout {
    static let compactPhotoWidth: CGFloat = 148
    static let compactPhotoHeight: CGFloat = 185
    static let regularPhotoWidth: CGFloat = 224
    static let regularPhotoHeight: CGFloat = 280
    static let medallionSide: CGFloat = 52
    static let medallionFocalX: CGFloat = 0.5
    static let medallionFocalY: CGFloat = 0.38
    static let medallionZoom: CGFloat = 1.08
}
