-- Signed delivery receipts (回单) for the seedling course.
-- Receipts of one group share a continuous serial space; every ten consecutive
-- serials form one batch of ten households, and a household appears at most
-- once in a group so different batches never overlap.
CREATE TABLE receipts (
    code TEXT PRIMARY KEY NOT NULL
        CHECK (length(code) BETWEEN 1 AND 60),
    revision INTEGER NOT NULL DEFAULT 1
        CHECK (revision >= 1),
    withdrawn INTEGER NOT NULL DEFAULT 0
        CHECK (withdrawn IN (0, 1)),
    group_code TEXT NOT NULL CHECK (length(group_code) BETWEEN 1 AND 60),
    batch_no INTEGER NOT NULL CHECK (batch_no BETWEEN 1 AND 100000),
    seq INTEGER NOT NULL CHECK (seq BETWEEN 1 AND 1000000),
    position INTEGER NOT NULL CHECK (position BETWEEN 1 AND 10),
    family TEXT NOT NULL CHECK (length(family) BETWEEN 1 AND 500),
    trial TEXT NOT NULL REFERENCES trial_cards(code) CHECK (length(trial) BETWEEN 1 AND 60),
    clock INTEGER NOT NULL CHECK (clock BETWEEN 0 AND 1000000),
    delivered INTEGER NOT NULL DEFAULT 1 CHECK (delivered IN (0, 1)),
    disturbed INTEGER NOT NULL DEFAULT 0 CHECK (disturbed IN (0, 1)),
    UNIQUE (group_code, seq),
    UNIQUE (group_code, batch_no, position),
    UNIQUE (group_code, family)
);
CREATE INDEX receipts_lookup
    ON receipts (trial, withdrawn, clock);
CREATE INDEX receipts_group_lookup
    ON receipts (group_code, withdrawn, batch_no, seq);
CREATE TABLE receipts_revisions (
    code TEXT NOT NULL
        REFERENCES receipts(code),
    revision INTEGER NOT NULL CHECK (revision >= 1),
    actor_role TEXT NOT NULL
        CHECK (actor_role IN ('admin','operator','viewer')),
    action TEXT NOT NULL
        CHECK (action IN ('registered', 'revised', 'withdrawn')),
    snapshot TEXT NOT NULL,
    recorded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (code, revision)
);
CREATE TRIGGER receipts_revision_increments
BEFORE UPDATE ON receipts
FOR EACH ROW
WHEN NEW.revision <> OLD.revision + 1 OR NEW.code <> OLD.code
BEGIN
    SELECT RAISE(ABORT, 'invalid revision step');
END;
CREATE TRIGGER receipts_no_restore_on_update
BEFORE UPDATE ON receipts
FOR EACH ROW
WHEN OLD.withdrawn = 1
BEGIN
    SELECT RAISE(ABORT, 'withdrawn references are read-only');
END;
