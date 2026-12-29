import XCTest
import Foundation
@testable import PulsePlate

final class BMIResponseDecodingTests: XCTestCase {
    func test_decodesSuccess() throws {
        let dto = try makeDecoder().decode(BMICalculateResponseDTO.self, from: BMIFixtures.successJSON())
        XCTAssertEqual(dto.bmi, 22.86, accuracy: 0.0001)
        XCTAssertEqual(dto.category, "normal")
        XCTAssertEqual(dto.group, "general")
        XCTAssertEqual(dto.groupDisplay, "General")
        XCTAssertNotNil(dto.visualization)
        XCTAssertEqual(dto.visualization?.kind, "bmi_scale_v1")
        XCTAssertEqual(dto.nextBestAction?.type, "unlock_targets")
        XCTAssertEqual(dto.nextBestAction?.recommendedSurface, "pro_targets")
        XCTAssertEqual(dto.nextBestAction?.recommendedTier, "PRO")
        XCTAssertEqual(dto.nextBestAction?.triggerReason, "post_bmi")
        XCTAssertEqual(dto.nextBestAction?.whyNow, "post_bmi_baseline_body_metrics")
    }

    func test_decodesPregnantNullables() throws {
        let dto = try makeDecoder().decode(BMICalculateResponseDTO.self, from: BMIFixtures.pregnantJSON())
        XCTAssertNil(dto.category)
        XCTAssertNil(dto.visualization)
        XCTAssertNil(dto.nextBestAction)
    }

    func test_decodesVisualizationWithOmittedKind() throws {
        var payload = try XCTUnwrap(
            JSONSerialization.jsonObject(with: BMIFixtures.successJSON()) as? [String: Any]
        )
        var visualization = try XCTUnwrap(payload["visualization"] as? [String: Any])
        visualization.removeValue(forKey: "kind")
        payload["visualization"] = visualization

        let data = try JSONSerialization.data(withJSONObject: payload)
        let dto = try makeDecoder().decode(BMICalculateResponseDTO.self, from: data)

        XCTAssertNotNil(dto.visualization)
        XCTAssertNil(dto.visualization?.kind)
        XCTAssertEqual(dto.visualization?.ranges.count, 4)
    }

    private func makeDecoder() -> JSONDecoder {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return decoder
    }

    func test_productionStrategyPreservesCompleteDeclaredGraph() throws {
        let dto = try makeDecoder().decode(
            BMICalculateResponseDTO.self, from: BMIDecoderRegressionPayload.data()
        )
        try BMIDecoderRegressionPayload.assertFullGraph(dto)
    }

    func test_requiredFieldsRejectMissingNullAndWrongType() throws {
        // A complete baseline must decode before any single-field negative control.
        _ = try makeDecoder().decode(
            BMICalculateResponseDTO.self, from: BMIDecoderRegressionPayload.data()
        )
        let fields: [(String, String, Any)] = [
            ("bmi", "bmi", "wrong"),
            ("group", "group", 7),
            ("group_display", "groupDisplay", 7),
            ("interpretation", "interpretation", 7),
            ("notes", "notes", "wrong"),
            ("age_band", "ageBand", 7),
            ("waist_risk.risk_level", "waistRisk.riskLevel", 7),
            ("waist_risk.notes", "waistRisk.notes", "wrong"),
            ("interpretation_v1.goal_direction", "interpretationV1.goalDirection", 7),
            ("interpretation_v1.risk_flags", "interpretationV1.riskFlags", "wrong"),
            ("interpretation_v1.priority_notes", "interpretationV1.priorityNotes", "wrong"),
            ("interpretation_v1.disclaimers", "interpretationV1.disclaimers", "wrong"),
            ("interpretation_v1.target_range.min", "interpretationV1.targetRange", "wrong"),
            ("interpretation_v1.target_range.max", "interpretationV1.targetRange", "wrong"),
            ("soft_paywall.id", "softPaywall.id", 7),
            ("soft_paywall.kind", "softPaywall.kind", 7),
            ("soft_paywall.position", "softPaywall.position", 7),
            ("soft_paywall.priority", "softPaywall.priority", "wrong"),
            ("soft_paywall.message", "softPaywall.message", "wrong"),
            ("soft_paywall.availability", "softPaywall.availability", "wrong"),
            ("soft_paywall.target", "softPaywall.target", 7),
            ("soft_paywall.availability.pro_available", "softPaywall.availability.proAvailable", "wrong"),
            ("next_best_action.type", "nextBestAction.type", 7),
            ("next_best_action.recommended_surface", "nextBestAction.recommendedSurface", 7),
            ("next_best_action.recommended_tier", "nextBestAction.recommendedTier", 7),
            ("next_best_action.trigger_reason", "nextBestAction.triggerReason", 7),
            ("next_best_action.why_now", "nextBestAction.whyNow", 7),
            ("visualization.ranges", "visualization.ranges", "wrong")
        ]
        for (wirePath, failurePath, wrongValue) in fields {
            let invalidValues: [Any?] = [nil, NSNull(), wrongValue]
            for value in invalidValues {
                let data = try BMIDecoderRegressionPayload.data(changes: [(wirePath, value)])
                assertRejected(data, at: failurePath)
            }
        }
        // Range elements are a required keyed collection, independently of its parent.
        let invalidRanges: [[String: Any]] = [[:], ["key": NSNull()], ["key": 7]]
        for range in invalidRanges {
            let data = try BMIDecoderRegressionPayload.data(
                changes: [("visualization.ranges", [range])]
            )
            assertRejected(data, at: "visualization.ranges.Index 0.key")
        }
        assertRejected(
            try BMIDecoderRegressionPayload.data(changes: [("visualization.ranges", [7])]),
            at: "visualization.ranges.Index 0"
        )
    }

