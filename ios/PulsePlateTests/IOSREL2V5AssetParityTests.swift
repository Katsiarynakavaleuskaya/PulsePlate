import Compression
import CryptoKit
import Foundation
import ImageIO
import UIKit
import XCTest

@testable import PulsePlate

final class IOSREL2V5AssetParityTests: XCTestCase {
    @MainActor
    func testHomeHeroPreservesCompactPortraitSizeOutsideAccessibility() {
        let cases: [(regular: Bool, accessibility: Bool, expected: CGSize)] = [
            (false, false, CGSize(width: 112, height: 148)),
            (false, true, CGSize(width: 148, height: 148)),
            (true, false, CGSize(width: 220, height: 220)),
            (true, true, CGSize(width: 148, height: 148)),
        ]
        for testCase in cases {
            XCTAssertEqual(
                HomeHeroLayout.size(
                    isRegular: testCase.regular,
                    isAccessibility: testCase.accessibility
                ),
                testCase.expected
            )
        }
    }

    func testDerivedFilesMatchApprovedB01AndRetainedV5Inventory() throws {
        let root = try repositoryRoot()
        for asset in Self.assets.flatMap(\.files) {
            let url = root.appendingPathComponent(asset.runtimeCandidatePath)
            let data = try regularFileData(at: url)

            XCTAssertLessThanOrEqual(
                data.count,
                512_000,
                "Runtime asset exceeds the frozen 500 KiB ceiling: \(asset.filename)"
            )
            XCTAssertEqual(sha256(data), asset.outputSHA256, asset.filename)

            let source = try XCTUnwrap(CGImageSourceCreateWithURL(url as CFURL, nil))
            let properties = try XCTUnwrap(
                CGImageSourceCopyPropertiesAtIndex(source, 0, nil) as? [CFString: Any]
            )
            XCTAssertEqual(properties[kCGImagePropertyPixelWidth] as? Int, asset.width)
            XCTAssertEqual(properties[kCGImagePropertyPixelHeight] as? Int, asset.height)
            assertRGBImageIOProperties(properties, filename: asset.filename)

            let image = try XCTUnwrap(UIImage(contentsOfFile: url.path))
            let cgImage = try XCTUnwrap(image.cgImage)
            XCTAssertEqual(hasAlpha(cgImage.alphaInfo), asset.fileExtension == "png", asset.filename)
        }
    }

    func testDerivedFilesMatchTheFrozenMetadataAndEncodingContract() throws {
        let root = try repositoryRoot()
        for asset in Self.assets.flatMap(\.files) {
            let url = root.appendingPathComponent(asset.runtimeCandidatePath)
            let data = try regularFileData(at: url)
            let source = try XCTUnwrap(CGImageSourceCreateWithURL(url as CFURL, nil))
            let properties = try XCTUnwrap(
                CGImageSourceCopyPropertiesAtIndex(source, 0, nil) as? [CFString: Any]
            )

            for forbiddenKey in Self.forbiddenImageIOPropertyKeys {
                XCTAssertNil(
                    properties[forbiddenKey],
                    "Forbidden metadata \(forbiddenKey) in \(asset.filename)"
                )
            }

            let embeddedICCProfile: Data
            switch asset.fileExtension {
            case "png":
                embeddedICCProfile = try assertFrozenPNGContract(
                    data,
                    properties: properties,
                    filename: asset.filename,
                    profile: asset.profile
                )
            case "jpg":
                embeddedICCProfile = try assertFrozenJPEGContract(
                    data,
                    properties: properties,
                    filename: asset.filename
                )
            default:
                XCTFail("Unsupported asset format: \(asset.filename)")
                continue
            }

            XCTAssertEqual(embeddedICCProfile.count, asset.profile.rawValue, asset.filename)
            if let expectedHash = asset.profile.sha256 {
                XCTAssertEqual(sha256(embeddedICCProfile), expectedHash, asset.filename)
            }
        }
    }

    @MainActor
    func testEveryApprovedAssetResolvesAndDecodesFromTheAppBundle() throws {
        // Xcode thins the installed catalog to the destination's display scale.
        // Repository tests cover all three source renditions; this proves the
        // rendition actually installed on the current iPhone/iPad destination.
        let scale = UIScreen.main.scale
        for asset in Self.assets {
            if let catalog = asset.catalog {
                for style in [UIUserInterfaceStyle.light, .dark] {
                    let traits = UITraitCollection(mutations: {
                        $0.displayScale = CGFloat(scale)
                        $0.userInterfaceStyle = style
                    })
                    let image = try XCTUnwrap(
                        UIImage(named: catalog.key, in: .main, compatibleWith: traits),
                        "Missing B01 catalog key: \(catalog.key)"
                    )
                    let cgImage = try XCTUnwrap(image.cgImage)
                    XCTAssertEqual(image.scale, CGFloat(scale), catalog.key)
                    XCTAssertEqual(image.size.width, CGFloat(asset.width) / 3, accuracy: 0.01)
                    XCTAssertEqual(image.size.height, CGFloat(asset.height) / 3, accuracy: 0.01)
                    XCTAssertEqual(cgImage.width, asset.width / 3 * Int(scale), catalog.key)
                    XCTAssertEqual(cgImage.height, asset.height / 3 * Int(scale), catalog.key)
                    XCTAssertEqual(cgImage.colorSpace?.model, .rgb, catalog.key)
                    XCTAssertTrue(hasAlpha(cgImage.alphaInfo), catalog.key)
                }
                continue
            }
            let url = try XCTUnwrap(
                Bundle.main.url(
                    forResource: asset.resourceName,
                    withExtension: asset.fileExtension
                ),
                "Missing V5 app-bundle resource: \(asset.filename)"
            )
            let source = try XCTUnwrap(CGImageSourceCreateWithURL(url as CFURL, nil))
            let properties = try XCTUnwrap(
                CGImageSourceCopyPropertiesAtIndex(source, 0, nil) as? [CFString: Any]
            )
            XCTAssertEqual(properties[kCGImagePropertyPixelWidth] as? Int, asset.width)
            XCTAssertEqual(properties[kCGImagePropertyPixelHeight] as? Int, asset.height)
            assertRGBImageIOProperties(properties, filename: asset.filename)

            let image = try XCTUnwrap(
                UIImage(named: asset.filename, in: .main, compatibleWith: nil),
                "UIImage could not decode bundled V5 resource: \(asset.filename)"
            )
            let cgImage = try XCTUnwrap(image.cgImage)
            XCTAssertFalse(hasAlpha(cgImage.alphaInfo), asset.filename)
        }
    }

