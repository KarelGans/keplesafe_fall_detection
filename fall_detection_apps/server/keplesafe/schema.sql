-- Keplesafe database. The contract is docs/ERD.md; change that file first.
-- Timestamps are ISO 8601 text with the offset, dates are YYYY-MM-DD, booleans are 0/1.

CREATE TABLE IF NOT EXISTS elders (
  id                  TEXT PRIMARY KEY,
  name                TEXT NOT NULL,
  age                 INTEGER CHECK (age BETWEEN 0 AND 130),
  address             TEXT,
  notes               TEXT,
  visit_interval_days INTEGER NOT NULL DEFAULT 30 CHECK (visit_interval_days > 0),
  created_at          TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS rooms (
  id        TEXT PRIMARY KEY,
  elder_id  TEXT NOT NULL REFERENCES elders(id) ON DELETE CASCADE,
  room_name TEXT NOT NULL CHECK (room_name IN ('bedroom', 'bathroom', 'kitchen', 'living_room')),
  UNIQUE (elder_id, room_name)
);
CREATE INDEX IF NOT EXISTS rooms_elder ON rooms (elder_id);

CREATE TABLE IF NOT EXISTS devices (
  id           TEXT PRIMARY KEY,
  kind         TEXT NOT NULL CHECK (kind IN ('radar', 'phone')),
  elder_id     TEXT NOT NULL REFERENCES elders(id) ON DELETE CASCADE,
  room_id      TEXT REFERENCES rooms(id),
  secret_hash  TEXT NOT NULL,
  last_seen_at TEXT,
  push_token   TEXT,
  CHECK ((kind = 'radar' AND room_id IS NOT NULL) OR (kind = 'phone' AND room_id IS NULL))
);
CREATE INDEX IF NOT EXISTS devices_elder ON devices (elder_id);
CREATE INDEX IF NOT EXISTS devices_room ON devices (room_id);

CREATE TABLE IF NOT EXISTS contacts (
  id         TEXT PRIMARY KEY,
  elder_id   TEXT NOT NULL REFERENCES elders(id) ON DELETE CASCADE,
  name       TEXT NOT NULL,
  relation   TEXT,
  -- ESC-5: 119 is never called automatically.
  phone      TEXT NOT NULL CHECK (replace(replace(replace(replace(phone, ' ', ''), '-', ''), '+', ''), '(', '') NOT IN ('119', '886119', '0119')),
  role       TEXT NOT NULL CHECK (role IN ('family', 'hospital')),
  call_order INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS contacts_elder_role ON contacts (elder_id, role);

CREATE TABLE IF NOT EXISTS incidents (
  id                  TEXT PRIMARY KEY,
  elder_id            TEXT NOT NULL REFERENCES elders(id),
  room_id             TEXT NOT NULL REFERENCES rooms(id),
  state               TEXT NOT NULL CHECK (state IN ('asking', 'get_up', 'move_check', 'escalated', 'closed', 'resolved')),
  outcome             TEXT NOT NULL DEFAULT 'open' CHECK (outcome IN ('escalated', 'family_only', 'closed_ok', 'open')),
  resolution          TEXT CHECK (resolution IN ('real_fall', 'not_a_fall', 'unknown')),
  resolution_note     TEXT,
  resolved_by         TEXT,
  opened_at           TEXT NOT NULL,
  closed_at           TEXT,
  deadline_at         TEXT,
  current_prompt_id   TEXT,
  flags               TEXT NOT NULL DEFAULT '[]',
  move_check_failures INTEGER NOT NULL DEFAULT 0 CHECK (move_check_failures BETWEEN 0 AND 2),
  -- The hub's working state (pending timers, movement since the fall, the answer path), so an
  -- incident resumes after a restart (HUB-4). Internal: never sent by the API.
  hub_json            TEXT NOT NULL DEFAULT '{}',
  CHECK (
    (state IN ('asking', 'get_up', 'move_check') AND outcome = 'open') OR
    (state = 'escalated' AND outcome = 'escalated') OR
    (state = 'closed' AND outcome IN ('closed_ok', 'family_only')) OR
    (state = 'resolved' AND outcome IN ('escalated', 'open'))
  )
);
CREATE INDEX IF NOT EXISTS incidents_elder_opened ON incidents (elder_id, opened_at);
CREATE INDEX IF NOT EXISTS incidents_opened ON incidents (opened_at);
CREATE INDEX IF NOT EXISTS incidents_room ON incidents (room_id);
CREATE INDEX IF NOT EXISTS incidents_open ON incidents (state) WHERE state IN ('asking', 'get_up', 'move_check', 'escalated');

CREATE TABLE IF NOT EXISTS fall_events (
  event_id    TEXT PRIMARY KEY,
  device_id   TEXT NOT NULL REFERENCES devices(id),
  incident_id TEXT NOT NULL REFERENCES incidents(id),
  at          TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS fall_events_incident ON fall_events (incident_id);
CREATE INDEX IF NOT EXISTS fall_events_device_at ON fall_events (device_id, at);

CREATE TABLE IF NOT EXISTS incident_events (
  id          INTEGER PRIMARY KEY,
  incident_id TEXT NOT NULL REFERENCES incidents(id) ON DELETE CASCADE,
  at          TEXT NOT NULL,
  kind        TEXT NOT NULL CHECK (kind IN ('detection', 'question', 'say', 'answer', 'decision', 'call', 'agent', 'state', 'resolve')),
  text        TEXT NOT NULL,
  data_json   TEXT
);
CREATE INDEX IF NOT EXISTS incident_events_incident_at ON incident_events (incident_id, at);

-- Every recorded answer (decided 11 Dec). The WAV files stay on this laptop, in the recordings folder;
-- the dashboard plays them. Deleted when staff resolve the incident as not a fall.
CREATE TABLE IF NOT EXISTS recordings (
  id          INTEGER PRIMARY KEY,
  incident_id TEXT NOT NULL REFERENCES incidents(id),
  prompt_id   TEXT,
  at          TEXT NOT NULL,
  seconds     REAL NOT NULL,
  speech      INTEGER CHECK (speech IN (0, 1)),  -- the phone heard a voice (1) or nobody spoke (0); NULL: not reported
  waited_s    REAL,                              -- how long the phone waited for the voice to start
  bytes       INTEGER NOT NULL,
  file        TEXT NOT NULL,                     -- relative to the recordings folder
  source      TEXT NOT NULL CHECK (source IN ('app', 'web', 'simulator'))
);
CREATE INDEX IF NOT EXISTS recordings_incident ON recordings (incident_id);

CREATE TABLE IF NOT EXISTS calls (
  id          INTEGER PRIMARY KEY,
  incident_id TEXT NOT NULL REFERENCES incidents(id),
  contact_id  TEXT NOT NULL REFERENCES contacts(id),
  purpose     TEXT NOT NULL CHECK (purpose IN ('escalation', 'family_only')),
  attempt     INTEGER NOT NULL CHECK (attempt BETWEEN 1 AND 3),
  twilio_sid  TEXT,
  status      TEXT NOT NULL CHECK (status IN ('queued', 'ringing', 'in-progress', 'completed', 'busy', 'no-answer', 'failed', 'canceled')),
  started_at  TEXT NOT NULL,
  answered_at TEXT,
  ended_at    TEXT,
  UNIQUE (incident_id, contact_id, purpose, attempt)
);
CREATE INDEX IF NOT EXISTS calls_incident ON calls (incident_id);
CREATE INDEX IF NOT EXISTS calls_contact ON calls (contact_id);

CREATE TABLE IF NOT EXISTS activity_samples (
  device_id TEXT NOT NULL REFERENCES devices(id) ON DELETE CASCADE,
  at        TEXT NOT NULL,
  moving    INTEGER NOT NULL CHECK (moving IN (0, 1)),
  PRIMARY KEY (device_id, at)
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS activity_minutes (
  room_id      TEXT NOT NULL REFERENCES rooms(id) ON DELETE CASCADE,
  minute_start TEXT NOT NULL,
  elder_id     TEXT NOT NULL REFERENCES elders(id) ON DELETE CASCADE,
  moving       INTEGER NOT NULL CHECK (moving IN (0, 1)),
  PRIMARY KEY (room_id, minute_start)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS activity_minutes_elder ON activity_minutes (elder_id, minute_start);

CREATE TABLE IF NOT EXISTS daily_signals (
  elder_id    TEXT NOT NULL REFERENCES elders(id) ON DELETE CASCADE,
  date        TEXT NOT NULL,
  signal      TEXT NOT NULL CHECK (signal IN (
                'low_activity_days', 'deep_night_bedroom_nights', 'night_bathroom_high_nights',
                'false_alarms_7d', 'escalations_since_visit', 'inactivity_alerts_since_visit',
                'device_offline_hours', 'kitchen_missed_meal_days', 'late_wake_days')),
  value       REAL NOT NULL,
  baseline    REAL,
  window_days INTEGER NOT NULL,
  PRIMARY KEY (elder_id, date, signal)
);

CREATE TABLE IF NOT EXISTS visit_suggestions (
  id           TEXT PRIMARY KEY,
  elder_id     TEXT NOT NULL REFERENCES elders(id) ON DELETE CASCADE,
  created_at   TEXT NOT NULL,
  source       TEXT NOT NULL CHECK (source IN ('analyst_agent', 'rules')),
  model        TEXT,
  visit_needed INTEGER NOT NULL CHECK (visit_needed IN (0, 1)),
  visit_by     TEXT,
  urgency      TEXT CHECK (urgency IN ('low', 'medium', 'high')),
  reasons_json TEXT NOT NULL DEFAULT '[]',
  confidence   REAL CHECK (confidence BETWEEN 0 AND 1),
  status       TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'accepted', 'changed', 'dismissed', 'not_needed')),
  reviewer     TEXT,
  reviewed_at  TEXT,
  review_note  TEXT,
  final_date   TEXT
);
CREATE INDEX IF NOT EXISTS visit_suggestions_elder ON visit_suggestions (elder_id, created_at);
CREATE UNIQUE INDEX IF NOT EXISTS visit_suggestions_one_pending ON visit_suggestions (elder_id) WHERE status = 'pending';

CREATE TABLE IF NOT EXISTS visits (
  id            TEXT PRIMARY KEY,
  elder_id      TEXT NOT NULL REFERENCES elders(id) ON DELETE CASCADE,
  date          TEXT NOT NULL,
  visitor       TEXT NOT NULL,
  type          TEXT NOT NULL CHECK (type IN ('care', 'device')),
  notes         TEXT,
  suggestion_id TEXT REFERENCES visit_suggestions(id)
);
CREATE INDEX IF NOT EXISTS visits_elder_date ON visits (elder_id, date);

CREATE TABLE IF NOT EXISTS reports (
  id           TEXT PRIMARY KEY,
  created_at   TEXT NOT NULL,
  elder_id     TEXT REFERENCES elders(id),
  period       TEXT NOT NULL CHECK (period IN ('day', 'week', 'month')),
  date         TEXT NOT NULL,
  payload_json TEXT NOT NULL,
  written_by   TEXT NOT NULL CHECK (written_by IN ('analyst_agent', 'template')),
  model        TEXT
);
CREATE INDEX IF NOT EXISTS reports_elder ON reports (elder_id, created_at);