    func test_presentWrongOptionalTypesAndArrayElementsReject() throws {
        _ = try makeDecoder().decode(
            BMICalculateResponseDTO.self, from: BMIDecoderRegressionPayload.data()
        )
        let fields: [(String, String, Any)] = [
            ("category", "category", 7),
            ("wht_ratio", "whtRatio", "wrong"),
            ("waist_risk", "waistRisk", "wrong"),
            ("waist_risk.wht_ratio", "waistRisk.whtRatio", "wrong"),
            ("interpretation_v1", "interpretationV1", "wrong"),
            ("interpretation_v1.target_range", "interpretationV1.targetRange", true),
            ("soft_paywall", "softPaywall", "wrong"),
            ("next_best_action", "nextBestAction", "wrong"),
            ("visualization", "visualization", "wrong"),
            ("visualization.kind", "visualization.kind", 7),
            ("visualization.bmi", "visualization.bmi", "wrong"),
            ("visualization.min", "visualization.min", "wrong"),
            ("visualization.max", "visualization.max", "wrong"),
            ("visualization.marker", "visualization.marker", "wrong"),
            ("visualization.marker.value", "visualization.marker.value", "wrong"),
            ("soft_paywall.availability.reason_key", "softPaywall.availability.reasonKey", 7)
        ]
        for (wirePath, failurePath, wrongValue) in fields {
            assertRejected(
                try BMIDecoderRegressionPayload.data(changes: [(wirePath, wrongValue)]),
                at: failurePath
            )
        }
        for (wire, decoded) in [
            ("title_key", "titleKey"), ("body_key", "bodyKey"), ("cta_key", "ctaKey"),
            ("default_title", "defaultTitle"), ("default_body", "defaultBody"),
            ("default_cta", "defaultCta")
        ] {
            assertRejected(
                try BMIDecoderRegressionPayload.data(changes: [("soft_paywall.message.\(wire)", 7)]),
                at: "softPaywall.message.\(decoded)"
            )
        }
        for (wire, decoded) in [
            ("notes", "notes"), ("waist_risk.notes", "waistRisk.notes"),
            ("interpretation_v1.risk_flags", "interpretationV1.riskFlags"),
            ("interpretation_v1.priority_notes", "interpretationV1.priorityNotes"),
            ("interpretation_v1.disclaimers", "interpretationV1.disclaimers")
        ] {
            assertRejected(
                try BMIDecoderRegressionPayload.data(changes: [(wire, ["valid", 7])]),
                at: "\(decoded).Index 1"
            )
        }
        for key in ["from", "to"] {
            let range: [String: Any] = ["key": "bmi.normal", key: "wrong"]
            assertRejected(
                try BMIDecoderRegressionPayload.data(changes: [("visualization.ranges", [range])]),
                at: "visualization.ranges.Index 0.\(key)"
            )
        }
    }