    func testPromotedCatalogsHaveExactlyTheApprovedDensityFiles() throws {
        let root = try repositoryRoot()
        let expectedKeys: Set<String> = [
            "FitChefThinking", "FitChefOnboardingWelcome",
            "FitChefActionNutritionPlate", "FitChefActionProgressTracking",
            "FitChefOnboardingProfileSetup", "FitChefPortraitHappy",
            "FitChefPortraitEncouraging", "FitChef", "PulsePlateMark",
        ]
        let catalogs = Self.assets.compactMap(\.catalog)
        XCTAssertEqual(catalogs.count, 9)
        XCTAssertEqual(Set(catalogs.map(\.key)), expectedKeys)
        XCTAssertEqual(Self.assets.flatMap(\.files).count, 30)

        let app = root.appendingPathComponent("ios/PulsePlate")
        let entries = try XCTUnwrap(FileManager.default.subpaths(atPath: app.path))
        for asset in Self.assets {
            guard let catalog = asset.catalog else { continue }
            let protectedNames = Set(asset.files.map(\.filename) + [
                asset.filename, catalog.key + ".png", catalog.stem + ".png", catalog.key + ".imageset",
            ])
            let actualPaths = entries.filter { protectedNames.contains(($0 as NSString).lastPathComponent) }
            let expectedDirectory = "Assets.xcassets/\(catalog.key).imageset"
            XCTAssertEqual(
                Set(actualPaths),
                Set([expectedDirectory] + asset.files.map { expectedDirectory + "/" + $0.filename }),
                "Duplicate or missing renditions: \(catalog.key)"
            )
            XCTAssertEqual(catalog.lowerDensitySHA256s.count, 2, catalog.key)
            let directory = root.appendingPathComponent(catalog.directory)
            let metadataURL = directory.appendingPathComponent("Contents.json")
            XCTAssertEqual(directory.resolvingSymlinksInPath().path, directory.path)
            let metadata = try regularFileData(at: metadataURL)
            let actual = try XCTUnwrap(JSONSerialization.jsonObject(with: metadata) as? NSDictionary)
            let expected: NSDictionary = [
                "images": (1...3).map { scale in
                    [
                        "filename": "\(catalog.stem)@\(scale)x.png",
                        "idiom": "universal",
                        "scale": "\(scale)x",
                    ]
                },
                "info": ["author": "xcode", "version": 1],
            ]
            // Array equality rejects repeated slots; dictionary equality rejects
            // extra decoded properties/appearance variants without a custom parser.
            XCTAssertEqual(actual, expected, catalog.key)
            XCTAssertEqual(
                Set(try FileManager.default.contentsOfDirectory(atPath: directory.path)),
                Set(asset.files.map(\.filename) + ["Contents.json"]),
                "Missing or unreferenced catalog file: \(catalog.key)"
            )
            XCTAssertFalse(FileManager.default.fileExists(
                atPath: root.appendingPathComponent(
                    "ios/PulsePlate/Resources/Images/\(asset.filename)"
                ).path
            ), "Loose duplicate mascot: \(asset.filename)")
        }
    }

    func testRuntimeOutputHashesAreBoundToTheirCanonicalVersions() throws {
        let canon = try String(
            contentsOf: repositoryRoot()
                .appendingPathComponent("docs/design/FITCHEF_MASCOT_ASSET_CANON.md"),
            encoding: .utf8
        )

        for asset in Self.assets.flatMap(\.files) {
            let columns = try canonicalAssetRecordColumns(
                for: asset.runtimeCandidatePath,
                in: canon
            )
            guard columns.count == 6 else {
                XCTFail("Expected six canonical columns for \(asset.filename)")
                continue
            }
            XCTAssertEqual(columns[2], "`\(asset.runtimeCandidatePath)`", asset.filename)
            XCTAssertEqual(columns[3], "`\(asset.outputSHA256)`", asset.filename)
        }
        XCTAssertTrue(canon.contains("APPROVE_A"))
        XCTAssertTrue(canon.contains("PENDING NATIVE V1"))
    }

    func testApprovedAssetsHaveBoundedViewOwnersAndNeverBecomeTabIcons() throws {
        let root = try repositoryRoot()
        let swiftSourceFiles = try appSwiftSourceFiles(root: root)
        let rootTabs = try source(
            root: root,
            relativePath: "ios/PulsePlate/Views/RootTabs.swift"
        )

        for asset in Self.assets {
            var referencesByPath: [String: Int] = [:]
            for sourceFile in swiftSourceFiles {
                let relativePath = try repositoryRelativePath(sourceFile, root: root)
                let contents = try String(contentsOf: sourceFile, encoding: .utf8)
                let referenceCount = occurrenceCount(
                    of: "\"\(asset.runtimeName)\"",
                    in: contents
                )
                if referenceCount > 0 {
                    referencesByPath[relativePath] = referenceCount
                }
            }

            let expected: [String: Int]
            let preview = "ios/PulsePlate/Views/LaunchScreenView.swift"
            switch asset.runtimeName {
            case "FitChef":
                expected = [
                    asset.ownerViewPath: 1,
                    "ios/PulsePlate/Views/Components/LottieAnimationView.swift": 1,
                    "ios/PulsePlate/Views/Components/VideoPlayerView.swift": 2,
                    "ios/PulsePlate/Views/FitChef/FitChefCoachView.swift": 1,
                    "ios/PulsePlate/Views/FitChef/FitChefSupportChoiceExperience.swift": 1,
                    preview: 1,
                ]
            case "PulsePlateMark":
                expected = [
                    asset.ownerViewPath: 1,
                    "ios/PulsePlate/Views/Components/PlateSegments.swift": 1,
                ]
            default:
                expected = [asset.ownerViewPath: 1]
            }
            XCTAssertEqual(referencesByPath, expected, asset.runtimeName)
            XCTAssertFalse(rootTabs.contains(asset.runtimeName), asset.runtimeName)
            guard asset.catalog != nil else { continue }
            for (owner, count) in expected where owner != preview {
                let ownerContents = try source(root: root, relativePath: owner)
                let argument = owner == "ios/PulsePlate/Views/Home/HomeExperience.swift"
                    ? "assetName"
                    : "\"\(asset.runtimeName)\""
                XCTAssertEqual(requiredAssetCallCount(in: ownerContents, argument: argument), count, owner)
            }
            for sourceFile in swiftSourceFiles {
                let contents = try String(contentsOf: sourceFile, encoding: .utf8)
                XCTAssertFalse(contents.contains(asset.filename), asset.filename)
                let path = try repositoryRelativePath(sourceFile, root: root)
                if path != preview || asset.runtimeName != "FitChef" {
                    XCTAssertFalse(
                        contents.contains("Image(\"\(asset.runtimeName)\")"),
                        "Catalog owner bypasses required-image loading: \(asset.runtimeName)"
                    )
                }
            }
        }

        let plate = try source(root: root, relativePath: "ios/PulsePlate/Views/PlateView.swift")
        let home = try source(root: root, relativePath: "ios/PulsePlate/Views/Home/HomeExperience.swift")
        XCTAssertTrue(home.contains("Image(ppRequiredBundleAsset: assetName)"))
        XCTAssertFalse(plate.contains("MascotBubble(textKey: \"mascot.plate.hint\")"))
        XCTAssertFalse(rootTabs.contains("FITCHEF_ACTION_COOKING"))
    }

