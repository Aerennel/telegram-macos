import FeatureNavigation
import Foundation

func webAppLocationData(_ location: UserLocationSample) -> [String: Any] {
    guard (-90...90).contains(location.latitude), (-180...180).contains(location.longitude),
          location.horizontalAccuracy.isFinite, location.horizontalAccuracy >= 0 else {
        return ["available": false]
    }
    func nonnegative(_ value: Double?) -> Any {
        guard let value, value.isFinite, value >= 0 else { return NSNull() }
        return value
    }
    let hasCourse = (0..<360).contains(location.course)
    let hasSpeed = location.speed.isFinite && location.speed >= 0
    return [
        "available": true,
        "latitude": location.latitude,
        "longitude": location.longitude,
        "altitude": location.verticalAccuracy.isFinite && location.verticalAccuracy >= 0 && location.altitude.isFinite ? location.altitude as Any : NSNull(),
        "course": hasCourse ? location.course as Any : NSNull(),
        "speed": nonnegative(location.speed),
        "horizontal_accuracy": location.horizontalAccuracy,
        "vertical_accuracy": nonnegative(location.verticalAccuracy),
        "course_accuracy": nonnegative(hasCourse ? location.courseAccuracy : nil),
        "speed_accuracy": nonnegative(hasSpeed ? location.speedAccuracy : nil)
    ]
}
