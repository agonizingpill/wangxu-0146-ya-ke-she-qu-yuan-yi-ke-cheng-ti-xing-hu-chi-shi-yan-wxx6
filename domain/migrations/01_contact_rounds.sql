-- Current contact-round and immutable revision evidence.
CREATE TABLE contact_rounds (
    code TEXT PRIMARY KEY NOT NULL
        CHECK (length(code) BETWEEN 1 AND 60),
    revision INTEGER NOT NULL DEFAULT 1
        CHECK (revision >= 1),
    withdrawn INTEGER NOT NULL DEFAULT 0
        CHECK (withdrawn IN (0, 1)),
    family TEXT NOT NULL CHECK (length(family) BETWEEN 1 AND 500),
    consent INTEGER NOT NULL CHECK (consent IN (0, 1)),
    round_key TEXT NOT NULL CHECK (length(round_key) BETWEEN 1 AND 500),
    preferred TEXT NOT NULL CHECK (preferred IN ('seedlings', 'planters', 'journal')),
    last_reminder_at INTEGER NOT NULL CHECK (last_reminder_at BETWEEN 0 AND 1000000),
    quiet_minutes INTEGER NOT NULL CHECK (quiet_minutes BETWEEN 0 AND 1000000),
    channel TEXT NOT NULL CHECK (channel IN ('text', 'notice-board'))
);
CREATE INDEX contact_rounds_lookup
    ON contact_rounds (family, withdrawn, code);
CREATE TABLE contact_rounds_revisions (
    code TEXT NOT NULL
        REFERENCES contact_rounds(code),
    revision INTEGER NOT NULL CHECK (revision >= 1),
    actor_role TEXT NOT NULL
        CHECK (actor_role IN ('admin','operator','viewer')),
    action TEXT NOT NULL
        CHECK (action IN ('registered', 'revised', 'withdrawn')),
    snapshot TEXT NOT NULL,
    recorded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (code, revision)
);
CREATE TRIGGER contact_rounds_revision_increments
BEFORE UPDATE ON contact_rounds
FOR EACH ROW
WHEN NEW.revision <> OLD.revision + 1 OR NEW.code <> OLD.code
BEGIN
    SELECT RAISE(ABORT, 'invalid revision step');
END;
CREATE TRIGGER contact_rounds_no_restore_on_update
BEFORE UPDATE ON contact_rounds
FOR EACH ROW
WHEN OLD.withdrawn = 1
BEGIN
    SELECT RAISE(ABORT, 'withdrawn references are read-only');
END;