    func testHomeRolesAndDecorativeMarkPlacements() throws {
        let root = try repositoryRoot()
        let home = try source(root: root, relativePath: "ios/PulsePlate/Views/Home/HomeExperience.swift")
        let selection = """
            switch state {
            case .freeReady:
                return horizontalSizeClass == .regular
                    ? "FitChefPortraitHappy"
                    : "FitChefOnboardingWelcome"
            case .paidReady:
                return "FitChefPortraitEncouraging"
            case .loading, .paidNeedsProfile, .unavailable:
                return nil
            }
            """
        XCTAssertTrue(home.filter { !$0.isWhitespace }.contains(selection.filter { !$0.isWhitespace }))
        let welcome = try source(root: root, relativePath: "ios/PulsePlate/Welcome/WelcomeFlowView.swift")
        let plate = try source(
            root: root, relativePath: "ios/PulsePlate/Views/Components/PlateSegments.swift"
        )
        let mark = """
            Image(ppRequiredBundleAsset: "PulsePlateMark")
                .renderingMode(.original)
                .resizable()
                .scaledToFit()
                .frame(width: 44, height: 44)
                .flipsForRightToLeftLayoutDirection(false)
                .accessibilityHidden(true)
                .allowsHitTesting(false)
            """.filter { !$0.isWhitespace }
        XCTAssertTrue(welcome.filter { !$0.isWhitespace }.contains(
            ".overlay(alignment:.trailing){ifstep==.value{" + mark
        ))
        XCTAssertTrue(plate.filter { !$0.isWhitespace }.contains(
            ".frame(width:60,height:60).overlay(" + mark
        ))
        XCTAssertTrue(plate.contains("onSegmentTap(index)"))
    }

    func testRequiredImageOwnerCheckRejectsKnownBypassSpellings() {
        let argument = "\"FitChefThinking\""
        let bypasses = [
            "Image(\"FitChefThinking\")",
            "Image(decorative: \"FitChefThinking\")",
            "Image(\"FitChefThinking\", bundle: .main)",
            "UIImage(named: \"FitChefThinking\")",
            "Image( \n \"FitChefThinking\" \n )",
            "Image( decorative: \"FitChefThinking\", bundle: .main )",
        ]
        for bypass in bypasses {
            XCTAssertEqual(requiredAssetCallCount(in: bypass, argument: argument), 0, bypass)
        }
        XCTAssertEqual(
            requiredAssetCallCount(
                in: "Image( \n ppRequiredBundleAsset: \"FitChefThinking\" \n )",
                argument: argument
            ),
            1
        )
    }

    func testProfileCopyIsConsumerFacingInEverySupportedLocale() throws {
        let root = try repositoryRoot()

        for (locale, expectedCopy) in Self.profileCopyByLocale {
            let values = try localizationValues(root: root, locale: locale)

            XCTAssertEqual(values["pro.profile.header"], expectedCopy.header)
            XCTAssertEqual(values["pro.profile.footer"], expectedCopy.footer)

            let visibleCopy = [
                values["pro.profile.header"] ?? "",
                values["pro.profile.footer"] ?? "",
            ].joined(separator: " ").lowercased()
            for forbiddenToken in ["/api/", "(pro)", "request", "solicitar", "используется"] {
                XCTAssertFalse(
                    visibleCopy.contains(forbiddenToken),
                    "Profile exposes technical or paid vocabulary for \(locale): \(forbiddenToken)"
                )
            }
        }
    }

    func testPlatePreviewCopyMatchesTheApprovedV5Direction() throws {
        let root = try repositoryRoot()

        for (locale, expectedCopy) in Self.plateCopyByLocale {
            let values = try localizationValues(root: root, locale: locale)
            XCTAssertEqual(values["plate.preview.title"], expectedCopy.title)
            XCTAssertEqual(values["plate.preview.subtitle"], expectedCopy.subtitle)

            let subtitle = (values["plate.preview.subtitle"] ?? "").lowercased()
            for rejectedClaim in [
                "customize",
                "настроить",
                "ajustar",
                "a calm view",
                "спокойный обзор",
                "una vista tranquila",
            ] {
                XCTAssertFalse(
                    subtitle.contains(rejectedClaim),
                    "Plate copy promises unsupported customization for \(locale)"
                )
            }
        }
    }

    func testPlateCanvasAndProgressRingHaveBoundedPresentationContracts() throws {
        let root = try repositoryRoot()
        let plate = try source(root: root, relativePath: "ios/PulsePlate/Views/PlateView.swift")
        XCTAssertTrue(plate.contains(
            ".frame(width: PlateVisualLayout.segmentCanvasSide, height: PlateVisualLayout.segmentCanvasSide)"
        ))
        XCTAssertTrue(plate.contains("static let segmentCanvasSide: CGFloat = 280"))
        XCTAssertTrue(plate.contains(
            ".environment(\\.locale, Locale(identifier: localization.currentLanguage))"
        ))
        for (locale, expected) in [
            "en": ("of daily goal", "Daily nutrition progress"),
            "ru": ("дневной цели", "Прогресс питания за день"),
            "es": ("del objetivo diario", "Progreso de alimentación diario"),
        ] {
            let values = try localizationValues(root: root, locale: locale)
            XCTAssertEqual(values["progress.complete"], expected.0)
            XCTAssertEqual(values["progress.label"], expected.1)
        }
    }

