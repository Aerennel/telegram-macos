import Foundation
import XCTest

// CI-only supplemental check. Copied into each test target only AFTER its
// pristine unfiltered run; not a production change or a shipped test case.
final class HiddenSpaceFixtureProbe: XCTestCase {
    private func root(of test: XCTestCase) throws -> URL {
        var current: Mirror? = Mirror(reflecting: test)
        while let mirror = current {
            if let raw = mirror.children.first(where: { $0.label == "root" })?.value {
                let value = Mirror(reflecting: raw)
                if value.displayStyle == .optional {
                    return try XCTUnwrap(value.children.first?.value as? URL)
                }
                return try XCTUnwrap(raw as? URL)
            }
            current = mirror.superclassMirror
        }
        throw NSError(domain: "HiddenSpaceFixtureProbe", code: 1)
    }

    func testFreshRootsPreparationAndTeardown() throws {
        let cases: [(XCTestCase.Type, String, String)] = [
            (HiddenSpaceGateTests.self, "HiddenSpaceGateTests", "prepared"),
            (HiddenSpaceKnownAnswerTests.self, "HiddenSpaceKnownAnswerTests", "empty"),
            (HiddenSpaceSealedTests.self, "HiddenSpaceSealedTests", "absent"),
            (HiddenSpaceStoreTests.self, "HiddenSpaceTests", "absent"),
            (HiddenSpaceUniformSlotsTests.self, "HiddenSpaceUniformSlotsTests", "prepared")
        ]
        let files = FileManager.default
        var paths = Set<String>()
        for (type, prefix, state) in cases {
            var live: [XCTestCase] = []
            defer { for test in live { try? test.tearDownWithError() } }
            var roots: [URL] = []
            for _ in 0..<2 {
                let test = type.init(name: "fixture-probe", testClosure: { _ in })
                try test.setUpWithError()
                live.append(test)
                let root = try self.root(of: test)
                let name = root.lastPathComponent
                XCTAssertEqual(root.standardizedFileURL,
                    files.temporaryDirectory.appendingPathComponent(name, isDirectory: true).standardizedFileURL)
                XCTAssertTrue(name.hasPrefix(prefix + "-"))
                XCTAssertNotNil(UUID(uuidString: String(name.dropFirst(prefix.count + 1))))
                XCTAssertTrue(paths.insert(root.path).inserted, "fixture reused a root")
                switch state {
                case "prepared":
                    XCTAssertTrue(files.fileExists(atPath: root.appendingPathComponent("header").path))
                case "empty":
                    XCTAssertEqual(try files.contentsOfDirectory(atPath: root.path), [])
                default:
                    XCTAssertFalse(files.fileExists(atPath: root.path))
                    try files.createDirectory(at: root, withIntermediateDirectories: false)
                }
                try Data([42]).write(to: root.appendingPathComponent("fixture-probe-marker"))
                roots.append(root)
            }
            try live[0].tearDownWithError()
            XCTAssertFalse(files.fileExists(atPath: roots[0].path))
            XCTAssertEqual(try Data(contentsOf: roots[1].appendingPathComponent("fixture-probe-marker")), Data([42]))
            try live[1].tearDownWithError()
            XCTAssertFalse(files.fileExists(atPath: roots[1].path))
            live.removeAll()
        }
        XCTAssertEqual(paths.count, 10)
    }
}
