import CoreLocation
import FeatureNavigation
import LoomCore
import MapKit
import SwiftSignalKit
import XCTest
@testable import FeatureScreensUI

final class LocationLoomScreensTests: XCTestCase {
    func testNavigationRequestPreservesLocationAndMapsEachFailure() {
        let coordinate = CLLocationCoordinate2D(latitude: 37.5, longitude: -122.25)
        let date = Date(timeIntervalSinceReferenceDate: 0)
        let location: CLLocation
        let courseAccuracy: Double?, speedAccuracy: Double?
        if #available(macOS 10.15.4, *) {
            location = CLLocation(coordinate: coordinate, altitude: -8, horizontalAccuracy: 11, verticalAccuracy: 4,
                                  course: 124, courseAccuracy: 0.5, speed: 3, speedAccuracy: 0.75, timestamp: date)
            courseAccuracy = 0.5
            speedAccuracy = 0.75
        } else {
            location = CLLocation(coordinate: coordinate, altitude: -8, horizontalAccuracy: 11, verticalAccuracy: 4,
                                  course: 124, speed: 3, timestamp: date)
            courseAccuracy = nil
            if #available(macOS 10.15, *) { speedAccuracy = location.speedAccuracy } else { speedAccuracy = nil }
        }
        var delivered: UserLocationSample?
        LocationNavigation.navigationResults(from: .single(.success(location))).start(next: { if case let .success(loc) = $0 { delivered = loc } }).dispose()
        XCTAssertEqual(delivered?.latitude, coordinate.latitude)
        XCTAssertEqual(delivered?.longitude, coordinate.longitude)
        XCTAssertEqual(delivered?.altitude, -8)
        XCTAssertEqual(delivered?.horizontalAccuracy, 11)
        XCTAssertEqual(delivered?.verticalAccuracy, 4)
        XCTAssertEqual(delivered?.course, 124)
        XCTAssertEqual(delivered?.speed, 3)
        XCTAssertEqual(delivered?.courseAccuracy, courseAccuracy)
        XCTAssertEqual(delivered?.speedAccuracy, speedAccuracy)

        for failure: UserLocationError in [.restricted, .notDetermined, .denied, .wifiRequired, .disabled] {
            var emitted = false
            LocationNavigation.navigationResults(from: .fail(failure)).start(next: { result in
                emitted = true
                switch (failure, result) {
                case (.restricted, .restricted), (.notDetermined, .notDetermined), (.denied, .denied), (.wifiRequired, .wifiRequired), (.disabled, .disabled): break
                default: XCTFail("Unexpected navigation result for \(failure)")
                }
            }).dispose()
            XCTAssertTrue(emitted)
        }
    }

    func testPickerHelpersPlacemarkAndMapFocus() {
        let coord = CLLocationCoordinate2D(latitude: 37.7955, longitude: -122.3937), rec = coord.loomValue
        XCTAssertEqual(rec, .record(["latitude": .double(37.7955), "longitude": .double(-122.3937)]))
        XCTAssertEqual(CLLocationCoordinate2D(loomValue: rec), coord)
        for invalid: Value in [.record(["latitude": .double(0), "longitude": .double(181)]), .record(["latitude": .double(91), "longitude": .double(0)]), .null] {
            XCTAssertNil(CLLocationCoordinate2D(loomValue: invalid))
        }
        XCTAssertEqual([SelectLocationDestination.chat, .business(nil), .select, .story(nil)].map(\.loomName), ["chat", "business", "select", "story"])

        let full = ReverseGeocodedPlacemark(street: "1 Main St", city: "Town", country: "Land", countryCode: "LD", state: "ST")
        XCTAssertEqual(full.fullAddress, "1 Main St, Town, Land")
        XCTAssertEqual(ReverseGeocodedPlacemark(street: nil, city: "Town", country: nil, countryCode: nil, state: nil).fullAddress, "Town")
        XCTAssertEqual(ReverseGeocodedPlacemark(street: nil, city: nil, country: nil, countryCode: nil, state: nil).fullAddress, "")

        let map = MKMapView(frame: NSRect(x: 0, y: 0, width: 300, height: 300))
        map.focus(CLLocationCoordinate2D(latitude: 10, longitude: 20))
        XCTAssertEqual(map.region.center.latitude, 10, accuracy: 0.01); XCTAssertEqual(map.region.center.longitude, 20, accuracy: 0.01)
    }
}