    func testProgressCopyUsesConsumerNutrientLanguageWithoutInventingMicronutrients() throws {
        let root = try repositoryRoot()

        for (locale, expectedCopy) in Self.progressCopyByLocale {
            let values = try localizationValues(root: root, locale: locale)
            XCTAssertEqual(values["progress.summary.subtitle"], expectedCopy.subtitle)
            XCTAssertEqual(values["progress.nutrient_progress.title"], expectedCopy.chartTitle)
            XCTAssertEqual(
                values["progress.chart.nutrient_category"],
                expectedCopy.axisCategory
            )
            XCTAssertEqual(values["progress.chart.completion"], expectedCopy.axisCompletion)

            let visibleCopy = [
                expectedCopy.subtitle,
                expectedCopy.chartTitle,
                expectedCopy.axisCategory,
                expectedCopy.axisCompletion,
            ]
                .joined(separator: " ")
                .lowercased()
            for rejectedTerm in [
                "segment",
                "сегмент",
                "micronutrient",
                "микронутри",
                "micronutriente",
            ] {
                XCTAssertFalse(
                    visibleCopy.contains(rejectedTerm),
                    "Progress copy exposes internal or unsupported nutrient terms for \(locale)"
                )
            }
        }

        let source = try source(root: root, relativePath: "ios/PulsePlate/Views/ProgressView.swift")
        XCTAssertFalse(source.contains("Segment progress"))
        XCTAssertFalse(source.contains("segment balance"))
        XCTAssertFalse(source.contains(".value(\"Segment\""))
        XCTAssertFalse(source.contains(".value(\"Completion\""))
        XCTAssertTrue(source.contains("progress.chart.nutrient_category"))
        XCTAssertTrue(source.contains("progress.chart.completion"))
    }

    private func regularFileData(at url: URL) throws -> Data {
        let attributes = try url.resourceValues(forKeys: [.isRegularFileKey, .isSymbolicLinkKey])
        guard attributes.isRegularFile == true, attributes.isSymbolicLink == false else {
            throw V5AssetEncodingError.invalidFile(url.path)
        }
        return try Data(contentsOf: url)
    }

    private func assertFrozenPNGContract(
        _ data: Data,
        properties: [CFString: Any],
        filename: String,
        profile: AssetICC
    ) throws -> Data {
        let chunks = try pngChunks(in: data, filename: filename)
        let chunkTypes = chunks.map(\.type)

        let header = try XCTUnwrap(chunks.first?.payload)
        XCTAssertEqual(header.count, 13, filename)
        XCTAssertEqual(Array(header.suffix(5)), [8, 6, 0, 0, 0], filename) // RGBA8
        let prefix = profile == .absent ? ["IHDR"] : ["IHDR", "iCCP"]
        let payloadCount = chunkTypes.count - prefix.count - 1
        guard payloadCount > 0 else { throw V5AssetEncodingError.invalidPNG(filename) }
        XCTAssertEqual(
            chunkTypes,
            prefix + Array(repeating: "IDAT", count: payloadCount) + ["IEND"],
            filename
        )
        XCTAssertEqual(chunks.last?.payload.count, 0, filename)

        let pngProperties = try XCTUnwrap(
            properties[kCGImagePropertyPNGDictionary] as? NSDictionary,
            "Missing PNG properties: \(filename)"
        )
        XCTAssertEqual(pngProperties.count, 1, filename)
        XCTAssertEqual(
            pngProperties[kCGImagePropertyPNGInterlaceType] as? Int,
            0,
            filename
        )

        if profile == .absent { return Data() }
        let profileChunk = try XCTUnwrap(
            chunks.first { $0.type == "iCCP" },
            "Missing iCCP chunk: \(filename)"
        )
        let nullIndex = try XCTUnwrap(
            profileChunk.payload.firstIndex(of: 0),
            "Malformed iCCP profile name: \(filename)"
        )
        let profileName = String(
            data: profileChunk.payload.prefix(upTo: nullIndex),
            encoding: .isoLatin1
        )
        XCTAssertEqual(profileName, "ICC Profile", filename)

        let compressionMethodIndex = profileChunk.payload.index(after: nullIndex)
        guard compressionMethodIndex < profileChunk.payload.endIndex else {
            throw V5AssetEncodingError.invalidPNG(filename)
        }
        XCTAssertEqual(profileChunk.payload[compressionMethodIndex], 0, filename)
        let compressedProfileStart = profileChunk.payload.index(after: compressionMethodIndex)
        let compressedProfile = Data(profileChunk.payload[compressedProfileStart...])
        return try zlibDecompressedICCProfile(
            compressedProfile,
            expectedByteCount: profile.rawValue,
            filename: filename
        )
    }

    private func assertRGBImageIOProperties(
        _ properties: [CFString: Any],
        filename: String
    ) {
        XCTAssertEqual(properties[kCGImagePropertyColorModel] as? String, "RGB", filename)
        XCTAssertEqual(properties[kCGImagePropertyDepth] as? Int, 8, filename)
    }

    private func assertFrozenJPEGContract(
        _ data: Data,
        properties: [CFString: Any],
        filename: String
    ) throws -> Data {
        let markers = try jpegMarkersBeforeScan(in: data, filename: filename)
        XCTAssertEqual(markers.map(\.code), Self.expectedJPEGMarkerCodes, filename)
        XCTAssertEqual(Data(data.suffix(2)), Data([0xFF, 0xD9]), filename)

        let jfifMarker = try XCTUnwrap(
            markers.first { $0.code == 0xE0 },
            "Missing JFIF marker: \(filename)"
        )
        guard jfifMarker.payload.count >= 14 else {
            throw V5AssetEncodingError.invalidJPEG(filename)
        }
        XCTAssertEqual(Data(jfifMarker.payload.prefix(5)), Data("JFIF\0".utf8), filename)
        XCTAssertEqual(jfifMarker.payload[5], 1, filename)
        XCTAssertEqual(jfifMarker.payload[6], 1, filename)
        XCTAssertEqual(jfifMarker.payload[7], 0, filename)
        XCTAssertEqual(try bigEndianUInt16(jfifMarker.payload, at: 8), 1, filename)
        XCTAssertEqual(try bigEndianUInt16(jfifMarker.payload, at: 10), 1, filename)

        let jfifProperties = try XCTUnwrap(
            properties[kCGImagePropertyJFIFDictionary] as? NSDictionary,
            "Missing JFIF properties: \(filename)"
        )
        XCTAssertEqual(jfifProperties.count, 4, filename)
        XCTAssertEqual(jfifProperties[kCGImagePropertyJFIFDensityUnit] as? Int, 0, filename)
        XCTAssertEqual(jfifProperties[kCGImagePropertyJFIFXDensity] as? Int, 1, filename)
        XCTAssertEqual(jfifProperties[kCGImagePropertyJFIFYDensity] as? Int, 1, filename)

        let iccMarkers = markers.filter { $0.code == 0xE2 }
        XCTAssertEqual(iccMarkers.count, 1, filename)
        let iccMarker = try XCTUnwrap(iccMarkers.first)
        guard iccMarker.payload.count >= 14 else {
            throw V5AssetEncodingError.invalidICC(filename)
        }
        XCTAssertEqual(
            Data(iccMarker.payload.prefix(12)),
            Data("ICC_PROFILE\0".utf8),
            filename
        )
        XCTAssertEqual(iccMarker.payload[12], 1, filename)
        XCTAssertEqual(iccMarker.payload[13], 1, filename)
        return iccMarker.payload.subdata(in: 14 ..< iccMarker.payload.count)
    }