    func test_optionalNullAndOmissionRemainNil() throws {
        for omitted in [false, true] {
            let value: Any? = omitted ? nil : NSNull()
            let roots = ["category", "wht_ratio", "waist_risk", "visualization",
                         "interpretation_v1", "soft_paywall", "next_best_action"]
            let root = try makeDecoder().decode(
                BMICalculateResponseDTO.self,
                from: BMIDecoderRegressionPayload.data(changes: roots.map { ($0, value) })
            )
            XCTAssertNil(root.category)
            XCTAssertNil(root.whtRatio)
            XCTAssertNil(root.waistRisk)
            XCTAssertNil(root.visualization)
            XCTAssertNil(root.interpretationV1)
            XCTAssertNil(root.softPaywall)
            XCTAssertNil(root.nextBestAction)

            let nested = ["waist_risk.wht_ratio", "interpretation_v1.target_range",
                          "soft_paywall.availability.reason_key", "visualization.kind",
                          "visualization.bmi", "visualization.min", "visualization.max",
                          "visualization.marker"] + [
                "title_key", "body_key", "cta_key", "default_title", "default_body", "default_cta"
            ].map { "soft_paywall.message.\($0)" }
            let dto = try makeDecoder().decode(
                BMICalculateResponseDTO.self,
                from: BMIDecoderRegressionPayload.data(changes: nested.map { ($0, value) })
            )
            XCTAssertNil(try XCTUnwrap(dto.waistRisk).whtRatio)
            XCTAssertNil(try XCTUnwrap(dto.interpretationV1).targetRange)
            let hook = try XCTUnwrap(dto.softPaywall)
            XCTAssertNil(hook.availability.reasonKey)
            XCTAssertNil(hook.message.titleKey)
            XCTAssertNil(hook.message.bodyKey)
            XCTAssertNil(hook.message.ctaKey)
            XCTAssertNil(hook.message.defaultTitle)
            XCTAssertNil(hook.message.defaultBody)
            XCTAssertNil(hook.message.defaultCta)
            let visualization = try XCTUnwrap(dto.visualization)
            XCTAssertNil(visualization.kind)
            XCTAssertNil(visualization.bmi)
            XCTAssertNil(visualization.min)
            XCTAssertNil(visualization.max)
            XCTAssertNil(visualization.marker)

            let marker = try makeDecoder().decode(
                BMICalculateResponseDTO.self,
                from: BMIDecoderRegressionPayload.data(changes: [("visualization.marker.value", value)])
            )
            XCTAssertNil(try XCTUnwrap(try XCTUnwrap(marker.visualization).marker).value)
            let range: [String: Any] = omitted
                ? ["key": "bmi.normal"]
                : ["key": "bmi.normal", "from": NSNull(), "to": NSNull()]
            let ranges = try makeDecoder().decode(
                BMICalculateResponseDTO.self,
                from: BMIDecoderRegressionPayload.data(changes: [("visualization.ranges", [range])])
            )
            let first = try XCTUnwrap(try XCTUnwrap(ranges.visualization).ranges.first)
            XCTAssertNil(first.from)
            XCTAssertNil(first.to)
        }
    }

    func test_existingUnionAndEmptyValueFormsRemainSupported() throws {
        for literal in ["age_appropriate_growth", "prenatal_guidelines"] {
            let dto = try makeDecoder().decode(
                BMICalculateResponseDTO.self,
                from: BMIDecoderRegressionPayload.data(changes: [("interpretation_v1.target_range", literal)])
            )
            guard case .literal(let actual) = try XCTUnwrap(dto.interpretationV1?.targetRange) else {
                return XCTFail("Expected literal target range")
            }
            XCTAssertEqual(actual, literal)
        }
        let legacyMarker = try makeDecoder().decode(
            BMICalculateResponseDTO.self,
            from: BMIDecoderRegressionPayload.data(changes: [("visualization.marker", 22.86)])
        )
        XCTAssertEqual(legacyMarker.visualization?.marker?.value, 22.86)
        let empty = try makeDecoder().decode(
            BMICalculateResponseDTO.self,
            from: BMIDecoderRegressionPayload.data(changes: [
                ("group_display", ""), ("notes", [String]()),
                ("waist_risk.notes", [String]()), ("interpretation_v1.risk_flags", [String]()),
                ("interpretation_v1.priority_notes", [String]()),
                ("interpretation_v1.disclaimers", [String]()), ("visualization.ranges", [[String: Any]]()),
                ("soft_paywall.message.default_title", ""),
                ("soft_paywall.availability.pro_available", true)
            ])
        )
        XCTAssertEqual(empty.groupDisplay, "")
        XCTAssertEqual(empty.notes, [])
        XCTAssertEqual(empty.waistRisk?.notes, [])
        XCTAssertEqual(empty.interpretationV1?.riskFlags, [])
        XCTAssertEqual(empty.interpretationV1?.priorityNotes, [])
        XCTAssertEqual(empty.interpretationV1?.disclaimers, [])
        XCTAssertEqual(empty.visualization?.ranges.count, 0)
        XCTAssertEqual(empty.softPaywall?.message.defaultTitle, "")
        XCTAssertEqual(empty.softPaywall?.availability.proAvailable, true)
    }

