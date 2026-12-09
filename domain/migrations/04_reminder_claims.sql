-- Current reminder-claim and immutable revision evidence.
CREATE TABLE reminder_claims (
    code TEXT PRIMARY KEY NOT NULL
        CHECK (length(code) BETWEEN 1 AND 60),
    revision INTEGER NOT NULL DEFAULT 1
        CHECK (revision >= 1),
    withdrawn INTEGER NOT NULL DEFAULT 0
        CHECK (withdrawn IN (0, 1)),
    family_round TEXT NOT NULL UNIQUE CHECK (length(family_round) BETWEEN 1 AND 500),
    contact TEXT NOT NULL REFERENCES contact_rounds(code) CHECK (length(contact) BETWEEN 1 AND 500),
    campaign TEXT NOT NULL REFERENCES trial_cards(code) CHECK (length(campaign) BETWEEN 1 AND 500),
    assigned_arm TEXT NOT NULL CHECK (assigned_arm IN ('variant', 'baseline')),
    trial_seen INTEGER NOT NULL CHECK (trial_seen BETWEEN 1 AND 1000000),
    workshop_seen INTEGER NOT NULL CHECK (workshop_seen BETWEEN 1 AND 1000000),
    issued_at INTEGER NOT NULL CHECK (issued_at BETWEEN 0 AND 1000000)
);
CREATE INDEX reminder_claims_lookup
    ON reminder_claims (family_round, withdrawn, code);
CREATE TABLE reminder_claims_revisions (
    code TEXT NOT NULL
        REFERENCES reminder_claims(code),
    revision INTEGER NOT NULL CHECK (revision >= 1),
    actor_role TEXT NOT NULL
        CHECK (actor_role IN ('admin','operator','viewer')),
    action TEXT NOT NULL
        CHECK (action IN ('registered', 'revised', 'withdrawn')),
    snapshot TEXT NOT NULL,
    recorded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (code, revision)
);
CREATE TRIGGER reminder_claims_revision_increments
BEFORE UPDATE ON reminder_claims
FOR EACH ROW
WHEN NEW.revision <> OLD.revision + 1 OR NEW.code <> OLD.code
BEGIN
    SELECT RAISE(ABORT, 'invalid revision step');
END;
CREATE TRIGGER reminder_claims_no_restore_on_update
BEFORE UPDATE ON reminder_claims
FOR EACH ROW
WHEN OLD.withdrawn = 1
BEGIN
    SELECT RAISE(ABORT, 'withdrawn references are read-only');
END;
