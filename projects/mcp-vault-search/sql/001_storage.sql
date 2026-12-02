CREATE TABLE generations (
    source text NOT NULL CHECK (source <> ''),
    generation text NOT NULL CHECK (generation <> ''),
    revision text NOT NULL,
    settings jsonb NOT NULL,
    PRIMARY KEY (source, generation)
);
CREATE TABLE documents (
    source text NOT NULL,
    generation text NOT NULL,
    path text NOT NULL CHECK (path <> '' AND path !~ '(^/|\\|(^|/)\.\.?(/|$))'),
    content text NOT NULL,
    sha256 text NOT NULL CHECK (sha256 ~ '^[a-f0-9]{64}$'),
    PRIMARY KEY (source, generation, path),
    FOREIGN KEY (source, generation) REFERENCES generations ON DELETE CASCADE
);
CREATE TABLE fragments (
    source text NOT NULL,
    generation text NOT NULL,
    id uuid NOT NULL,
    path text NOT NULL,
    ordinal integer NOT NULL CHECK (ordinal >= 0),
    text text NOT NULL CHECK (text <> ''),
    line_start integer NOT NULL CHECK (line_start >= 1),
    line_end integer NOT NULL CHECK (line_end >= line_start),
    PRIMARY KEY (source, generation, id),
    UNIQUE (source, generation, path, ordinal),
    FOREIGN KEY (source, generation, path) REFERENCES documents ON DELETE CASCADE
);
CREATE TABLE active_generations (
    source text PRIMARY KEY,
    generation text NOT NULL,
    FOREIGN KEY (source, generation) REFERENCES generations
);
