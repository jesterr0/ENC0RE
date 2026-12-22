-- Files of a tool's release. The bytes are in the media folder, under
-- files/<sha256>. A file is uploaded to its tool first and belongs to a release
-- once that is published or saved with it; one that never does is removed.

CREATE TABLE public.tool_file (
    id bigint GENERATED ALWAYS AS IDENTITY,
    tool_id bigint NOT NULL,
    release_id bigint,
    name character varying(200) NOT NULL,
    size bigint NOT NULL,
    sha256 character(64) NOT NULL,
    -- What the plugin manifest in a ZIP says; NULL for any other file.
    plugin jsonb,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT pk_tool_file PRIMARY KEY (id),
    CONSTRAINT fk_tool_file_tool_id_tool FOREIGN KEY (tool_id) REFERENCES public.tool(id) ON DELETE CASCADE,
    CONSTRAINT fk_tool_file_release_id_tool_release FOREIGN KEY (release_id) REFERENCES public.tool_release(id) ON DELETE CASCADE
);

CREATE INDEX ix_tool_file_tool_id ON public.tool_file (tool_id);
CREATE INDEX ix_tool_file_release_id ON public.tool_file (release_id);
CREATE INDEX ix_tool_file_sha256 ON public.tool_file (sha256);
