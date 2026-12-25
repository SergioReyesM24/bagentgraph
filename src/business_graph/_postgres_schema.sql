CREATE TABLE IF NOT EXISTS bagentgraph_execution (
    id text PRIMARY KEY,
    revision bigint NOT NULL CHECK (revision >= 0),
    graph_key text NOT NULL,
    graph_version text NOT NULL,
    format_version integer NOT NULL CHECK (format_version > 0),
    snapshot jsonb NOT NULL
);

CREATE TABLE IF NOT EXISTS bagentgraph_event (
    execution_id text NOT NULL REFERENCES bagentgraph_execution (id) ON DELETE CASCADE,
    revision bigint NOT NULL CHECK (revision >= 0),
    position integer NOT NULL CHECK (position >= 0),
    payload jsonb NOT NULL,
    PRIMARY KEY (execution_id, revision, position)
);

CREATE TABLE IF NOT EXISTS bagentgraph_visual_graph (
    graph_key text NOT NULL,
    graph_version text NOT NULL,
    projection jsonb NOT NULL,
    PRIMARY KEY (graph_key, graph_version)
);
