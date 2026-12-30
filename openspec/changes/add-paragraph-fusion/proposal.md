## Why

Line consensus duplicates material when one informant yields lines and another yields paragraphs. Issue #83 asks for conservative page-local fusion with auditable choices.

## What Changes

Add an opt-in Swift executable backed by a local worker, a condition-aware synthetic evaluation, and optional OCR skill routing. Keep the current consensus path and evidence store unchanged.

## Non-Goals

Do not replace production engine routing or claim completion of #80 or #82. No cloud OCR, downloaded models or confidential inputs.

## Capabilities

### New Capabilities

- paragraph-fusion

### Modified Capabilities

(none)

## Impact

- Sources/BestOCRKit/Fusion/ParagraphFusionBridge.swift
- Sources/bestocr-fuse/ParagraphFusionCLI.swift
- Tests/BestOCRKitTests/ParagraphFusionBridgeTests.swift
- tools/paragraph-fusion/
- plugins/bestocr/skills/ocr/SKILL.md
- Package.swift
