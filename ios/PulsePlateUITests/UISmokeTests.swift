//
//  UISmokeTests.swift
//  PulsePlateUITests
//
//  Minimal UI smoke test for CI trust.
//  Минимальный UI smoke тест для доверия к CI.
//

import XCTest

final class UISmokeTests: XCTestCase {
  override func setUpWithError() throws {
    continueAfterFailure = false
  }

  @MainActor
  func testLaunch() throws {
    let app = XCUIApplication()

    // RU: Минимальный CI smoke — обычный launch path (без screenshot mode).
    // EN: Minimal CI smoke — normal launch path (no screenshot mode).
    // Keep the smoke path free of fastlane snapshot launch arguments to avoid CI-only
    // background assertion failures from screenshot/test harness side effects.
    app.launch()
    defer { app.terminate() }

    // RU: Минимальный CI smoke — один статичный assertion: app достиг foreground.
    // EN: Minimal CI smoke — single static assertion: app reached foreground.
    // Element-based checks (Window/NavigationBar/etc) flaky on CI; runningForeground is more reliable.

    let timeoutSeconds = Double(
      ProcessInfo.processInfo.environment["UI_SMOKE_FOREGROUND_TIMEOUT_SECONDS"] ?? "90"
    ) ?? 90
    let didReachForeground = app.wait(for: .runningForeground, timeout: timeoutSeconds)
    XCTAssertTrue(
      didReachForeground,
      "UI smoke: app did not reach runningForeground. state=\(app.state)"
    )
  }
}

final class AccountProfileUITests: XCTestCase {
  @MainActor
  func testEmptyDraftAndSeparateConsent() throws {
    checkConsent(language: "en", assistant: "PulsePlate Assistant")
  }

  @MainActor
  func testSpanishProfileConsent() {
    checkConsent(language: "es", assistant: "Asistente de PulsePlate")
  }

  @MainActor
  func testRussianProfileConsent() {
    checkConsent(language: "ru", assistant: "Помощник PulsePlate")
  }

  @MainActor
  private func checkConsent(language: String, assistant: String) {
    continueAfterFailure = false
    let app = XCUIApplication()
    // The app preference takes precedence over the simulator language.
    app.launchArguments = ["-account-profile-ui-test", "-AppLanguage", language]
    app.launch()
    defer { app.terminate() }

    let age = app.textFields["pro.profile.age_years"]
    XCTAssertTrue(age.waitForExistence(timeout: 15))
    XCTAssertFalse(app.buttons["account.confirm"].exists)

    let goal = app.switches["account.newGoal"].firstMatch
    scroll(to: goal, in: app)
    XCTAssertEqual(goal.value as? String, "0")
    XCTAssertFalse(app.switches["account.grant"].firstMatch.exists)
    toggle(goal)
    XCTAssertEqual(goal.value as? String, "1")

    let permission = app.switches["account.grant"].firstMatch
    scroll(to: permission, in: app)
    let notice = NSPredicate(format: "label CONTAINS %@ AND label CONTAINS '.'", assistant)
    XCTAssertTrue(app.staticTexts.matching(notice).firstMatch.exists)
    XCTAssertEqual(permission.value as? String, "0")
    toggle(permission)
    XCTAssertEqual(permission.value as? String, "1")
    let review = app.buttons["account.review"]
    scroll(to: review, in: app)
    XCTAssertFalse(review.isEnabled)
    let discard = app.buttons["account.discard"]
    scroll(to: discard, in: app)
    discard.tap()
    XCTAssertFalse(app.buttons["account.confirm"].exists)
    XCTAssertFalse(permission.exists)
  }

  @MainActor
  private func toggle(_ element: XCUIElement) {
    // SwiftUI exposes the entire form row as a switch. Tap its trailing control
    // instead of the label at the center of the row, including on wide iPads.
    element.coordinate(withNormalizedOffset: CGVector(dx: 1, dy: 0.5))
      .withOffset(CGVector(dx: -40, dy: 0)).tap()
  }

  @MainActor
  private func scroll(to element: XCUIElement, in app: XCUIApplication) {
    // A clipped row can be hittable while the switch is still at the screen edge.
    let bottom = app.frame.maxY - 44
    for _ in 0..<8 {
      if element.exists && element.isHittable && element.frame.maxY <= bottom { return }
      app.swipeUp()
    }
    XCTAssertTrue(element.isHittable)
    XCTAssertLessThanOrEqual(element.frame.maxY, bottom)
  }
}
