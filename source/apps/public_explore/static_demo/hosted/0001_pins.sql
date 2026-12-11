CREATE TABLE terra_pins (
    id TEXT PRIMARY KEY NOT NULL,
    workspace TEXT NOT NULL REFERENCES terra_workspaces(id),
    name TEXT NOT NULL CHECK(length(name) > 0 AND length(name) <= 120),
    notes TEXT NOT NULL DEFAULT '' CHECK(length(notes) <= 1000),
    lat REAL NOT NULL CHECK(lat >= -90 AND lat <= 90),
    lng REAL NOT NULL CHECK(lng >= -180 AND lng <= 180),
    visibility TEXT NOT NULL DEFAULT 'private' CHECK(visibility IN ('private','public')),
    created TEXT NOT NULL
);
--> statement-breakpoint
CREATE INDEX terra_pins_workspace ON terra_pins(workspace);
--> statement-breakpoint
CREATE INDEX terra_pins_public ON terra_pins(visibility, lat, lng);