    private func pngChunks(in data: Data, filename: String) throws -> [PNGChunk] {
        let signature = Data([0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A])
        guard data.count >= signature.count, data.prefix(signature.count) == signature else {
            throw V5AssetEncodingError.invalidPNG(filename)
        }

        var offset = signature.count
        var chunks: [PNGChunk] = []
        while offset < data.count {
            guard offset <= data.count - 12 else {
                throw V5AssetEncodingError.invalidPNG(filename)
            }
            let payloadLength = try bigEndianUInt32(data, at: offset)
            let typeStart = offset + 4
            let payloadStart = offset + 8
            guard payloadLength <= data.count - payloadStart - 4 else {
                throw V5AssetEncodingError.invalidPNG(filename)
            }
            let payloadEnd = payloadStart + payloadLength
            var crc = UInt32.max
            for byte in data[typeStart ..< payloadEnd] {
                crc ^= UInt32(byte)
                for _ in 0 ..< 8 {
                    crc = (crc >> 1) ^ ((crc & 1) == 0 ? 0 : 0xEDB88320)
                }
            }
            guard try bigEndianUInt32(data, at: payloadEnd) == Int(~crc) else {
                throw V5AssetEncodingError.invalidPNG(filename)
            }
            let typeData = data.subdata(in: typeStart ..< payloadStart)
            guard let type = String(data: typeData, encoding: .ascii) else {
                throw V5AssetEncodingError.invalidPNG(filename)
            }
            chunks.append(
                PNGChunk(
                    type: type,
                    payload: data.subdata(in: payloadStart ..< payloadEnd)
                )
            )
            offset = payloadEnd + 4
            if type == "IEND" {
                break
            }
        }

        guard offset == data.count else {
            throw V5AssetEncodingError.invalidPNG(filename)
        }
        return chunks
    }

    private func jpegMarkersBeforeScan(
        in data: Data,
        filename: String
    ) throws -> [JPEGMarker] {
        guard data.count >= 4, data[0] == 0xFF, data[1] == 0xD8 else {
            throw V5AssetEncodingError.invalidJPEG(filename)
        }

        var offset = 2
        var markers: [JPEGMarker] = []
        while offset < data.count {
            guard data[offset] == 0xFF else {
                throw V5AssetEncodingError.invalidJPEG(filename)
            }
            while offset < data.count, data[offset] == 0xFF {
                offset += 1
            }
            guard offset < data.count else {
                throw V5AssetEncodingError.invalidJPEG(filename)
            }

            let code = data[offset]
            offset += 1
            guard code != 0x00, code != 0xD8, code != 0xD9, !(0xD0 ... 0xD7).contains(code) else {
                throw V5AssetEncodingError.invalidJPEG(filename)
            }

            let markerLength = try bigEndianUInt16(data, at: offset)
            guard markerLength >= 2, markerLength <= data.count - offset else {
                throw V5AssetEncodingError.invalidJPEG(filename)
            }
            let payloadStart = offset + 2
            let payloadEnd = offset + markerLength
            markers.append(
                JPEGMarker(
                    code: code,
                    payload: data.subdata(in: payloadStart ..< payloadEnd)
                )
            )
            offset = payloadEnd
            if code == 0xDA {
                break
            }
        }
        return markers
    }

    private func zlibDecompressedICCProfile(
        _ compressedData: Data,
        expectedByteCount: Int,
        filename: String
    ) throws -> Data {
        guard compressedData.count > 6 else {
            throw V5AssetEncodingError.invalidICC(filename)
        }
        let compressionMethodAndFlags =
            (Int(compressedData[0]) << 8) | Int(compressedData[1])
        guard
            compressedData[0] & 0x0F == 8,
            compressionMethodAndFlags.isMultiple(of: 31),
            compressedData[1] & 0x20 == 0
        else {
            throw V5AssetEncodingError.invalidICC(filename)
        }

        let deflateData = compressedData.subdata(in: 2 ..< compressedData.count - 4)
        var output = [UInt8](repeating: 0, count: expectedByteCount + 1)
        let decodedByteCount = output.withUnsafeMutableBytes { outputBuffer in
            deflateData.withUnsafeBytes { inputBuffer in
                guard
                    let outputAddress = outputBuffer.bindMemory(to: UInt8.self).baseAddress,
                    let inputAddress = inputBuffer.bindMemory(to: UInt8.self).baseAddress
                else {
                    return 0
                }
                return compression_decode_buffer(
                    outputAddress,
                    outputBuffer.count,
                    inputAddress,
                    inputBuffer.count,
                    nil,
                    COMPRESSION_ZLIB
                )
            }
        }
        guard decodedByteCount == expectedByteCount else {
            throw V5AssetEncodingError.invalidICC(filename)
        }
        let profile = Data(output.prefix(decodedByteCount))
        let expectedAdler32 = try bigEndianUInt32(
            compressedData,
            at: compressedData.count - 4
        )
        guard adler32(profile) == expectedAdler32 else {
            throw V5AssetEncodingError.invalidICC(filename)
        }
        return profile
    }

    private func adler32(_ data: Data) -> Int {
        let modulus = 65_521
        var a = 1
        var b = 0
        for byte in data {
            a = (a + Int(byte)) % modulus
            b = (b + a) % modulus
        }
        return (b << 16) | a
    }

    private func bigEndianUInt16(_ data: Data, at offset: Int) throws -> Int {
        guard offset >= 0, offset <= data.count - 2 else {
            throw V5AssetEncodingError.truncatedInteger
        }
        return (Int(data[offset]) << 8) | Int(data[offset + 1])
    }

