-- Apply once to the dedicated vault database with psql -1 -v ON_ERROR_STOP=1 -f.
CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE vault_notes (
    path text COLLATE "C" PRIMARY KEY,
    content text NOT NULL,
    content_sha256 text NOT NULL CHECK (
        content_sha256 = encode(sha256(convert_to(content, 'UTF8')), 'hex')
    ),
    model_name text NOT NULL,
    model_revision text NOT NULL
);

CREATE TABLE vault_chunks (
    path text COLLATE "C" NOT NULL REFERENCES vault_notes(path) ON DELETE CASCADE,
    ordinal integer NOT NULL CHECK (ordinal >= 0),
    line_start integer NOT NULL CHECK (line_start >= 1),
    line_end integer NOT NULL CHECK (line_end >= line_start),
    content text NOT NULL,
    embedding vector(384) NOT NULL,
    PRIMARY KEY (path, ordinal)
);
