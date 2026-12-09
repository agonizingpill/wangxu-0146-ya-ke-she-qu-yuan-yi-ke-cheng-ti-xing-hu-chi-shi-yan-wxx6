-- Current trial-card and immutable revision evidence.
CREATE TABLE trial_cards (
    code TEXT PRIMARY KEY NOT NULL
        CHECK (length(code) BETWEEN 1 AND 60),
    revision INTEGER NOT NULL DEFAULT 1
        CHECK (revision >= 1),
    withdrawn INTEGER NOT NULL DEFAULT 0
        CHECK (withdrawn IN (0, 1)),
    layer TEXT NOT NULL CHECK (length(layer) BETWEEN 1 AND 500),
    topic TEXT NOT NULL CHECK (topic IN ('seedlings', 'planters', 'journal')),
    workshop TEXT NOT NULL REFERENCES workshops(code) CHECK (length(workshop) BETWEEN 1 AND 500),
    priority INTEGER NOT NULL CHECK (priority BETWEEN 0 AND 100),
    variant TEXT NOT NULL CHECK (length(variant) BETWEEN 1 AND 500),
    baseline TEXT NOT NULL CHECK (length(baseline) BETWEEN 1 AND 500),
    enabled_until INTEGER NOT NULL CHECK (enabled_until BETWEEN 1 AND 1000000),
    variant_bp INTEGER NOT NULL CHECK (variant_bp BETWEEN 0 AND 10000),
    salt TEXT NOT NULL CHECK (length(salt) BETWEEN 1 AND 500)
);
CREATE INDEX trial_cards_lookup
    ON trial_cards (layer, withdrawn, code);
CREATE TABLE trial_cards_revisions (
    code TEXT NOT NULL
        REFERENCES trial_cards(code),
    revision INTEGER NOT NULL CHECK (revision >= 1),
    actor_role TEXT NOT NULL
        CHECK (actor_role IN ('admin','operator','viewer')),
    action TEXT NOT NULL
        CHECK (action IN ('registered', 'revised', 'withdrawn')),
    snapshot TEXT NOT NULL,
    recorded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (code, revision)
);
CREATE TRIGGER trial_cards_revision_increments
BEFORE UPDATE ON trial_cards
FOR EACH ROW
WHEN NEW.revision <> OLD.revision + 1 OR NEW.code <> OLD.code
BEGIN
    SELECT RAISE(ABORT, 'invalid revision step');
END;
CREATE TRIGGER trial_cards_no_restore_on_update
BEFORE UPDATE ON trial_cards
FOR EACH ROW
WHEN OLD.withdrawn = 1
BEGIN
    SELECT RAISE(ABORT, 'withdrawn references are read-only');
END;