    private func bigEndianUInt32(_ data: Data, at offset: Int) throws -> Int {
        guard offset >= 0, offset <= data.count - 4 else {
            throw V5AssetEncodingError.truncatedInteger
        }
        return (Int(data[offset]) << 24)
            | (Int(data[offset + 1]) << 16)
            | (Int(data[offset + 2]) << 8)
            | Int(data[offset + 3])
    }

    private func canonicalAssetRecordColumns(
        for runtimePath: String,
        in canon: String
    ) throws -> [String] {
        let runtimeCandidate = "`\(runtimePath)`"
        let heading = runtimePath.hasSuffix(".jpg")
            ? "## IOS-REL-2 V5 iOS Runtime Derivative Pack"
            : "## BRAND-B01 Apple artwork"
        let lines = canon.components(separatedBy: .newlines)
        let starts = lines.indices.filter { lines[$0] == heading }
        XCTAssertEqual(starts.count, 1, heading)
        let start = try XCTUnwrap(starts.first)
        let rows = lines.dropFirst(start + 1)
            .prefix { !$0.hasPrefix("## ") }
            .filter { row in
                row.hasPrefix("|") && row.contains(runtimeCandidate)
            }
        XCTAssertEqual(rows.count, 1, "Expected one canonical row for \(runtimePath)")
        let row = try XCTUnwrap(rows.first)
        return row
            .split(separator: "|", omittingEmptySubsequences: true)
            .map { $0.trimmingCharacters(in: .whitespaces) }
    }

    private func appSwiftSourceFiles(root: URL) throws -> [URL] {
        let appDirectory = root.appendingPathComponent("ios/PulsePlate")
        let keys: Set<URLResourceKey> = [.isRegularFileKey, .isSymbolicLinkKey]
        let enumerator = try XCTUnwrap(
            FileManager.default.enumerator(
                at: appDirectory,
                includingPropertiesForKeys: Array(keys),
                options: [.skipsHiddenFiles, .skipsPackageDescendants]
            )
        )
        var sourceFiles: [URL] = []
        for case let fileURL as URL in enumerator where fileURL.pathExtension == "swift" {
            let values = try fileURL.resourceValues(forKeys: keys)
            if values.isRegularFile == true, values.isSymbolicLink != true {
                sourceFiles.append(fileURL)
            }
        }
        return sourceFiles.sorted { $0.path < $1.path }
    }

    private func repositoryRelativePath(_ fileURL: URL, root: URL) throws -> String {
        let rootPath = root.standardizedFileURL.path + "/"
        let filePath = fileURL.standardizedFileURL.path
        guard filePath.hasPrefix(rootPath) else {
            throw V5AssetEncodingError.outsideRepository(filePath)
        }
        return String(filePath.dropFirst(rootPath.count))
    }

    private func source(root: URL, relativePath: String) throws -> String {
        try String(
            contentsOf: root.appendingPathComponent(relativePath),
            encoding: .utf8
        )
    }

    private func localizationValues(root: URL, locale: String) throws -> [String: String] {
        let url = root
            .appendingPathComponent("ios/PulsePlate")
            .appendingPathComponent("\(locale).lproj")
            .appendingPathComponent("Localizable.strings")
        let data = try Data(contentsOf: url)
        var format = PropertyListSerialization.PropertyListFormat.openStep
        let propertyList = try PropertyListSerialization.propertyList(
            from: data,
            options: [],
            format: &format
        )
        return try XCTUnwrap(propertyList as? [String: String])
    }

    private func sha256(_ data: Data) -> String {
        SHA256.hash(data: data)
            .map { String(format: "%02x", $0) }
            .joined()
    }

    private func hasAlpha(_ alphaInfo: CGImageAlphaInfo) -> Bool {
        switch alphaInfo {
        case .first, .last, .premultipliedFirst, .premultipliedLast, .alphaOnly:
            return true
        case .none, .noneSkipFirst, .noneSkipLast:
            return false
        @unknown default:
            return true
        }
    }

    // Bounded source regression for the admitted initializer, not Swift
    // control-flow analysis. Asset keys contain no whitespace by taxonomy.
    private func requiredAssetCallCount(in source: String, argument: String) -> Int {
        let normalizedSource = source.filter { !$0.isWhitespace }
        return occurrenceCount(
            of: "Image(ppRequiredBundleAsset:\(argument))",
            in: normalizedSource
        )
    }

    private func occurrenceCount(of value: String, in source: String) -> Int {
        source.components(separatedBy: value).count - 1
    }

    private func repositoryRoot() throws -> URL {
        var candidate = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
        while candidate.path != "/" {
            if FileManager.default.fileExists(
                atPath: candidate.appendingPathComponent(".git").path
            ) {
                return candidate
            }
            candidate = candidate.deletingLastPathComponent()
        }
        throw IOSREL2V5AssetParityTestError.repositoryRootNotFound
    }

    private static let expectedJPEGMarkerCodes: [UInt8] = [
        0xE0, 0xE2, 0xDB, 0xDB, 0xC0, 0xC4, 0xC4, 0xC4, 0xC4, 0xDA,
    ]
    private static let forbiddenImageIOPropertyKeys: [CFString] = [
        kCGImagePropertyDPIWidth,
        kCGImagePropertyDPIHeight,
        kCGImagePropertyExifDictionary,
        kCGImagePropertyGPSDictionary,
        kCGImagePropertyIPTCDictionary,
        kCGImagePropertyTIFFDictionary,
    ]

