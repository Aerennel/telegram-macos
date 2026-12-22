import CoreLocation
import FeatureNavigation
import XCTest
@testable import StoriesUI

final class StoryVenueDistanceTests: XCTestCase {
    func testVenueDistanceMatchesNativeLocationForCoincidentAndDatelineCoordinates() {
        let venue = CLLocation(latitude: 68, longitude: 179.75)
        for coordinate in [venue.coordinate, CLLocationCoordinate2D(latitude: 68.5, longitude: -179.9)] {
            let original = CLLocation(coordinate: coordinate, altitude: 1000, horizontalAccuracy: 7, verticalAccuracy: 3,
                                      timestamp: Date(timeIntervalSinceReferenceDate: 0))
            let sample = UserLocationSample(latitude: coordinate.latitude, longitude: coordinate.longitude, altitude: original.altitude,
                                            horizontalAccuracy: 7, verticalAccuracy: 3, course: -1, speed: -1, courseAccuracy: nil, speedAccuracy: nil)
            XCTAssertEqual(storyVenueDistance(from: sample, to: venue), venue.distance(from: original), accuracy: 0.000001)
        }
    }
}
