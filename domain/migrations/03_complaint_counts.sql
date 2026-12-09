-- Current complaint-count and immutable revision evidence.
CREATE TABLE complaint_counts (
    code TEXT PRIMARY KEY NOT NULL
        CHECK (length(code) BETWEEN 1 AND 60),
    revision INTEGER NOT NULL DEFAULT 1
        CHECK (revision >= 1),
    withdrawn INTEGER NOT NULL DEFAULT 0
        CHECK (withdrawn IN (0, 1)),
    trial TEXT NOT NULL REFERENCES trial_cards(code) CHECK (length(trial) BETWEEN 1 AND 500),
    source TEXT NOT NULL CHECK (length(source) BETWEEN 1 AND 500),
    clock INTEGER NOT NULL CHECK (clock BETWEEN 0 AND 1000000),
    delivered INTEGER NOT NULL CHECK (delivered BETWEEN 1 AND 1000000),
    duplicate_reports INTEGER NOT NULL CHECK (duplicate_reports BETWEEN 0 AND 1000000),
    blocks INTEGER NOT NULL CHECK (blocks BETWEEN 0 AND 1000000)
);
CREATE INDEX complaint_counts_lookup
    ON complaint_counts (trial, withdrawn, code);
CREATE TABLE complaint_counts_revisions (
    code TEXT NOT NULL
        REFERENCES complaint_counts(code),
    revision INTEGER NOT NULL CHECK (revision >= 1),
    actor_role TEXT NOT NULL
        CHECK (actor_role IN ('admin','operator','viewer')),
    action TEXT NOT NULL
        CHECK (action IN ('registered', 'revised', 'withdrawn')),
    snapshot TEXT NOT NULL,
    recorded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (code, revision)
);
CREATE TRIGGER complaint_counts_revision_increments
BEFORE UPDATE ON complaint_counts
FOR EACH ROW
WHEN NEW.revision <> OLD.revision + 1 OR NEW.code <> OLD.code
BEGIN
    SELECT RAISE(ABORT, 'invalid revision step');
END;
CREATE TRIGGER complaint_counts_no_restore_on_update
BEFORE UPDATE ON complaint_counts
FOR EACH ROW
WHEN OLD.withdrawn = 1
BEGIN
    SELECT RAISE(ABORT, 'withdrawn references are read-only');
END;