    // These are public runtime-output checksums, never credentials or tokens.
    private static let assets: [V5AssetExpectation] = [
        V5AssetExpectation(
            filename: "fitchef-neutral.png",
            outputSHA256: "8291caea95ee53ca4218f89b94b5f8086a0612f6905d3de9959571738be391fb", // pragma: allowlist secret
            width: 720,
            height: 720,
            ownerViewPath: "ios/PulsePlate/Views/Components/MascotBubble.swift",
            catalog: V5CatalogExpectation(
                key: "FitChef",
                stem: "fitchef-neutral",
                profile: .large,
                lowerDensitySHA256s: [
                    "eb26751d0581ef05eaa17e2b5e5e2cac67aa3d3c2b945bedfb662588534483e2", // pragma: allowlist secret
                    "c763509d1db2cb5878e70f9e7e379f5bad675a6d1777e1a8770201c9f8e35ce7", // pragma: allowlist secret
                ]
            )
        ),
        V5AssetExpectation(
            filename: "fitchef-onboarding-welcome-v1.png",
            outputSHA256: "451d1201f43537271b62742f21b5e499adea5fb60386f692f00391984f58c127", // pragma: allowlist secret
            width: 456,
            height: 684,
            ownerViewPath: "ios/PulsePlate/Views/Home/HomeExperience.swift",
            catalog: V5CatalogExpectation(
                key: "FitChefOnboardingWelcome",
                stem: "fitchef-onboarding-welcome",
                profile: .large,
                lowerDensitySHA256s: [
                    "380090b8bb0c4c8b9cb1f5357dbe5efaf6f80fa567f56c164dc26b6a5038010c", // pragma: allowlist secret
                    "8174a4705cbba95042b9f385c8b0d0b13130419900544e3283ecfd3a730bed48", // pragma: allowlist secret
                ]
            )
        ),
        V5AssetExpectation(
            filename: "fitchef-portrait-happy-v1.png",
            outputSHA256: "d2adccfbfea0a886b261f75a9f943bb3f903f74d71033cc7bbfa85f5e9867ef8", // pragma: allowlist secret
            width: 675,
            height: 675,
            ownerViewPath: "ios/PulsePlate/Views/Home/HomeExperience.swift",
            catalog: V5CatalogExpectation(
                key: "FitChefPortraitHappy",
                stem: "FitChefPortraitHappy",
                profile: .large,
                lowerDensitySHA256s: [
                    "d7304ab2354d630e3a769a72ad713d25138ae31678a55b9dd1b1dc80fb69fbb1", // pragma: allowlist secret
                    "461ffe7d2bf92e0416529603a6f396201cf96536106df7c71d1a22b975e8b667", // pragma: allowlist secret
                ]
            )
        ),
        V5AssetExpectation(
            filename: "fitchef-portrait-encouraging-v1.png",
            outputSHA256: "833ca0f96e747fcdb3b0044d3fe5f66c4c4eabd5b7eb822a468ce52bc3addf0b", // pragma: allowlist secret
            width: 678,
            height: 1017,
            ownerViewPath: "ios/PulsePlate/Views/Home/HomeExperience.swift",
            catalog: V5CatalogExpectation(
                key: "FitChefPortraitEncouraging",
                stem: "FitChefPortraitEncouraging",
                profile: .large,
                lowerDensitySHA256s: [
                    "fcac39b0e2a7ad55cb4223e603396af7b062b5f1741a3f12215d2e1ec0f5b343", // pragma: allowlist secret
                    "94e83c2af894e69b49251ba45cb90716a34d41307035cf87f4b1e412120c214c", // pragma: allowlist secret
                ]
            )
        ),
        V5AssetExpectation(
            filename: "fitchef-portrait-thinking-v1.png",
            outputSHA256: "95e5ed5328afd746a8b5fb5af98789acec55842329dff6a91e4c0a7dcf822dee", // pragma: allowlist secret
            width: 384,
            height: 576,
            ownerViewPath: "ios/PulsePlate/Screens/BMICalculatorScreen.swift",
            catalog: V5CatalogExpectation(
                key: "FitChefThinking",
                stem: "fitchef-thinking",
                profile: .small,
                lowerDensitySHA256s: [
                    "c7c35fd86cbc64e4641ddca1b282763d87facfad68d847078a4ee5f40d215d3e", // pragma: allowlist secret
                    "96c8ae8817ed69e424e2ee0b458aa8db0d707ab1c217dbd84e99bb69497c46bc", // pragma: allowlist secret
                ]
            )
        ),
        V5AssetExpectation(
            filename: "fitchef-action-nutrition-plate-v1.png",
            outputSHA256: "9f2388039c06c2c9a741c932de03c495ec615137682e947025be958d9b9556f3", // pragma: allowlist secret
            width: 384,
            height: 576,
            ownerViewPath: "ios/PulsePlate/Views/PlateView.swift",
            catalog: V5CatalogExpectation(
                key: "FitChefActionNutritionPlate",
                stem: "FitChefActionNutritionPlate",
                profile: .small,
                lowerDensitySHA256s: [
                    "d80387759cba0e372609fbaa0fced334a3e98cf487edae7b0aed9a859170856b", // pragma: allowlist secret
                    "ee6d6156c6c9f340bb9b5ee9eaafbe3984609f6cc41f537bf39e4e10014687ac", // pragma: allowlist secret
                ]
            )
        ),
        V5AssetExpectation(
            filename: "fitchef-action-progress-tracking-v1.png",
            outputSHA256: "a6acad8fa5920a515b39623b1d97652cce460a0e65ac27344fff364503e532b5", // pragma: allowlist secret
            width: 384,
            height: 576,
            ownerViewPath: "ios/PulsePlate/Views/ProgressView.swift",
            catalog: V5CatalogExpectation(
                key: "FitChefActionProgressTracking",
                stem: "FitChefActionProgressTracking",
                profile: .small,
                lowerDensitySHA256s: [
                    "54e2d07b0cc92aafd35fba8f6b02ebfc9c8ba55d1f94d79c42b71a90d28a005d", // pragma: allowlist secret
                    "f52725233c547b1564ddbd81da5e5e593d4024cc9a39fba8f20457caf669fb00", // pragma: allowlist secret
                ]
            )
        ),
        V5AssetExpectation(
            filename: "fitchef-onboarding-profile-setup-v1.png",
            outputSHA256: "8dce7b1fc85e56b1900c72c27ecd1b1c3df45ae651c0b082f7e3b402116702fb", // pragma: allowlist secret
            width: 495,
            height: 660,
            ownerViewPath: "ios/PulsePlate/Views/ProfileView.swift",
            catalog: V5CatalogExpectation(
                key: "FitChefOnboardingProfileSetup",
                stem: "FitChefOnboardingProfileSetup",
                profile: .large,
                lowerDensitySHA256s: [
                    "10cef871b2a2f9615e8ff769339ecf585bf01abd771b96cc90c826319a43a941", // pragma: allowlist secret
                    "746711d5b124f16337891dc212d03b7870daba8cd7b65a6c2f13f5c650548d97", // pragma: allowlist secret
                ]
            )
        ),
        V5AssetExpectation(
            filename: "PulsePlateMark.png",
            outputSHA256: "b1495043a96ce8d75c932332aedaf661281449c1849ee53c636a7d11a06eab49", // pragma: allowlist secret
            width: 132,
            height: 132,
            ownerViewPath: "ios/PulsePlate/Welcome/WelcomeFlowView.swift",
            catalog: V5CatalogExpectation(
                key: "PulsePlateMark",
                stem: "PulsePlateMark",
                profile: .absent,
                lowerDensitySHA256s: [
                    "28501ca71f160d2cc24e0ad55f6a4a8c7b01871d24d2f4f3653f2a4b716a703d", // pragma: allowlist secret
                    "e35fe08acb91aec2cad98b2b33dd6e2404ff7119c71596ee81edb82cbb9ec807", // pragma: allowlist secret
                ]
            )
        ),
        V5AssetExpectation(
            filename: "photo-daily-plate-salmon-v1.jpg",
            outputSHA256: "666651b6caf3b2c4b3e3e6eda1243caf773ad97bdb2cb8a3de49251bdf4314e2", // pragma: allowlist secret
            width: 768,
            height: 768,
            ownerViewPath: "ios/PulsePlate/Views/PlateView.swift"
        ),
        V5AssetExpectation(
            filename: "photo-activity-endurance-v1.jpg",
            outputSHA256: "5108de91fce089419785fbb62c3318bb943ce3319b1f4bfd130baf3a99344cc9", // pragma: allowlist secret
            width: 640,
            height: 800,
            ownerViewPath: "ios/PulsePlate/Views/ProgressView.swift"
        ),
        V5AssetExpectation(
            filename: "photo-activity-movement-everyday-fitness-v1.jpg",
            outputSHA256: "27b1c0beabdd428cb3651906ea45064c007562ba8d92f0b973d499a585183a25", // pragma: allowlist secret
            width: 640,
            height: 800,
            ownerViewPath: "ios/PulsePlate/Screens/BMICalculatorScreen.swift"
        ),
    ]

