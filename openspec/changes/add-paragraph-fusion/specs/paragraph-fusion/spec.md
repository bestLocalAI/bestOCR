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
