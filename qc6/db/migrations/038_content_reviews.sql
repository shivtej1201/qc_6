-- (038) Content quality: a person's review of a spelling, grammar, punctuation or language finding, and its history
-- (qc6.content_review). Additive: two new tables, no existing table or column changes.
--
-- issue_key identifies the finding across checks: page, rule, original text, element and occurrence on the page
-- (qc6.content_report.issue_key), so a decision stays with the same text in later checks.
--
-- state: detected -> under_review -> approved -> fixed -> revalidated; rejected and false_positive close it;
-- reopened when a fixed finding is found again. Only a check that analysed the page again can move fixed to
-- revalidated (the finding gone, the original text gone, the approved correction present).
--
-- Rollback: DROP TABLE IF EXISTS content_review_history; DROP TABLE IF EXISTS content_reviews;
CREATE TABLE IF NOT EXISTS content_reviews (
    id                  BIGSERIAL PRIMARY KEY,
    site_id             BIGINT NOT NULL REFERENCES sites(id) ON DELETE CASCADE,
    issue_key           TEXT NOT NULL CHECK (issue_key ~ '^[0-9a-f]{20}$'),
    state               TEXT NOT NULL CHECK (state IN ('detected', 'under_review', 'approved', 'fixed', 'revalidated',
                                                       'rejected', 'false_positive', 'reopened')),
    rule                TEXT NOT NULL DEFAULT '' CHECK (length(rule) <= 60),
    page_url            TEXT NOT NULL DEFAULT '' CHECK (length(page_url) <= 2100),
    original            TEXT NOT NULL DEFAULT '' CHECK (length(original) <= 600),
    suggestion          TEXT NOT NULL DEFAULT '' CHECK (length(suggestion) <= 600),
    approved_correction TEXT NOT NULL DEFAULT '' CHECK (length(approved_correction) <= 600),
    owner               TEXT NOT NULL DEFAULT '' CHECK (length(owner) <= 120),
    note                TEXT NOT NULL DEFAULT '' CHECK (length(note) <= 2000),
    fix_date            DATE,
    found_run           BIGINT,
    revalidated_run     BIGINT,
    revalidation        TEXT NOT NULL DEFAULT '' CHECK (length(revalidation) <= 300),
    decided_by          BIGINT REFERENCES members(id) ON DELETE SET NULL,
    decided_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (site_id, issue_key)
);
CREATE INDEX IF NOT EXISTS content_reviews_site ON content_reviews (site_id, state);

CREATE TABLE IF NOT EXISTS content_review_history (
    id          BIGSERIAL PRIMARY KEY,
    review_id   BIGINT NOT NULL REFERENCES content_reviews(id) ON DELETE CASCADE,
    from_state  TEXT NOT NULL DEFAULT '',
    to_state    TEXT NOT NULL,
    run_id      BIGINT,
    note        TEXT NOT NULL DEFAULT '' CHECK (length(note) <= 2000),
    by_member   BIGINT REFERENCES members(id) ON DELETE SET NULL,
    at          TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS content_review_history_review ON content_review_history (review_id, at);