    private func assertRejected(_ data: Data, at expectedPath: String,
                                file: StaticString = #filePath, line: UInt = #line) {
        XCTAssertThrowsError(try makeDecoder().decode(BMICalculateResponseDTO.self, from: data),
                             file: file, line: line) { error in
            let path: [CodingKey]
            switch error {
            case DecodingError.keyNotFound(let key, let context): path = context.codingPath + [key]
            case DecodingError.valueNotFound(_, let context): path = context.codingPath
            case DecodingError.typeMismatch(_, let context): path = context.codingPath
            case DecodingError.dataCorrupted(let context): path = context.codingPath
            default: return XCTFail("Expected DecodingError, got \(error)", file: file, line: line)
            }
            XCTAssertEqual(path.map(\.stringValue).joined(separator: "."), expectedPath,
                           file: file, line: line)
        }
    }
}

// Shared only by the three admitted BMI test files. Synthetic contract-shaped values;
// this fixture does not claim to reproduce the uncaptured native response body.
enum BMIDecoderRegressionPayload {
    static func data(changes: [(String, Any?)] = []) throws -> Data {
        var object = try XCTUnwrap(
            JSONSerialization.jsonObject(with: BMIFixtures.successJSON()) as? [String: Any]
        )
        object["notes"] = ["first note", "second note"]
        var waist = try XCTUnwrap(object["waist_risk"] as? [String: Any])
        waist["notes"] = ["first note", "second note"]
        object["waist_risk"] = waist
        object["interpretation_v1"] = [
            "goal_direction": "maintain", "target_range": ["min": 18.5, "max": 25.0],
            "risk_flags": ["risk.first", "risk.second"],
            "priority_notes": ["priority.first", "priority.second"],
            "disclaimers": ["disclaimer.first", "disclaimer.second"]
        ]
        object["soft_paywall"] = [
            "id": "bmi.pro_interpretation_v1", "kind": "cta", "position": "post_result",
            "priority": 50, "target": "pro_paywall",
            "message": ["lang": "en", "title_key": "paywall.title", "body_key": "paywall.body",
                        "cta_key": "paywall.cta", "default_title": "Plan your next step",
                        "default_body": "Explore planning tools", "default_cta": "View PRO"],
            "availability": ["pro_available": false, "reason_key": "paywall.unavailable"]
        ]
        for (path, value) in changes {
            try replace(path.split(separator: ".").map(String.init), in: &object, with: value)
        }
        return try JSONSerialization.data(withJSONObject: object)
    }

    private static func replace(_ path: [String], in object: inout [String: Any],
                                with value: Any?) throws {
        let key = try XCTUnwrap(path.first)
        if path.count == 1 {
            if let value { object[key] = value } else { object.removeValue(forKey: key) }
            return
        }
        var child = try XCTUnwrap(object[key] as? [String: Any])
        try replace(Array(path.dropFirst()), in: &child, with: value)
        object[key] = child
    }

