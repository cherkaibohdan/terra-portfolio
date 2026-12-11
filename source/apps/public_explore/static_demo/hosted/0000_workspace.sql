CREATE TABLE terra_workspaces (
    id TEXT PRIMARY KEY NOT NULL,
    owner TEXT NOT NULL UNIQUE,
    recovery_hash TEXT UNIQUE
);
--> statement-breakpoint
CREATE TABLE terra_files (
    id TEXT PRIMARY KEY NOT NULL,
    workspace TEXT NOT NULL REFERENCES terra_workspaces(id),
    name TEXT NOT NULL,
    size INTEGER NOT NULL CHECK(size > 0 AND size <= 5242880),
    place TEXT NOT NULL,
    created TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'ready' CHECK(state IN ('uploading','ready','deleting'))
);
--> statement-breakpoint
CREATE INDEX terra_files_workspace ON terra_files(workspace);
