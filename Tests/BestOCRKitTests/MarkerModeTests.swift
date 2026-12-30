import Foundation
import Testing
@testable import BestOCRKit

struct MarkerModeTests {
    /// The fake CLI puts the actual argv in its rendered text. The adapter
    /// must report that same setting without ever launching an installed model.
    @Test(arguments: ["", "  ", "fast", "balanced", " accurate "])
    func adapterReportsTheSettingUsedForMetadataAndEvidence(setting: String) throws {
        guard let python = AdapterProtocolV1.locatePython() else {
            print("SKIP: no python3 to drive the marker adapter")
            return
        }
        let dir = try Fixtures.tempDir()
        defer { try? FileManager.default.removeItem(at: dir) }
        let cli = dir.appendingPathComponent("marker_single")
        try #"""
        #!/bin/sh
        case "$#" in
          5) actual=omitted ;;
          7) [ "$6" = --mode ] || exit 2; actual="$7" ;;
          *) exit 3 ;;
        esac
        echo '{"children":[{"children":[{"block_type":"Text","html":"<p>'"$actual"'</p>"}]}]}' > "$5/page.json"
        """#.write(to: cli, atomically: true, encoding: .utf8)
        try FileManager.default.setAttributes([.posixPermissions: 0o755], ofItemAtPath: cli.path)
        let script = dir.appendingPathComponent("adapter.py")
        let setup = """
        import os
        os.environ["PATH"] = os.path.dirname(__file__)
        os.environ["BESTOCR_MARKER_MODE"] = "\(setting)"

        """
        try (setup + DocumentAdapterScripts.marker).write(to: script, atomically: true, encoding: .utf8)
        let result = try DocumentPipelineEngine.marker().perPageResult(
            python: python, script: script, request: DocumentPipelineEngineTests.request(pageNumbers: [2]))
        let trimmed = setting.trimmingCharacters(in: .whitespaces)
        let expected = trimmed.isEmpty ? "device-default" : trimmed
        #expect(result.text == (trimmed.isEmpty ? "omitted" : trimmed))
        let meta = try JSONEncoder().encode(result)
        let json = try JSONSerialization.jsonObject(with: meta) as? [String: Any]
        let condition = try #require(json?["condition"] as? [String: Any])
        #expect(condition["marker_mode"] as? String == expected)
        let log = RunLogEntry(from: result, input: "a.png", output: "a.md")
        let roundTrip = try JSONDecoder().decode(RunLogEntry.self, from: JSONEncoder().encode(log))
        #expect(EvidenceIngest.rows(from: roundTrip).first?.condition.markerMode == expected)
        let ensemble = RunLogEntry(consensusOf: [result.engineID: result], input: "a.png", output: "a.md")
        #expect(ensemble.condition.markerMode == expected)
    }

    @Test func oneRunCannotCarryTwoModes() throws {
        guard let python = AdapterProtocolV1.locatePython() else {
            print("SKIP: no python3 to drive the marker adapter")
            return
        }
        let dir = try Fixtures.tempDir()
        defer { try? FileManager.default.removeItem(at: dir) }
        let script = dir.appendingPathComponent("adapter.py")
        try #"""
        import json, sys
        print(json.dumps({"protocol": 1, "marker_mode": "fast" if sys.argv[3].endswith("1.png") else "accurate",
                          "pages": [{"page": 1, "text": ""}], "blocks": []}))
        """#.write(to: script, atomically: true, encoding: .utf8)
        let request = DocumentPipelineEngineTests.request(pageNumbers: [1, 2])
        #expect(throws: OCREngineError.self) {
            try DocumentPipelineEngine.marker().perPageResult(python: python, script: script, request: request)
        }
    }

    @Test func recommendationsAndPriorsDoNotPoolModesOrUnknownHistory() throws {
        func row(_ mode: String?, value: Double) -> EvidenceRow {
            let condition = ConditionTuple(model: "marker", quant: "n/a", dpi: 150,
                                           docType: "paper", platform: "python", hardware: "test",
                                           instrument: "test", markerMode: mode)
            return EvidenceRow(estimand: "quality.word_recall", value: value, condition: condition,
                               tier: "T2", source: mode ?? "legacy")
        }
        let legacy = try JSONEncoder().encode(row(nil, value: 1))
        #expect(!String(decoding: legacy, as: UTF8.self).contains("marker_mode"))
        let store = EvidenceStore(rows: [
            try JSONDecoder().decode(EvidenceRow.self, from: legacy),
            row("fast", value: 0.9), row("accurate", value: 0.8), row("device-default", value: 0.7),
        ])
        let registry = EngineRegistry(engines: [DocumentPipelineEngine.marker()])
        func recommend(_ env: [String: String]) -> Recommendation {
            Recommender.recommend(workload: WorkloadSpec(docType: "paper", documentClass: .multiColumn),
                                  registry: registry, evidence: store, environment: env)
        }
        #expect(recommend([:]).citations == ["device-default"])
        #expect(recommend(["BESTOCR_MARKER_MODE": " accurate "]).citations == ["accurate"])
        #expect(recommend(["BESTOCR_MARKER_MODE": "balanced"]).mode == .evidencePending)
        let prior = PriorWeightedAdjudicator.fromEvidence(store, engineIDs: ["doc.marker"], markerMode: "accurate")
        #expect(prior.prior["doc.marker"] == 0.8)
        let unknown = PriorWeightedAdjudicator.fromEvidence(store, engineIDs: ["doc.marker"])
        #expect(unknown.assumedEngines == ["doc.marker"])
    }
}