    static func assertFullGraph(_ dto: BMICalculateResponseDTO,
                                file: StaticString = #filePath, line: UInt = #line) throws {
        XCTAssertEqual(dto.bmi, 22.86, file: file, line: line)
        XCTAssertEqual(dto.category, "normal", file: file, line: line)
        XCTAssertEqual(dto.group, "general", file: file, line: line)
        XCTAssertEqual(dto.groupDisplay, "General", file: file, line: line)
        XCTAssertEqual(dto.interpretation, "Your BMI is within the normal range for your age group.",
                       file: file, line: line)
        XCTAssertEqual(dto.whtRatio, 0.49, file: file, line: line)
        XCTAssertEqual(dto.notes, ["first note", "second note"], file: file, line: line)
        XCTAssertEqual(dto.ageBand, "adult", file: file, line: line)
        let waist = try XCTUnwrap(dto.waistRisk, file: file, line: line)
        XCTAssertEqual(waist.whtRatio, 0.49, file: file, line: line)
        XCTAssertEqual(waist.riskLevel, "low", file: file, line: line)
        XCTAssertEqual(waist.notes, ["first note", "second note"], file: file, line: line)
        let interpretation = try XCTUnwrap(dto.interpretationV1, file: file, line: line)
        XCTAssertEqual(interpretation.goalDirection, "maintain", file: file, line: line)
        XCTAssertEqual(interpretation.riskFlags, ["risk.first", "risk.second"], file: file, line: line)
        XCTAssertEqual(interpretation.priorityNotes, ["priority.first", "priority.second"], file: file, line: line)
        XCTAssertEqual(interpretation.disclaimers, ["disclaimer.first", "disclaimer.second"], file: file, line: line)
        guard case .numeric(let range) = try XCTUnwrap(interpretation.targetRange, file: file, line: line) else {
            return XCTFail("Expected numeric target range", file: file, line: line)
        }
        XCTAssertEqual(range.min, 18.5, file: file, line: line)
        XCTAssertEqual(range.max, 25.0, file: file, line: line)
        let hook = try XCTUnwrap(dto.softPaywall, file: file, line: line)
        XCTAssertEqual(hook.id, "bmi.pro_interpretation_v1", file: file, line: line)
        XCTAssertEqual(hook.kind, "cta", file: file, line: line)
        XCTAssertEqual(hook.position, "post_result", file: file, line: line)
        XCTAssertEqual(hook.priority, 50, file: file, line: line)
        XCTAssertEqual(hook.target, "pro_paywall", file: file, line: line)
        XCTAssertEqual(hook.message.titleKey, "paywall.title", file: file, line: line)
        XCTAssertEqual(hook.message.bodyKey, "paywall.body", file: file, line: line)
        XCTAssertEqual(hook.message.ctaKey, "paywall.cta", file: file, line: line)
        XCTAssertEqual(hook.message.defaultTitle, "Plan your next step", file: file, line: line)
        XCTAssertEqual(hook.message.defaultBody, "Explore planning tools", file: file, line: line)
        XCTAssertEqual(hook.message.defaultCta, "View PRO", file: file, line: line)
        XCTAssertEqual(hook.availability.proAvailable, false, file: file, line: line)
        XCTAssertEqual(hook.availability.reasonKey, "paywall.unavailable", file: file, line: line)
        let action = try XCTUnwrap(dto.nextBestAction, file: file, line: line)
        XCTAssertEqual(action.type, "unlock_targets", file: file, line: line)
        XCTAssertEqual(action.recommendedSurface, "pro_targets", file: file, line: line)
        XCTAssertEqual(action.recommendedTier, "PRO", file: file, line: line)
        XCTAssertEqual(action.triggerReason, "post_bmi", file: file, line: line)
        XCTAssertEqual(action.whyNow, "post_bmi_baseline_body_metrics", file: file, line: line)
        let visualization = try XCTUnwrap(dto.visualization, file: file, line: line)
        XCTAssertEqual(visualization.kind, "bmi_scale_v1", file: file, line: line)
        XCTAssertEqual(visualization.bmi, 22.86, file: file, line: line)
        XCTAssertEqual(visualization.min, 0, file: file, line: line)
        XCTAssertEqual(visualization.max, 60, file: file, line: line)
        XCTAssertEqual(try XCTUnwrap(visualization.marker, file: file, line: line).value, 22.86,
                       file: file, line: line)
        XCTAssertEqual(visualization.ranges.map(\.key),
                       ["bmi.underweight", "bmi.normal", "bmi.overweight", "bmi.obesity"], file: file, line: line)
        XCTAssertEqual(visualization.ranges.map(\.from), [0, 18.5, 25, 30], file: file, line: line)
        XCTAssertEqual(visualization.ranges.map(\.to), [18.5, 25, 30, 60], file: file, line: line)
    }
}
