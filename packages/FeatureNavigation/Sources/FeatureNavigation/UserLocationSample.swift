public typealias UserLocationSample = (
    latitude: Double, longitude: Double, altitude: Double,
    horizontalAccuracy: Double, verticalAccuracy: Double,
    course: Double, speed: Double, courseAccuracy: Double?, speedAccuracy: Double?
)

public enum UserLocationRequestResult {
    case success(UserLocationSample)
    case restricted, notDetermined, denied, wifiRequired, disabled
}
