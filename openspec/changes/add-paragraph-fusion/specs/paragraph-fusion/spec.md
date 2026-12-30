## Purpose

Combine native PDF words with locally recognized layout while retaining the evidence for every decision on the original page.

## ADDED Requirements

### Requirement: Route by original page identity

The trial SHALL preserve selected page numbers and SHALL NOT call OCR for direct pages.

#### Scenario: Sparse and multi-column pages

- **WHEN** a short usable page and a two-column text page are selected
- **THEN** only the two-column page requests OCR and both upstream and effective routes are recorded

### Requirement: Preserve source coverage

The system SHALL align contiguous paragraphs monotonically, retain native words and expose conflict provenance.

#### Scenario: Omission, repetition or unmatched structure

- **WHEN** OCR omits a title, repeats a paragraph or supplies an unverified table
- **THEN** every native block survives exactly once and unpaired OCR stays out of the transcript

#### Scenario: Verified structure

- **WHEN** a table or displayed formula matches its native region
- **THEN** its OCR markup remains intact

### Requirement: Local recognition

The opt-in VLM path SHALL use loopback only and preserve runtime and model identity.

#### Scenario: Missing OCR

- **WHEN** local recognition fails without a usable native layer
- **THEN** incomplete output cannot be delivered as complete

### Requirement: Column reading order

The extractor SHALL use repeated geometric evidence for a gutter and keep a column-local formula, heading or table within its own column.

#### Scenario: Staggered text and local structures

- **WHEN** the baselines are offset or a fraction interrupts one column
- **THEN** each side reads top to bottom, left before right, until a spanning object starts a new band

### Requirement: Paragraph match evidence

The worker SHALL require evidence in each constituent block of a match and preserve the original OCR block IDs when normalizing column order.

#### Scenario: Reversed columns

- **WHEN** a complete contiguous OCR region maps uniquely to both native columns and preserves order within each column
- **THEN** align it in geometric order and flag the repaired items for review without renumbering the original OCR blocks

#### Scenario: Wrong short paragraph

- **WHEN** a short paragraph fails the similarity threshold next to an exact long paragraph
- **THEN** the longer match cannot conceal the error and the unmatched native paragraph is retained for review

### Requirement: Formula verification

The worker SHALL verify case, operators, script attachment and fraction groups before transferring display or inline markup.

#### Scenario: Different script scope

- **WHEN** the native equation contains x₁₂ and OCR supplies x_12
- **THEN** keep the native equation for review, accepting x_{12} only when the rest of the equation also matches

### Requirement: Table cell evidence

The worker SHALL use native ruled cell boundaries to compare the full grid and retain the original line IDs for each assignable cell.

#### Scenario: Literal separator and wrapped label

- **WHEN** a PDF cell contains a pipe or wraps onto another line
- **THEN** only OCR markup preserving the same grid and cell contents can replace the native table

#### Scenario: Ambiguous cell or conflicting value

- **WHEN** a merged position appears as a blank, a script loses its position or the table reader disagrees with its assigned source lines
- **THEN** keep the native table for review, retain both readings on a text mismatch and exclude unverified OCR

### Requirement: Protect uncertain token and structure alignments

The worker SHALL preserve native text on tied assignments or actual token loss. A plain-text witness SHALL be distinguished from original OCR markup.

#### Scenario: Incompatible granularity

- **WHEN** one native group of 48 numbered physical lines is paired with eight exact paragraphs
- **THEN** the seven supported paragraph boundaries are projected once, without adding words or retaining margin line numbers

#### Scenario: Evidence from a different position

- **WHEN** a compound word or an inline expression is repeated in another position
- **THEN** a match elsewhere must not authorize changing the current occurrence

#### Scenario: Conflicting cells or symbols

- **WHEN** an OCR table has a changed count, a sign differs, or two different native values overlap
- **THEN** the affected structure is not accepted and the review record preserves the original evidence

#### Scenario: Noncontiguous selection

- **WHEN** the caller explicitly selects original pages 4 and 2
- **THEN** only pages 2 and 4 are delivered in document order, and an incomplete selection fails before recognition

### Requirement: Versioned document interchange

The Python and Swift trial CLIs SHALL publish bestocr.document v2 alongside the existing Markdown and audit for a complete selection. Each ordered block SHALL map to its original page, audit item and Unicode scalar range.

#### Scenario: Multiple paragraphs and sparse pages

- **WHEN** one alignment item spans several paragraphs on a selected page
- **THEN** each paragraph gets a page-local ID and range, shares the same evidence index and reconstructs the exact reading text

#### Scenario: Verified structure and fallback

- **WHEN** a display formula or table cannot be verified
- **THEN** keep the original text with review reasons and omit structured LaTeX and cells

#### Scenario: Incomplete scan

- **WHEN** any requested scan lacks a usable transcript
- **THEN** neither a standard document nor a Markdown transcript is delivered

### Requirement: Unambiguous interpretation

Readers SHALL verify the original canonical bytes and reject inconsistent fields. Only explicit block-local Unicode scalar intervals SHALL designate inline math.

#### Scenario: Reject ambiguous encodings and conflicting representations

- **WHEN** a key repeats, a number has an alternate spelling, or a derived table, formula, range or review flag contradicts the document
- **THEN** the reader rejects the complete document without guessing or silently repairing a field

#### Scenario: Preserve repeated literal text

- **WHEN** only the second of two identical strings is a verified formula
- **THEN** only the second interval is math and the first remains literal text
