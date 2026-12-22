import CoreLocation
import FeatureNavigation
import XCTest
@testable import StoriesUI

final class StoryVenueDistanceTests: XCTestCase {
    private let date = Date(timeIntervalSinceReferenceDate: 0)

    func testCoincidentCoordinatesIgnoreAltitude() throws {
        let coordinate = CLLocationCoordinate2D(latitude: 68, longitude: 179.75)
        let venue = CLLocation(coordinate: coordinate, altitude: 20, horizontalAccuracy: 1, verticalAccuracy: 1, timestamp: date)
        let result = UserLocationRequestResult.success(try XCTUnwrap(.init(
            latitude: coordinate.latitude, longitude: coordinate.longitude, accuracy: 3, altitude: 1020, altitudeAccuracy: 1, date: date)))
        XCTAssertEqual(try XCTUnwrap(storyVenueDistance(from: result, to: venue)), 0, accuracy: 0.000001)
    }

    func testAntimeridianDistanceMatchesCoreLocation() throws {
        let venue = CLLocation(latitude: 68, longitude: 179.75)
        let native = CLLocation(latitude: 68.5, longitude: -179.9)
        let result = UserLocationRequestResult.success(try XCTUnwrap(.init(
            latitude: 68.5, longitude: -179.9, accuracy: 3, date: date)))
        let distance = try XCTUnwrap(storyVenueDistance(from: result, to: venue))
        XCTAssertEqual(distance, venue.distance(from: native), accuracy: 0.000001)
        XCTAssertGreaterThan(distance, 50_000)
        XCTAssertLessThan(distance, 70_000)
    }

    func testUnsuccessfulResultsHaveNoDistance() {
        let venue = CLLocation(latitude: 68, longitude: 179.75)
        for result: UserLocationRequestResult in [.restricted, .notDetermined, .denied, .wifiRequired, .disabled] {
            XCTAssertNil(storyVenueDistance(from: result, to: venue), "\(result)")
        }
    }
}
