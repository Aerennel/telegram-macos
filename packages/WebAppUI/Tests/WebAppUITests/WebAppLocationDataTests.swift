import FeatureNavigation
import Foundation
import XCTest
@testable import WebAppUI

final class WebAppLocationDataTests: XCTestCase {
    private func data(latitude: Double = 60.5, longitude: Double = -123.25, altitude: Double = -7,
                      horizontal: Double = 0, vertical: Double = 3, course: Double = 42.5, speed: Double = 2,
                      courseAccuracy: Double? = 0.5, speedAccuracy: Double? = 1.25) -> [String: Any] {
        webAppLocationData(UserLocationSample(latitude: latitude, longitude: longitude, altitude: altitude,
            horizontalAccuracy: horizontal, verticalAccuracy: vertical, course: course, speed: speed,
            courseAccuracy: courseAccuracy, speedAccuracy: speedAccuracy))
    }

    func testAvailablePayloadPreservesTheWireKeysAndValues() throws {
        let expected: [String: Any] = [
            "available": true, "latitude": 60.5, "longitude": -123.25, "altitude": -7.0,
            "course": 42.5, "speed": 2.0, "horizontal_accuracy": 0.0, "vertical_accuracy": 3.0,
            "course_accuracy": 0.5, "speed_accuracy": 1.25
        ]
        XCTAssertEqual(try JSONSerialization.data(withJSONObject: data(), options: .sortedKeys),
                       try JSONSerialization.data(withJSONObject: expected, options: .sortedKeys))
        for (lat, lon) in [(-90.0, 180.0), (90.0, -180.0)] {
            let atBounds = data(latitude: lat, longitude: lon, vertical: 0, course: 0, speed: 0, courseAccuracy: 0, speedAccuracy: 0)
            XCTAssertEqual(atBounds["available"] as? Bool, true)
            for key in ["course", "speed", "vertical_accuracy", "course_accuracy", "speed_accuracy"] {
                XCTAssertEqual(atBounds[key] as? Double, 0, key)
            }
        }
    }

    func testInvalidCoordinatesOrHorizontalAccuracyOnlyReportUnavailable() {
        let unavailable = ["available": false] as NSDictionary
        for input in [-90.01, 90.01, .infinity, -.infinity, .nan] {
            XCTAssertEqual(data(latitude: input) as NSDictionary, unavailable)
        }
        for input in [-180.01, 180.01, .infinity, -.infinity, .nan] {
            XCTAssertEqual(data(longitude: input) as NSDictionary, unavailable)
        }
        for input in [-1.0, .infinity, -.infinity, .nan] {
            XCTAssertEqual(data(horizontal: input) as NSDictionary, unavailable)
        }
    }

    func testInvalidSecondaryReadingsBecomeNullWithoutHidingOtherMeasurements() {
        for invalid in [-1.0, .infinity, -.infinity, .nan] {
            let noHeightOrSpeed = data(vertical: invalid, speed: invalid)
            for key in ["altitude", "vertical_accuracy", "speed", "speed_accuracy"] {
                XCTAssertTrue(noHeightOrSpeed[key] is NSNull, key)
            }
            XCTAssertEqual(noHeightOrSpeed["course_accuracy"] as? Double, 0.5)
            let noCourse = data(course: invalid)
            XCTAssertTrue(noCourse["course"] is NSNull)
            XCTAssertTrue(noCourse["course_accuracy"] is NSNull)
            XCTAssertEqual(noCourse["speed_accuracy"] as? Double, 1.25)
        }
        XCTAssertTrue(data(course: 360)["course"] is NSNull)
        XCTAssertTrue(data(course: 360)["course_accuracy"] is NSNull)
        XCTAssertTrue(data(altitude: .nan)["altitude"] is NSNull)
        for accuracy: Double? in [nil, -1, .infinity, .nan] {
            let unknown = data(courseAccuracy: accuracy, speedAccuracy: accuracy)
            XCTAssertTrue(unknown["course_accuracy"] is NSNull)
            XCTAssertTrue(unknown["speed_accuracy"] is NSNull)
            XCTAssertEqual(unknown["course"] as? Double, 42.5)
            XCTAssertEqual(unknown["speed"] as? Double, 2)
        }
    }
}