    private static let profileCopyByLocale: [String: (header: String, footer: String)] = [
        "en": (
            header: "Nutrition Profile",
            footer: "These details personalize your daily nutrition view."
        ),
        "ru": (
            header: "Профиль питания",
            footer: "Эти данные помогают персонализировать ваш план питания на день."
        ),
        "es": (
            header: "Perfil nutricional",
            footer: "Estos datos personalizan tu vista diaria de nutrición."
        ),
    ]

    private static let plateCopyByLocale: [String: (title: String, subtitle: String)] = [
        "en": (
            title: "Today's plate",
            subtitle: "Visualize your plate. Log a meal. Explore the breakdown."
        ),
        "ru": (
            title: "Сегодняшняя тарелка",
            subtitle: "Визуализируйте свою тарелку. Добавьте приём пищи. Посмотрите состав."
        ),
        "es": (
            title: "Plato de hoy",
            subtitle: "Visualiza tu plato. Registra una comida. Consulta la composición."
        ),
    ]

    private static let progressCopyByLocale: [
        String: (
            subtitle: String,
            chartTitle: String,
            axisCategory: String,
            axisCompletion: String
        )
    ] = [
        "en": (
            subtitle: "Track daily nutrition completion and nutrient balance.",
            chartTitle: "Nutrient progress",
            axisCategory: "Nutrient category",
            axisCompletion: "Completion"
        ),
        "ru": (
            subtitle: "Отслеживайте дневное питание и баланс питательных веществ.",
            chartTitle: "Прогресс по питательным веществам",
            axisCategory: "Категория питательных веществ",
            axisCompletion: "Выполнение"
        ),
        "es": (
            subtitle: "Sigue tu alimentación diaria y el equilibrio de nutrientes.",
            chartTitle: "Progreso de nutrientes",
            axisCategory: "Categoría de nutrientes",
            axisCompletion: "Progreso"
        ),
    ]
}

private enum AssetICC: Int {
    case absent = 0
    case small = 588
    case large = 3144

    var sha256: String? {
        switch self {
        case .absent: return nil
        case .small:
            return "86453c6e1ee138f0be42c75ab37a6d73422df68e4767da1b1d3ae6c05aa20e39" // pragma: allowlist secret
        case .large:
            return "2b3aa1645779a9e634744faf9b01e9102b0c9b88fd6deced7934df86b949af7e" // pragma: allowlist secret
        }
    }
}

private struct V5AssetExpectation {
    let filename: String
    let outputSHA256: String
    let width: Int
    let height: Int
    let ownerViewPath: String
    var catalog: V5CatalogExpectation? = nil

    var runtimeName: String {
        catalog?.key ?? filename
    }

    var files: [V5AssetFile] {
        guard let catalog else {
            return [V5AssetFile(
                profile: .small,
                runtimeCandidatePath: "ios/PulsePlate/Resources/Images/\(filename)",
                outputSHA256: outputSHA256,
                width: width,
                height: height
            )]
        }
        return (catalog.lowerDensitySHA256s + [outputSHA256]).enumerated().map { index, hash in
            let scale = index + 1
            return V5AssetFile(
                profile: catalog.profile,
                runtimeCandidatePath: "\(catalog.directory)/\(catalog.stem)@\(scale)x.png",
                outputSHA256: hash,
                width: width / 3 * scale,
                height: height / 3 * scale
            )
        }
    }

    var resourceName: String {
        URL(fileURLWithPath: filename).deletingPathExtension().lastPathComponent
    }

    var fileExtension: String {
        URL(fileURLWithPath: filename).pathExtension
    }

}

private struct V5CatalogExpectation {
    let key: String
    let stem: String
    let profile: AssetICC
    let lowerDensitySHA256s: [String]

    var directory: String {
        "ios/PulsePlate/Assets.xcassets/\(key).imageset"
    }
}

private struct V5AssetFile {
    let profile: AssetICC
    let runtimeCandidatePath: String
    let outputSHA256: String
    let width: Int
    let height: Int

    var filename: String {
        URL(fileURLWithPath: runtimeCandidatePath).lastPathComponent
    }

    var fileExtension: String {
        URL(fileURLWithPath: runtimeCandidatePath).pathExtension
    }
}

private struct PNGChunk {
    let type: String
    let payload: Data
}

private struct JPEGMarker {
    let code: UInt8
    let payload: Data
}

private enum IOSREL2V5AssetParityTestError: Error {
    case repositoryRootNotFound
}

private enum V5AssetEncodingError: Error {
    case invalidFile(String)
    case invalidICC(String)
    case invalidJPEG(String)
    case invalidPNG(String)
    case outsideRepository(String)
    case truncatedInteger
}
