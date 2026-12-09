-- Current workshop and immutable revision evidence.
CREATE TABLE workshops (
    code TEXT PRIMARY KEY NOT NULL
        CHECK (length(code) BETWEEN 1 AND 60),
    revision INTEGER NOT NULL DEFAULT 1
        CHECK (revision >= 1),
    withdrawn INTEGER NOT NULL DEFAULT 0
        CHECK (withdrawn IN (0, 1)),
    topic TEXT NOT NULL CHECK (topic IN ('seedlings', 'planters', 'journal')),
    start INTEGER NOT NULL CHECK (start BETWEEN 0 AND 1000000),
    close INTEGER NOT NULL CHECK (close BETWEEN 0 AND 1000000),
    places INTEGER NOT NULL CHECK (places BETWEEN 1 AND 1000),
    enrolled INTEGER NOT NULL CHECK (enrolled BETWEEN 0 AND 1000),
    waitlisted INTEGER NOT NULL CHECK (waitlisted BETWEEN 0 AND 1000),
    room TEXT NOT NULL CHECK (length(room) BETWEEN 1 AND 500)
);
CREATE INDEX workshops_lookup
    ON workshops (topic, withdrawn, code);
CREATE TABLE workshops_revisions (
    code TEXT NOT NULL
        REFERENCES workshops(code),
    revision INTEGER NOT NULL CHECK (revision >= 1),
    actor_role TEXT NOT NULL
        CHECK (actor_role IN ('admin','operator','viewer')),
    action TEXT NOT NULL
        CHECK (action IN ('registered', 'revised', 'withdrawn')),
    snapshot TEXT NOT NULL,
    recorded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (code, revision)
);
CREATE TRIGGER workshops_revision_increments
BEFORE UPDATE ON workshops
FOR EACH ROW
WHEN NEW.revision <> OLD.revision + 1 OR NEW.code <> OLD.code
BEGIN
    SELECT RAISE(ABORT, 'invalid revision step');
END;
CREATE TRIGGER workshops_no_restore_on_update
BEFORE UPDATE ON workshops
FOR EACH ROW
WHEN OLD.withdrawn = 1
BEGIN
    SELECT RAISE(ABORT, 'withdrawn references are read-only');
END;
