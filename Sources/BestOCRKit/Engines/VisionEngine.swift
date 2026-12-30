import Foundation

/// Apple Vision framework engine — one isolated process per page, always
/// available on macOS (spec §5.4: screenshots, quick single images, zh-Hant/ja).
/// Uses VNRecognizeTextRequest for the macOS-14 floor; deprecation warnings
/// under newer SDKs are accepted for M1.
public struct VisionEngine: OCREngine {
    public let id = "vision"
    public let family = EngineFamily.classical

    public var capabilities: EngineCapabilities {
        EngineCapabilities(outputLevel: .plainText,
                           languages: ["en", "zh-Hant", "zh-Hans", "ja"],
                           needsNetwork: false,
                           memoryClass: .light)
    }

    private let host: URL?
    private let timeout: TimeInterval

    public init() {
        host = VisionWorker.executable.withLock { $0 }
        timeout = VisionWorker.timeout(ProcessInfo.processInfo.environment)
    }

    init(worker: URL, timeout: TimeInterval) {
        self.host = worker
        self.timeout = timeout
    }

    public func probe() async -> EngineAvailability {
        .available   // OS framework — present on every supported macOS
    }

    /// Map request languages to Vision codes; default favours the user's
    /// zh-Hant/ja/en daily mix.
    static func visionLanguages(_ languages: [String]) -> [String] {
        guard !languages.isEmpty else { return ["zh-Hant", "ja", "en-US"] }
        return languages.map { $0 == "en" ? "en-US" : $0 }
    }

    public func recognize(_ request: OCRRequest) async throws -> OCRResult {
        var pageResults: [PageResult] = []
        for page in request.pages {
            let t0 = ProcessInfo.processInfo.systemUptime
            try Task.checkCancellation()
            let text: String
            do {
                text = try await VisionWorker.recognize(
                    page.url, languages: Self.visionLanguages(request.languages),
                    host: host, timeout: timeout)
            } catch {
                try Task.checkCancellation()
                let reason = error is Subprocess.TimeoutError
                    ? "timed out after \(timeout)s" : error.localizedDescription
                throw OCREngineError(engine: id, message: "page \(page.pageNumber): \(reason)")
            }
            try Task.checkCancellation()
            let seconds = ProcessInfo.processInfo.systemUptime - t0
            pageResults.append(PageResult(page: page.pageNumber, text: text,
                                          seconds: seconds,
                                          thermalState: HostInfo.thermalLabel(),
                                          degenerateFlagged: false))
        }
        let condition = ConditionTuple(model: "vision", quant: "n/a", dpi: request.dpi,
                                       docType: request.docType, platform: "vision",
                                       hardware: HostInfo.hardwareLabel(),
                                       instrument: BestOCRVersion.string,
                                       toolVersion: await resolveVersion().legacyToolVersion)
        return OCRResult(engineID: id, pages: pageResults, condition: condition)
    }

    /// Vision has no version of its own — it ships with the OS, so the OS
    /// version is the honest answer and it is `declared`, not probed.
    public func resolveVersion() async -> EngineVersion {
        let v = ProcessInfo.processInfo.operatingSystemVersion
        return .single("macOS", "\(v.majorVersion).\(v.minorVersion).\(v.patchVersion)",
                       resolution: .declared)
    }

}
