-- Baseline schema for the Rust core: the Python core's schema at Alembic 0042.
-- Generated from pg_dump --schema-only, then cleaned by hand.

CREATE EXTENSION IF NOT EXISTS pg_trgm WITH SCHEMA public;

CREATE EXTENSION IF NOT EXISTS unaccent WITH SCHEMA public;

CREATE FUNCTION public.enc0re_fold(t text) RETURNS text
    LANGUAGE sql IMMUTABLE STRICT PARALLEL SAFE
    RETURN regexp_replace(replace(lower((public.unaccent('public.unaccent'::regdictionary, t) COLLATE pg_c_utf8)), '&'::text, 'and'::text), '[\W_]+'::text, ''::text, 'g'::text);

CREATE TABLE public.access_link (
    id bigint NOT NULL,
    kind character varying(16) NOT NULL,
    token_hash character varying(64) NOT NULL,
    role character varying(16),
    user_id bigint,
    note text,
    created_by_id bigint,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    expires_at timestamp with time zone NOT NULL,
    used_at timestamp with time zone,
    used_by_id bigint,
    revoked_at timestamp with time zone,
    CONSTRAINT ck_access_link_kind CHECK ((kind IN ('invite', 'password_reset'))),
    CONSTRAINT ck_access_link_target CHECK (((((kind)::text = 'invite'::text) AND (role IN ('manager', 'member')) AND (user_id IS NULL)) OR (((kind)::text = 'password_reset'::text) AND (role IS NULL) AND (user_id IS NOT NULL))))
);

CREATE SEQUENCE public.access_link_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.access_link_id_seq OWNED BY public.access_link.id;

CREATE TABLE public.activity_entry (
    id bigint NOT NULL,
    at timestamp with time zone DEFAULT now() NOT NULL,
    actor_id bigint,
    actor_name character varying(64) NOT NULL,
    action character varying(48) NOT NULL,
    target_type character varying(24) NOT NULL,
    target_id bigint,
    target_label text NOT NULL,
    details jsonb DEFAULT '{}'::jsonb NOT NULL
);

CREATE SEQUENCE public.activity_entry_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.activity_entry_id_seq OWNED BY public.activity_entry.id;

CREATE TABLE public.api_token (
    id bigint NOT NULL,
    user_id bigint NOT NULL,
    name character varying(64) NOT NULL,
    token_hash character varying(64) NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    last_used_at timestamp with time zone,
    scope character varying(8) DEFAULT 'read'::character varying NOT NULL
);

CREATE SEQUENCE public.api_token_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.api_token_id_seq OWNED BY public.api_token.id;

CREATE TABLE public.app_user (
    id bigint NOT NULL,
    username character varying(64) NOT NULL,
    password_hash character varying(255) NOT NULL,
    role character varying(16) NOT NULL,
    is_active boolean DEFAULT true NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    last_login_at timestamp with time zone,
    theme_id bigint,
    builtin_theme boolean DEFAULT false NOT NULL,
    color_scheme character varying(8),
    avatar character varying(64),
    custom_css text DEFAULT ''::text NOT NULL,
    totp_secret character varying(64),
    totp_pending_secret character varying(64),
    totp_enabled_at timestamp with time zone,
    totp_last_step bigint,
    email character varying(254),
    seasonal_effects boolean DEFAULT true NOT NULL,
    time_zone character varying(64),
    date_format character varying(3),
    reset_requested_at timestamp with time zone,
    last_seen_at timestamp with time zone,
    CONSTRAINT ck_app_user_color_scheme CHECK ((color_scheme IN ('dark', 'light'))),
    CONSTRAINT ck_app_user_role CHECK ((role IN ('admin', 'manager', 'member')))
);

CREATE SEQUENCE public.app_user_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.app_user_id_seq OWNED BY public.app_user.id;

CREATE TABLE public.catalog_episode_group_part (
    part_id character varying(64) NOT NULL,
    series_id bigint NOT NULL,
    group_id character varying(64) NOT NULL,
    group_name text,
    group_type smallint,
    part_order double precision,
    name text,
    episode_count integer,
    first_season_number integer,
    first_episode_number integer,
    last_season_number integer,
    last_episode_number integer,
    air_date date
);

CREATE TABLE public.catalog_genre (
    media_type character varying(8) NOT NULL,
    id integer NOT NULL,
    name character varying(255)
);

CREATE TABLE public.catalog_movie_availability (
    tmdb_id bigint NOT NULL,
    digital_on date,
    physical_on date
);

CREATE TABLE public.catalog_season (
    series_id bigint NOT NULL,
    season_number integer NOT NULL,
    name text,
    air_date date,
    episode_count integer
);

CREATE TABLE public.catalog_season_availability (
    series_id bigint NOT NULL,
    season_number integer NOT NULL,
    ready_on date NOT NULL,
    finale_known boolean NOT NULL
);

CREATE TABLE public.catalog_sync_state (
    id smallint NOT NULL,
    requested_at timestamp with time zone,
    last_started_at timestamp with time zone,
    last_success_at timestamp with time zone,
    last_error_at timestamp with time zone,
    last_error text,
    title_count bigint,
    season_count bigint,
    duration_seconds double precision,
    CONSTRAINT ck_catalog_sync_state_singleton CHECK ((id = 1))
);

CREATE SEQUENCE public.catalog_sync_state_id_seq
    AS smallint
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.catalog_sync_state_id_seq OWNED BY public.catalog_sync_state.id;

CREATE TABLE public.catalog_title (
    media_type character varying(8) NOT NULL,
    tmdb_id bigint NOT NULL,
    title text,
    original_title text,
    release_date date,
    original_language character varying(64),
    popularity double precision,
    vote_count bigint,
    imdb_id character varying(16),
    poster_path character varying(255),
    overview text,
    tagline text,
    vote_average double precision,
    status character varying(64),
    runtime integer,
    episode_count integer,
    origin_country character varying(64),
    series_type character varying(64),
    last_air_date date,
    search_key text GENERATED ALWAYS AS (((COALESCE(public.enc0re_fold(title), ''::text) || '|'::text) || COALESCE(public.enc0re_fold(original_title), ''::text))) STORED
);

CREATE TABLE public.catalog_title_genre (
    media_type character varying(8) NOT NULL,
    genre_id integer NOT NULL,
    tmdb_id bigint NOT NULL
);

CREATE TABLE public.checklist (
    id bigint NOT NULL,
    owner_id bigint,
    name character varying(120) NOT NULL,
    description character varying(2000) DEFAULT ''::character varying NOT NULL,
    visibility character varying(10) DEFAULT 'private'::character varying NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT ck_checklist_visibility CHECK ((visibility IN ('group', 'private')))
);

CREATE SEQUENCE public.checklist_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.checklist_id_seq OWNED BY public.checklist.id;

CREATE TABLE public.checklist_item (
    id bigint NOT NULL,
    checklist_id bigint NOT NULL,
    title character varying(300) NOT NULL,
    note character varying(1000) DEFAULT ''::character varying NOT NULL,
    done boolean DEFAULT false NOT NULL
);

CREATE SEQUENCE public.checklist_item_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.checklist_item_id_seq OWNED BY public.checklist_item.id;

CREATE TABLE public.checklist_member (
    checklist_id bigint NOT NULL,
    user_id bigint NOT NULL,
    can_edit boolean DEFAULT false NOT NULL
);

CREATE TABLE public.claim (
    id bigint NOT NULL,
    member_id bigint NOT NULL,
    media_type character varying(8) NOT NULL,
    tmdb_id bigint NOT NULL,
    season_number integer,
    variant_key character varying(255) NOT NULL,
    profile_version integer DEFAULT 1 NOT NULL,
    title_snapshot text NOT NULL,
    state character varying(16) DEFAULT 'active'::character varying NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    renewed_at timestamp with time zone,
    expires_at timestamp with time zone,
    closed_at timestamp with time zone,
    closed_by_id bigint,
    close_reason text,
    completion_mode character varying(16),
    completed_release_id bigint,
    completed_sighting_id bigint,
    notes text,
    reminded_at timestamp with time zone,
    completion_requested_at timestamp with time zone,
    completion_request_reason text,
    completion_request_url text,
    CONSTRAINT ck_claim_completion_mode CHECK (((completion_mode IS NULL) OR (completion_mode IN ('automatic', 'manual')))),
    CONSTRAINT ck_claim_media_type CHECK ((media_type IN ('movie', 'tv'))),
    CONSTRAINT ck_claim_scope CHECK (((((media_type)::text = 'movie'::text) AND (season_number IS NULL)) OR (((media_type)::text = 'tv'::text) AND (season_number IS NOT NULL)))),
    CONSTRAINT ck_claim_state CHECK ((state IN ('active', 'completed', 'canceled', 'expired')))
);

CREATE TABLE public.claim_event (
    id bigint NOT NULL,
    claim_id bigint NOT NULL,
    kind character varying(16) NOT NULL,
    actor_id bigint,
    reason text,
    expires_at timestamp with time zone,
    at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT ck_claim_event_kind CHECK ((kind IN ('created', 'renewed', 'extended', 'canceled', 'expired', 'completed', 'withdrawn', 'edited')))
);

CREATE SEQUENCE public.claim_event_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.claim_event_id_seq OWNED BY public.claim_event.id;

CREATE SEQUENCE public.claim_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.claim_id_seq OWNED BY public.claim.id;

CREATE TABLE public.consumer (
    name character varying(64) NOT NULL,
    first_seen_at timestamp with time zone DEFAULT now() NOT NULL,
    last_success_at timestamp with time zone,
    last_error_at timestamp with time zone,
    last_error text
);

CREATE TABLE public.consumer_subscription (
    consumer character varying(64) NOT NULL,
    event_type character varying(64) NOT NULL,
    first_seen_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE TABLE public.contribution_entry (
    id bigint NOT NULL,
    member_id bigint NOT NULL,
    kind character varying(16) NOT NULL,
    claim_id bigint,
    points numeric(10,2),
    episodes integer,
    rule character varying(60),
    earned_at timestamp with time zone NOT NULL,
    reason text,
    actor_id bigint,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone,
    category character varying(16),
    CONSTRAINT ck_contribution_entry_category CHECK (((category IS NULL) OR (((kind)::text = 'adjustment'::text) AND (category IN ('bonus', 'correction', 'carry_over', 'other'))))),
    CONSTRAINT ck_contribution_entry_kind CHECK ((kind IN ('claim', 'adjustment'))),
    CONSTRAINT ck_contribution_entry_kind_fields CHECK (((((kind)::text = 'claim'::text) AND (claim_id IS NOT NULL)) OR (((kind)::text = 'adjustment'::text) AND (claim_id IS NULL) AND (points IS NOT NULL))))
);

CREATE SEQUENCE public.contribution_entry_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.contribution_entry_id_seq OWNED BY public.contribution_entry.id;

CREATE TABLE public.contribution_standing (
    member_id bigint NOT NULL,
    status character varying(16) NOT NULL,
    since timestamp with time zone DEFAULT now() NOT NULL,
    notice_dismissed boolean DEFAULT false NOT NULL,
    CONSTRAINT ck_contribution_standing_status CHECK ((status IN ('on_track', 'at_risk', 'below', 'new')))
);

CREATE TABLE public.custom_qualifier_value (
    id bigint NOT NULL,
    qualifier_key character varying(32) NOT NULL,
    value_key character varying(32) NOT NULL,
    label character varying(40) NOT NULL,
    aliases jsonb DEFAULT '[]'::jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    created_by_id bigint
);

CREATE SEQUENCE public.custom_qualifier_value_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.custom_qualifier_value_id_seq OWNED BY public.custom_qualifier_value.id;

CREATE TABLE public.extension_status (
    id bigint NOT NULL,
    source_id bigint NOT NULL,
    key character varying(64) NOT NULL,
    label character varying(80) NOT NULL,
    state character varying(16) NOT NULL,
    detail text,
    ttl_seconds integer NOT NULL,
    reported_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT ck_extension_status_state CHECK ((state IN ('ok', 'degraded', 'down')))
);

CREATE SEQUENCE public.extension_status_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.extension_status_id_seq OWNED BY public.extension_status.id;

CREATE TABLE public.forum_category (
    id bigint NOT NULL,
    name character varying(60) NOT NULL,
    slug character varying(70) NOT NULL,
    description character varying(300) DEFAULT ''::character varying NOT NULL,
    "position" integer NOT NULL,
    topic_policy character varying(16) DEFAULT 'members'::character varying NOT NULL,
    visibility character varying(16) DEFAULT 'members'::character varying NOT NULL,
    replies_enabled boolean DEFAULT true NOT NULL,
    is_news boolean DEFAULT false NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    announce boolean DEFAULT false NOT NULL,
    CONSTRAINT ck_forum_category_topic_policy CHECK ((topic_policy IN ('members', 'moderators'))),
    CONSTRAINT ck_forum_category_visibility CHECK ((visibility IN ('members', 'moderators')))
);

CREATE SEQUENCE public.forum_category_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.forum_category_id_seq OWNED BY public.forum_category.id;

CREATE TABLE public.forum_news_dismissal (
    member_id bigint NOT NULL,
    topic_id bigint NOT NULL
);

CREATE TABLE public.forum_post (
    id bigint NOT NULL,
    topic_id bigint NOT NULL,
    author_id bigint,
    body text NOT NULL,
    search tsvector GENERATED ALWAYS AS (to_tsvector('simple'::regconfig, body)) STORED NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    edited_at timestamp with time zone,
    edited_by bigint,
    removed_at timestamp with time zone,
    removed_by bigint
);

CREATE SEQUENCE public.forum_post_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.forum_post_id_seq OWNED BY public.forum_post.id;

CREATE TABLE public.forum_read (
    member_id bigint NOT NULL,
    topic_id bigint NOT NULL,
    last_post_id bigint NOT NULL
);

CREATE TABLE public.forum_read_mark (
    member_id bigint NOT NULL,
    read_before timestamp with time zone NOT NULL
);

CREATE TABLE public.forum_topic (
    id bigint NOT NULL,
    category_id bigint NOT NULL,
    title character varying(150) NOT NULL,
    author_id bigint,
    pinned boolean DEFAULT false NOT NULL,
    locked boolean DEFAULT false NOT NULL,
    state character varying(16) DEFAULT 'published'::character varying NOT NULL,
    media_type character varying(8),
    tmdb_id bigint,
    season integer,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    published_at timestamp with time zone,
    first_post_id bigint,
    last_post_id bigint,
    last_post_at timestamp with time zone DEFAULT now() NOT NULL,
    reply_count integer DEFAULT 0 NOT NULL,
    CONSTRAINT ck_forum_topic_state CHECK ((state IN ('draft', 'published'))),
    CONSTRAINT ck_forum_topic_title_link CHECK ((((media_type IS NULL) = (tmdb_id IS NULL)) AND ((media_type IS NULL) OR (media_type IN ('movie', 'tv'))) AND ((season IS NULL) OR ((media_type)::text = 'tv'::text))))
);

CREATE SEQUENCE public.forum_topic_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.forum_topic_id_seq OWNED BY public.forum_topic.id;

CREATE TABLE public.hidden_suggestion (
    id bigint NOT NULL,
    user_id bigint NOT NULL,
    media_type character varying(8) NOT NULL,
    tmdb_id bigint NOT NULL,
    season_number integer,
    variant_key character varying(255) NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT ck_hidden_suggestion_media_type CHECK ((media_type IN ('movie', 'tv')))
);

CREATE SEQUENCE public.hidden_suggestion_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.hidden_suggestion_id_seq OWNED BY public.hidden_suggestion.id;

CREATE TABLE public.inbox_notice (
    id bigint NOT NULL,
    recipient_id bigint NOT NULL,
    kind character varying(64) NOT NULL,
    title text NOT NULL,
    message text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    read_at timestamp with time zone
);

CREATE SEQUENCE public.inbox_notice_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.inbox_notice_id_seq OWNED BY public.inbox_notice.id;

CREATE TABLE public.instance_setting (
    key character varying(128) NOT NULL,
    value jsonb NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_by_id bigint
);

CREATE TABLE public.log_entry (
    id bigint NOT NULL,
    at timestamp with time zone NOT NULL,
    last_at timestamp with time zone NOT NULL,
    repeat_count integer DEFAULT 1 NOT NULL,
    level smallint NOT NULL,
    component character varying(64) NOT NULL,
    source_id bigint,
    logger character varying(128) NOT NULL,
    message text NOT NULL,
    traceback text
);

CREATE SEQUENCE public.log_entry_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.log_entry_id_seq OWNED BY public.log_entry.id;

CREATE TABLE public.login_challenge (
    id bigint NOT NULL,
    token_hash character varying(64) NOT NULL,
    user_id bigint NOT NULL,
    expires_at timestamp with time zone NOT NULL,
    attempts integer DEFAULT 0 NOT NULL
);

CREATE SEQUENCE public.login_challenge_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.login_challenge_id_seq OWNED BY public.login_challenge.id;

CREATE TABLE public.member_label (
    id bigint NOT NULL,
    slug character varying(40) NOT NULL,
    name character varying(32) NOT NULL,
    color character varying(7) NOT NULL,
    icon character varying(32),
    colors_name boolean DEFAULT false NOT NULL,
    visible boolean DEFAULT true NOT NULL,
    "position" integer NOT NULL,
    min_points numeric(10,2),
    exempt boolean DEFAULT false NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    forum_moderator boolean DEFAULT false NOT NULL,
    CONSTRAINT ck_member_label_color CHECK (((color)::text ~ '^#[0-9a-f]{6}$'::text)),
    CONSTRAINT ck_member_label_min_points CHECK (((min_points IS NULL) OR (min_points >= (0)::numeric)))
);

CREATE TABLE public.member_label_assignment (
    user_id bigint NOT NULL,
    label_id bigint NOT NULL,
    assigned_by bigint,
    assigned_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE SEQUENCE public.member_label_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.member_label_id_seq OWNED BY public.member_label.id;

CREATE TABLE public.outbox_delivery (
    id bigint NOT NULL,
    event_id uuid NOT NULL,
    consumer character varying(64) NOT NULL,
    status character varying(16) DEFAULT 'pending'::character varying NOT NULL,
    attempts integer DEFAULT 0 NOT NULL,
    next_attempt_at timestamp with time zone DEFAULT now() NOT NULL,
    last_error text,
    delivered_at timestamp with time zone,
    CONSTRAINT ck_outbox_delivery_status CHECK ((status IN ('pending', 'delivered', 'failed')))
);

CREATE SEQUENCE public.outbox_delivery_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.outbox_delivery_id_seq OWNED BY public.outbox_delivery.id;

CREATE TABLE public.outbox_event (
    id uuid NOT NULL,
    type character varying(64) NOT NULL,
    version integer NOT NULL,
    claim_id bigint,
    payload jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE TABLE public.recovery_code (
    id bigint NOT NULL,
    user_id bigint NOT NULL,
    code_hash character varying(64) NOT NULL,
    used_at timestamp with time zone
);

CREATE SEQUENCE public.recovery_code_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.recovery_code_id_seq OWNED BY public.recovery_code.id;

CREATE TABLE public.release (
    id bigint NOT NULL,
    media_type character varying(8) NOT NULL,
    tmdb_id bigint NOT NULL,
    season_number integer,
    variant_key character varying(255) NOT NULL,
    title_snapshot text NOT NULL,
    first_seen_at timestamp with time zone DEFAULT now() NOT NULL,
    name character varying(512),
    name_key character varying(512),
    group_tag character varying(64),
    published_at timestamp with time zone,
    CONSTRAINT ck_release_media_type CHECK ((media_type IN ('movie', 'tv')))
);

CREATE SEQUENCE public.release_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.release_id_seq OWNED BY public.release.id;

CREATE TABLE public.release_source (
    id bigint NOT NULL,
    name character varying(32) NOT NULL,
    label character varying(80) NOT NULL,
    enabled boolean DEFAULT true NOT NULL,
    token_hash character varying(64) NOT NULL,
    checkpoint text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    created_by_id bigint,
    last_batch_at timestamp with time zone,
    last_batch_size integer,
    mode character varying(16) DEFAULT 'review'::character varying NOT NULL,
    job_state jsonb DEFAULT '{}'::jsonb NOT NULL,
    CONSTRAINT ck_release_source_mode CHECK ((mode IN ('trusted', 'review', 'observe')))
);

CREATE SEQUENCE public.release_source_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.release_source_id_seq OWNED BY public.release_source.id;

CREATE TABLE public.sighting (
    id bigint NOT NULL,
    source_id bigint NOT NULL,
    source_item_id character varying(255) NOT NULL,
    raw_name character varying(512) NOT NULL,
    published_at timestamp with time zone NOT NULL,
    url character varying(2048),
    evidence jsonb DEFAULT '{}'::jsonb NOT NULL,
    external_ids jsonb DEFAULT '{}'::jsonb NOT NULL,
    ingested_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    match_status character varying(16) DEFAULT 'pending'::character varying NOT NULL,
    match_reason character varying(64),
    match_detail text,
    parsed jsonb,
    matched_at timestamp with time zone,
    release_id bigint,
    claim_id bigint,
    confirmed_at timestamp with time zone,
    confirmed_by bigint,
    attempts integer DEFAULT 0 NOT NULL,
    next_attempt_at timestamp with time zone,
    last_error text,
    withdrawn_at timestamp with time zone,
    resolved_evidence jsonb,
    review_alerted_reason character varying(64),
    CONSTRAINT ck_sighting_match_status CHECK ((match_status IN ('pending', 'matched', 'unresolved', 'ignored', 'dismissed')))
);

CREATE SEQUENCE public.sighting_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.sighting_id_seq OWNED BY public.sighting.id;

CREATE TABLE public.suggestion_removal_request (
    id bigint NOT NULL,
    tmdb_id bigint NOT NULL,
    title text NOT NULL,
    reason character varying(500) NOT NULL,
    requested_by_id bigint,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    decision character varying(10),
    reviewed_by_id bigint,
    reviewed_at timestamp with time zone,
    restored_by_id bigint,
    restored_at timestamp with time zone,
    CONSTRAINT ck_suggestion_removal_request_decision CHECK ((decision IN ('approved', 'dismissed')))
);

CREATE SEQUENCE public.suggestion_removal_request_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.suggestion_removal_request_id_seq OWNED BY public.suggestion_removal_request.id;

CREATE TABLE public.theme (
    id bigint NOT NULL,
    name character varying(64) NOT NULL,
    palette jsonb DEFAULT '{"dark": {}, "light": {}}'::jsonb NOT NULL,
    css text DEFAULT ''::text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE SEQUENCE public.theme_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.theme_id_seq OWNED BY public.theme.id;

CREATE TABLE public.title_block (
    id bigint NOT NULL,
    media_type character varying(8) NOT NULL,
    tmdb_id bigint NOT NULL,
    season_number integer,
    reason text NOT NULL,
    blocked_by bigint,
    blocked_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT ck_title_block_media_type CHECK ((media_type IN ('movie', 'tv'))),
    CONSTRAINT ck_title_block_season_only_for_tv CHECK (((season_number IS NULL) OR ((media_type)::text = 'tv'::text)))
);

CREATE SEQUENCE public.title_block_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.title_block_id_seq OWNED BY public.title_block.id;

CREATE TABLE public.tool (
    id bigint NOT NULL,
    name character varying(100) NOT NULL,
    description text DEFAULT ''::text NOT NULL,
    download_url character varying(500),
    "position" integer NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE TABLE public.tool_ack (
    id bigint NOT NULL,
    member_id bigint NOT NULL,
    tool_id bigint NOT NULL,
    release_id bigint NOT NULL,
    acked_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE SEQUENCE public.tool_ack_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.tool_ack_id_seq OWNED BY public.tool_ack.id;

CREATE SEQUENCE public.tool_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.tool_id_seq OWNED BY public.tool.id;

CREATE TABLE public.tool_release (
    id bigint NOT NULL,
    tool_id bigint NOT NULL,
    version character varying(50) NOT NULL,
    changelog text NOT NULL,
    important boolean DEFAULT false NOT NULL,
    announce boolean DEFAULT true NOT NULL,
    author_id bigint,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    edited_at timestamp with time zone,
    edited_by bigint
);

CREATE SEQUENCE public.tool_release_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.tool_release_id_seq OWNED BY public.tool_release.id;

CREATE TABLE public.tracker_request (
    id bigint NOT NULL,
    source_id bigint NOT NULL,
    source_item_id character varying(255) NOT NULL,
    name character varying(512) NOT NULL,
    url character varying(2048),
    requested_at timestamp with time zone NOT NULL,
    status character varying(16) NOT NULL,
    claimed_on_tracker boolean,
    reward_amount numeric(20,2),
    reward_unit character varying(16),
    evidence jsonb DEFAULT '{}'::jsonb NOT NULL,
    external_ids jsonb DEFAULT '{}'::jsonb NOT NULL,
    ingested_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    opened_at timestamp with time zone,
    withdrawn_at timestamp with time zone,
    match_status character varying(16) DEFAULT 'pending'::character varying NOT NULL,
    match_reason character varying(64),
    match_detail text,
    parsed jsonb,
    matched_at timestamp with time zone,
    attempts integer DEFAULT 0 NOT NULL,
    next_attempt_at timestamp with time zone,
    last_error text,
    media_type character varying(8),
    tmdb_id bigint,
    season_number integer,
    episode_number integer,
    variant_key character varying(255),
    title_set jsonb,
    title_set_by bigint,
    dismissed_at timestamp with time zone,
    dismissed_by bigint,
    fulfilled_release_id bigint,
    fulfilled_at timestamp with time zone,
    opened_announced_at timestamp with time zone,
    CONSTRAINT ck_tracker_request_match_status CHECK ((match_status IN ('pending', 'matched', 'unresolved', 'dismissed'))),
    CONSTRAINT ck_tracker_request_status CHECK ((status IN ('open', 'pending', 'filled')))
);

CREATE SEQUENCE public.tracker_request_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.tracker_request_id_seq OWNED BY public.tracker_request.id;

CREATE TABLE public.user_session (
    id bigint NOT NULL,
    token_hash character varying(64) NOT NULL,
    csrf_token character varying(64) NOT NULL,
    user_id bigint NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    expires_at timestamp with time zone NOT NULL,
    last_seen_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE SEQUENCE public.user_session_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.user_session_id_seq OWNED BY public.user_session.id;

CREATE TABLE public.variant_profile (
    version integer NOT NULL,
    definition jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    created_by_id bigint
);

CREATE TABLE public.worker_status (
    id smallint NOT NULL,
    heartbeat_at timestamp with time zone,
    last_pass_at timestamp with time zone,
    tasks jsonb DEFAULT '{}'::jsonb NOT NULL,
    requests jsonb DEFAULT '{}'::jsonb NOT NULL,
    CONSTRAINT ck_worker_status_singleton CHECK ((id = 1))
);

CREATE SEQUENCE public.worker_status_id_seq
    AS smallint
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.worker_status_id_seq OWNED BY public.worker_status.id;

ALTER TABLE ONLY public.access_link ALTER COLUMN id SET DEFAULT nextval('public.access_link_id_seq'::regclass);

ALTER TABLE ONLY public.activity_entry ALTER COLUMN id SET DEFAULT nextval('public.activity_entry_id_seq'::regclass);

ALTER TABLE ONLY public.api_token ALTER COLUMN id SET DEFAULT nextval('public.api_token_id_seq'::regclass);

ALTER TABLE ONLY public.app_user ALTER COLUMN id SET DEFAULT nextval('public.app_user_id_seq'::regclass);

ALTER TABLE ONLY public.catalog_sync_state ALTER COLUMN id SET DEFAULT nextval('public.catalog_sync_state_id_seq'::regclass);

ALTER TABLE ONLY public.checklist ALTER COLUMN id SET DEFAULT nextval('public.checklist_id_seq'::regclass);

ALTER TABLE ONLY public.checklist_item ALTER COLUMN id SET DEFAULT nextval('public.checklist_item_id_seq'::regclass);

ALTER TABLE ONLY public.claim ALTER COLUMN id SET DEFAULT nextval('public.claim_id_seq'::regclass);

ALTER TABLE ONLY public.claim_event ALTER COLUMN id SET DEFAULT nextval('public.claim_event_id_seq'::regclass);

ALTER TABLE ONLY public.contribution_entry ALTER COLUMN id SET DEFAULT nextval('public.contribution_entry_id_seq'::regclass);

ALTER TABLE ONLY public.custom_qualifier_value ALTER COLUMN id SET DEFAULT nextval('public.custom_qualifier_value_id_seq'::regclass);

ALTER TABLE ONLY public.extension_status ALTER COLUMN id SET DEFAULT nextval('public.extension_status_id_seq'::regclass);

ALTER TABLE ONLY public.forum_category ALTER COLUMN id SET DEFAULT nextval('public.forum_category_id_seq'::regclass);

ALTER TABLE ONLY public.forum_post ALTER COLUMN id SET DEFAULT nextval('public.forum_post_id_seq'::regclass);

ALTER TABLE ONLY public.forum_topic ALTER COLUMN id SET DEFAULT nextval('public.forum_topic_id_seq'::regclass);

ALTER TABLE ONLY public.hidden_suggestion ALTER COLUMN id SET DEFAULT nextval('public.hidden_suggestion_id_seq'::regclass);

ALTER TABLE ONLY public.inbox_notice ALTER COLUMN id SET DEFAULT nextval('public.inbox_notice_id_seq'::regclass);

ALTER TABLE ONLY public.log_entry ALTER COLUMN id SET DEFAULT nextval('public.log_entry_id_seq'::regclass);

ALTER TABLE ONLY public.login_challenge ALTER COLUMN id SET DEFAULT nextval('public.login_challenge_id_seq'::regclass);

ALTER TABLE ONLY public.member_label ALTER COLUMN id SET DEFAULT nextval('public.member_label_id_seq'::regclass);

ALTER TABLE ONLY public.outbox_delivery ALTER COLUMN id SET DEFAULT nextval('public.outbox_delivery_id_seq'::regclass);

ALTER TABLE ONLY public.recovery_code ALTER COLUMN id SET DEFAULT nextval('public.recovery_code_id_seq'::regclass);

ALTER TABLE ONLY public.release ALTER COLUMN id SET DEFAULT nextval('public.release_id_seq'::regclass);

ALTER TABLE ONLY public.release_source ALTER COLUMN id SET DEFAULT nextval('public.release_source_id_seq'::regclass);

ALTER TABLE ONLY public.sighting ALTER COLUMN id SET DEFAULT nextval('public.sighting_id_seq'::regclass);

ALTER TABLE ONLY public.suggestion_removal_request ALTER COLUMN id SET DEFAULT nextval('public.suggestion_removal_request_id_seq'::regclass);

ALTER TABLE ONLY public.theme ALTER COLUMN id SET DEFAULT nextval('public.theme_id_seq'::regclass);

ALTER TABLE ONLY public.title_block ALTER COLUMN id SET DEFAULT nextval('public.title_block_id_seq'::regclass);

ALTER TABLE ONLY public.tool ALTER COLUMN id SET DEFAULT nextval('public.tool_id_seq'::regclass);

ALTER TABLE ONLY public.tool_ack ALTER COLUMN id SET DEFAULT nextval('public.tool_ack_id_seq'::regclass);

ALTER TABLE ONLY public.tool_release ALTER COLUMN id SET DEFAULT nextval('public.tool_release_id_seq'::regclass);

ALTER TABLE ONLY public.tracker_request ALTER COLUMN id SET DEFAULT nextval('public.tracker_request_id_seq'::regclass);

ALTER TABLE ONLY public.user_session ALTER COLUMN id SET DEFAULT nextval('public.user_session_id_seq'::regclass);

ALTER TABLE ONLY public.worker_status ALTER COLUMN id SET DEFAULT nextval('public.worker_status_id_seq'::regclass);

ALTER TABLE ONLY public.access_link
    ADD CONSTRAINT pk_access_link PRIMARY KEY (id);

ALTER TABLE ONLY public.activity_entry
    ADD CONSTRAINT pk_activity_entry PRIMARY KEY (id);

ALTER TABLE ONLY public.api_token
    ADD CONSTRAINT pk_api_token PRIMARY KEY (id);

ALTER TABLE ONLY public.app_user
    ADD CONSTRAINT pk_app_user PRIMARY KEY (id);

ALTER TABLE ONLY public.catalog_episode_group_part
    ADD CONSTRAINT pk_catalog_episode_group_part PRIMARY KEY (part_id);

ALTER TABLE ONLY public.catalog_genre
    ADD CONSTRAINT pk_catalog_genre PRIMARY KEY (media_type, id);

ALTER TABLE ONLY public.catalog_movie_availability
    ADD CONSTRAINT pk_catalog_movie_availability PRIMARY KEY (tmdb_id);

ALTER TABLE ONLY public.catalog_season
    ADD CONSTRAINT pk_catalog_season PRIMARY KEY (series_id, season_number);

ALTER TABLE ONLY public.catalog_season_availability
    ADD CONSTRAINT pk_catalog_season_availability PRIMARY KEY (series_id, season_number);

ALTER TABLE ONLY public.catalog_sync_state
    ADD CONSTRAINT pk_catalog_sync_state PRIMARY KEY (id);

ALTER TABLE ONLY public.catalog_title
    ADD CONSTRAINT pk_catalog_title PRIMARY KEY (media_type, tmdb_id);

ALTER TABLE ONLY public.catalog_title_genre
    ADD CONSTRAINT pk_catalog_title_genre PRIMARY KEY (media_type, genre_id, tmdb_id);

ALTER TABLE ONLY public.checklist
    ADD CONSTRAINT pk_checklist PRIMARY KEY (id);

ALTER TABLE ONLY public.checklist_item
    ADD CONSTRAINT pk_checklist_item PRIMARY KEY (id);

ALTER TABLE ONLY public.checklist_member
    ADD CONSTRAINT pk_checklist_member PRIMARY KEY (checklist_id, user_id);

ALTER TABLE ONLY public.claim
    ADD CONSTRAINT pk_claim PRIMARY KEY (id);

ALTER TABLE ONLY public.claim_event
    ADD CONSTRAINT pk_claim_event PRIMARY KEY (id);

ALTER TABLE ONLY public.consumer
    ADD CONSTRAINT pk_consumer PRIMARY KEY (name);

ALTER TABLE ONLY public.consumer_subscription
    ADD CONSTRAINT pk_consumer_subscription PRIMARY KEY (consumer, event_type);

ALTER TABLE ONLY public.contribution_entry
    ADD CONSTRAINT pk_contribution_entry PRIMARY KEY (id);

ALTER TABLE ONLY public.contribution_standing
    ADD CONSTRAINT pk_contribution_standing PRIMARY KEY (member_id);

ALTER TABLE ONLY public.custom_qualifier_value
    ADD CONSTRAINT pk_custom_qualifier_value PRIMARY KEY (id);

ALTER TABLE ONLY public.extension_status
    ADD CONSTRAINT pk_extension_status PRIMARY KEY (id);

ALTER TABLE ONLY public.forum_category
    ADD CONSTRAINT pk_forum_category PRIMARY KEY (id);

ALTER TABLE ONLY public.forum_news_dismissal
    ADD CONSTRAINT pk_forum_news_dismissal PRIMARY KEY (member_id, topic_id);

ALTER TABLE ONLY public.forum_post
    ADD CONSTRAINT pk_forum_post PRIMARY KEY (id);

ALTER TABLE ONLY public.forum_read
    ADD CONSTRAINT pk_forum_read PRIMARY KEY (member_id, topic_id);

ALTER TABLE ONLY public.forum_read_mark
    ADD CONSTRAINT pk_forum_read_mark PRIMARY KEY (member_id);

ALTER TABLE ONLY public.forum_topic
    ADD CONSTRAINT pk_forum_topic PRIMARY KEY (id);

ALTER TABLE ONLY public.hidden_suggestion
    ADD CONSTRAINT pk_hidden_suggestion PRIMARY KEY (id);

ALTER TABLE ONLY public.inbox_notice
    ADD CONSTRAINT pk_inbox_notice PRIMARY KEY (id);

ALTER TABLE ONLY public.instance_setting
    ADD CONSTRAINT pk_instance_setting PRIMARY KEY (key);

ALTER TABLE ONLY public.log_entry
    ADD CONSTRAINT pk_log_entry PRIMARY KEY (id);

ALTER TABLE ONLY public.login_challenge
    ADD CONSTRAINT pk_login_challenge PRIMARY KEY (id);

ALTER TABLE ONLY public.member_label
    ADD CONSTRAINT pk_member_label PRIMARY KEY (id);

ALTER TABLE ONLY public.member_label_assignment
    ADD CONSTRAINT pk_member_label_assignment PRIMARY KEY (user_id, label_id);

ALTER TABLE ONLY public.outbox_delivery
    ADD CONSTRAINT pk_outbox_delivery PRIMARY KEY (id);

ALTER TABLE ONLY public.outbox_event
    ADD CONSTRAINT pk_outbox_event PRIMARY KEY (id);

ALTER TABLE ONLY public.recovery_code
    ADD CONSTRAINT pk_recovery_code PRIMARY KEY (id);

ALTER TABLE ONLY public.release
    ADD CONSTRAINT pk_release PRIMARY KEY (id);

ALTER TABLE ONLY public.release_source
    ADD CONSTRAINT pk_release_source PRIMARY KEY (id);

ALTER TABLE ONLY public.sighting
    ADD CONSTRAINT pk_sighting PRIMARY KEY (id);

ALTER TABLE ONLY public.suggestion_removal_request
    ADD CONSTRAINT pk_suggestion_removal_request PRIMARY KEY (id);

ALTER TABLE ONLY public.theme
    ADD CONSTRAINT pk_theme PRIMARY KEY (id);

ALTER TABLE ONLY public.title_block
    ADD CONSTRAINT pk_title_block PRIMARY KEY (id);

ALTER TABLE ONLY public.tool
    ADD CONSTRAINT pk_tool PRIMARY KEY (id);

ALTER TABLE ONLY public.tool_ack
    ADD CONSTRAINT pk_tool_ack PRIMARY KEY (id);

ALTER TABLE ONLY public.tool_release
    ADD CONSTRAINT pk_tool_release PRIMARY KEY (id);

ALTER TABLE ONLY public.tracker_request
    ADD CONSTRAINT pk_tracker_request PRIMARY KEY (id);

ALTER TABLE ONLY public.user_session
    ADD CONSTRAINT pk_user_session PRIMARY KEY (id);

ALTER TABLE ONLY public.variant_profile
    ADD CONSTRAINT pk_variant_profile PRIMARY KEY (version);

ALTER TABLE ONLY public.worker_status
    ADD CONSTRAINT pk_worker_status PRIMARY KEY (id);

ALTER TABLE ONLY public.access_link
    ADD CONSTRAINT uq_access_link_token_hash UNIQUE (token_hash);

ALTER TABLE ONLY public.api_token
    ADD CONSTRAINT uq_api_token_token_hash UNIQUE (token_hash);

ALTER TABLE ONLY public.contribution_entry
    ADD CONSTRAINT uq_contribution_entry_claim_id UNIQUE (claim_id);

ALTER TABLE ONLY public.custom_qualifier_value
    ADD CONSTRAINT uq_custom_qualifier_value_qualifier_key_value_key UNIQUE (qualifier_key, value_key);

ALTER TABLE ONLY public.extension_status
    ADD CONSTRAINT uq_extension_status_source_id_key UNIQUE (source_id, key);

ALTER TABLE ONLY public.forum_category
    ADD CONSTRAINT uq_forum_category_slug UNIQUE (slug);

ALTER TABLE ONLY public.login_challenge
    ADD CONSTRAINT uq_login_challenge_token_hash UNIQUE (token_hash);

ALTER TABLE ONLY public.member_label
    ADD CONSTRAINT uq_member_label_slug UNIQUE (slug);

ALTER TABLE ONLY public.outbox_delivery
    ADD CONSTRAINT uq_outbox_delivery_event_id_consumer UNIQUE (event_id, consumer);

ALTER TABLE ONLY public.release_source
    ADD CONSTRAINT uq_release_source_name UNIQUE (name);

ALTER TABLE ONLY public.release_source
    ADD CONSTRAINT uq_release_source_token_hash UNIQUE (token_hash);

ALTER TABLE ONLY public.sighting
    ADD CONSTRAINT uq_sighting_source_id_source_item_id UNIQUE (source_id, source_item_id);

ALTER TABLE ONLY public.tool_ack
    ADD CONSTRAINT uq_tool_ack_member_id_tool_id UNIQUE (member_id, tool_id);

ALTER TABLE ONLY public.tool_release
    ADD CONSTRAINT uq_tool_release_tool_id_version UNIQUE (tool_id, version);

ALTER TABLE ONLY public.tracker_request
    ADD CONSTRAINT uq_tracker_request_source_id_source_item_id UNIQUE (source_id, source_item_id);

ALTER TABLE ONLY public.user_session
    ADD CONSTRAINT uq_user_session_token_hash UNIQUE (token_hash);

CREATE INDEX ix_access_link_user_id ON public.access_link USING btree (user_id);

CREATE INDEX ix_activity_entry_actor ON public.activity_entry USING btree (actor_id, at);

CREATE INDEX ix_activity_entry_at ON public.activity_entry USING btree (at);

CREATE INDEX ix_activity_entry_target ON public.activity_entry USING btree (target_type, target_id, at);

CREATE INDEX ix_api_token_user_id ON public.api_token USING btree (user_id);

CREATE INDEX ix_catalog_episode_group_part_series_id ON public.catalog_episode_group_part USING btree (series_id);

CREATE INDEX ix_catalog_title_browse ON public.catalog_title USING btree (media_type, popularity DESC NULLS LAST, tmdb_id);

CREATE INDEX ix_catalog_title_imdb_id ON public.catalog_title USING btree (imdb_id);

CREATE INDEX ix_catalog_title_search_key ON public.catalog_title USING gin (search_key public.gin_trgm_ops);

CREATE INDEX ix_checklist_item_checklist_id ON public.checklist_item USING btree (checklist_id);

CREATE INDEX ix_checklist_member_user_id ON public.checklist_member USING btree (user_id);

CREATE INDEX ix_claim_active_expiry ON public.claim USING btree (expires_at) WHERE (((state)::text = 'active'::text) AND (expires_at IS NOT NULL));

CREATE INDEX ix_claim_event_claim_id ON public.claim_event USING btree (claim_id);

CREATE INDEX ix_claim_member_id ON public.claim USING btree (member_id);

CREATE INDEX ix_contribution_entry_member_earned ON public.contribution_entry USING btree (member_id, earned_at);

CREATE INDEX ix_forum_post_search ON public.forum_post USING gin (search);

CREATE INDEX ix_forum_post_topic_id_id ON public.forum_post USING btree (topic_id, id);

CREATE INDEX ix_forum_read_topic_id ON public.forum_read USING btree (topic_id);

CREATE INDEX ix_forum_topic_list ON public.forum_topic USING btree (category_id, pinned DESC, last_post_at DESC);

CREATE INDEX ix_forum_topic_title_link ON public.forum_topic USING btree (media_type, tmdb_id);

CREATE INDEX ix_inbox_notice_recipient_created ON public.inbox_notice USING btree (recipient_id, created_at, id);

CREATE INDEX ix_log_entry_at ON public.log_entry USING btree (at DESC);

CREATE INDEX ix_log_entry_component_at ON public.log_entry USING btree (component, at DESC);

CREATE INDEX ix_log_entry_level_at ON public.log_entry USING btree (level, at DESC);

CREATE INDEX ix_login_challenge_user_id ON public.login_challenge USING btree (user_id);

CREATE INDEX ix_member_label_assignment_label_id ON public.member_label_assignment USING btree (label_id);

CREATE INDEX ix_outbox_delivery_due ON public.outbox_delivery USING btree (next_attempt_at) WHERE ((status)::text = 'pending'::text);

CREATE INDEX ix_outbox_event_claim_id ON public.outbox_event USING btree (claim_id);

CREATE INDEX ix_outbox_event_created_at ON public.outbox_event USING btree (created_at);

CREATE INDEX ix_recovery_code_user_id ON public.recovery_code USING btree (user_id);

CREATE INDEX ix_release_work ON public.release USING btree (media_type, tmdb_id, COALESCE(season_number, '-1'::integer), variant_key);

CREATE INDEX ix_sighting_claim_id ON public.sighting USING btree (claim_id);

CREATE INDEX ix_sighting_live ON public.sighting USING btree (source_id, id) WHERE (withdrawn_at IS NULL);

CREATE INDEX ix_sighting_pending ON public.sighting USING btree (next_attempt_at, id) WHERE ((match_status)::text = 'pending'::text);

CREATE INDEX ix_sighting_release_id ON public.sighting USING btree (release_id);

CREATE INDEX ix_sighting_unresolved ON public.sighting USING btree (id) WHERE ((match_status)::text = 'unresolved'::text);

CREATE INDEX ix_sighting_withdrawn_release ON public.sighting USING btree (release_id) WHERE (withdrawn_at IS NOT NULL);

CREATE INDEX ix_tool_ack_release_id ON public.tool_ack USING btree (release_id);

CREATE INDEX ix_tool_release_tool_id_id ON public.tool_release USING btree (tool_id, id);

CREATE INDEX ix_tracker_request_live ON public.tracker_request USING btree (source_id, id) WHERE (withdrawn_at IS NULL);

CREATE INDEX ix_tracker_request_pending ON public.tracker_request USING btree (next_attempt_at, id) WHERE ((match_status)::text = 'pending'::text);

CREATE INDEX ix_tracker_request_unit ON public.tracker_request USING btree (media_type, tmdb_id, season_number);

CREATE INDEX ix_user_session_user_id ON public.user_session USING btree (user_id);

CREATE UNIQUE INDEX uq_app_user_username_lower ON public.app_user USING btree (lower((username)::text));

CREATE UNIQUE INDEX uq_claim_active_work ON public.claim USING btree (media_type, tmdb_id, COALESCE(season_number, '-1'::integer), variant_key) WHERE ((state)::text = 'active'::text);

CREATE UNIQUE INDEX uq_forum_category_name_lower ON public.forum_category USING btree (lower((name)::text));

CREATE UNIQUE INDEX uq_hidden_suggestion_work ON public.hidden_suggestion USING btree (user_id, media_type, tmdb_id, COALESCE(season_number, '-1'::integer), variant_key);

CREATE UNIQUE INDEX uq_member_label_name_lower ON public.member_label USING btree (lower((name)::text));

CREATE UNIQUE INDEX uq_release_name_key ON public.release USING btree (name_key);

CREATE UNIQUE INDEX uq_suggestion_removal_active ON public.suggestion_removal_request USING btree (tmdb_id) WHERE ((decision IS NULL) OR (((decision)::text = 'approved'::text) AND (restored_at IS NULL)));

CREATE UNIQUE INDEX uq_theme_name_lower ON public.theme USING btree (lower((name)::text));

CREATE UNIQUE INDEX uq_title_block_work ON public.title_block USING btree (media_type, tmdb_id, COALESCE(season_number, '-1'::integer));

CREATE UNIQUE INDEX uq_tool_name_lower ON public.tool USING btree (lower((name)::text));

ALTER TABLE ONLY public.access_link
    ADD CONSTRAINT fk_access_link_created_by_id_app_user FOREIGN KEY (created_by_id) REFERENCES public.app_user(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.access_link
    ADD CONSTRAINT fk_access_link_used_by_id_app_user FOREIGN KEY (used_by_id) REFERENCES public.app_user(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.access_link
    ADD CONSTRAINT fk_access_link_user_id_app_user FOREIGN KEY (user_id) REFERENCES public.app_user(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.activity_entry
    ADD CONSTRAINT fk_activity_entry_actor_id_app_user FOREIGN KEY (actor_id) REFERENCES public.app_user(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.api_token
    ADD CONSTRAINT fk_api_token_user_id_app_user FOREIGN KEY (user_id) REFERENCES public.app_user(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.app_user
    ADD CONSTRAINT fk_app_user_theme_id_theme FOREIGN KEY (theme_id) REFERENCES public.theme(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.checklist_item
    ADD CONSTRAINT fk_checklist_item_checklist_id_checklist FOREIGN KEY (checklist_id) REFERENCES public.checklist(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.checklist_member
    ADD CONSTRAINT fk_checklist_member_checklist_id_checklist FOREIGN KEY (checklist_id) REFERENCES public.checklist(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.checklist_member
    ADD CONSTRAINT fk_checklist_member_user_id_app_user FOREIGN KEY (user_id) REFERENCES public.app_user(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.checklist
    ADD CONSTRAINT fk_checklist_owner_id_app_user FOREIGN KEY (owner_id) REFERENCES public.app_user(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.claim
    ADD CONSTRAINT fk_claim_closed_by_id_app_user FOREIGN KEY (closed_by_id) REFERENCES public.app_user(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.claim
    ADD CONSTRAINT fk_claim_completed_release_id_release FOREIGN KEY (completed_release_id) REFERENCES public.release(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.claim
    ADD CONSTRAINT fk_claim_completed_sighting_id_sighting FOREIGN KEY (completed_sighting_id) REFERENCES public.sighting(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.claim_event
    ADD CONSTRAINT fk_claim_event_actor_id_app_user FOREIGN KEY (actor_id) REFERENCES public.app_user(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.claim_event
    ADD CONSTRAINT fk_claim_event_claim_id_claim FOREIGN KEY (claim_id) REFERENCES public.claim(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.claim
    ADD CONSTRAINT fk_claim_member_id_app_user FOREIGN KEY (member_id) REFERENCES public.app_user(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.consumer_subscription
    ADD CONSTRAINT fk_consumer_subscription_consumer_consumer FOREIGN KEY (consumer) REFERENCES public.consumer(name) ON DELETE CASCADE;

ALTER TABLE ONLY public.contribution_entry
    ADD CONSTRAINT fk_contribution_entry_actor_id_app_user FOREIGN KEY (actor_id) REFERENCES public.app_user(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.contribution_entry
    ADD CONSTRAINT fk_contribution_entry_claim_id_claim FOREIGN KEY (claim_id) REFERENCES public.claim(id);

ALTER TABLE ONLY public.contribution_entry
    ADD CONSTRAINT fk_contribution_entry_member_id_app_user FOREIGN KEY (member_id) REFERENCES public.app_user(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.contribution_standing
    ADD CONSTRAINT fk_contribution_standing_member_id_app_user FOREIGN KEY (member_id) REFERENCES public.app_user(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.custom_qualifier_value
    ADD CONSTRAINT fk_custom_qualifier_value_created_by_id_app_user FOREIGN KEY (created_by_id) REFERENCES public.app_user(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.extension_status
    ADD CONSTRAINT fk_extension_status_source_id_release_source FOREIGN KEY (source_id) REFERENCES public.release_source(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.forum_news_dismissal
    ADD CONSTRAINT fk_forum_news_dismissal_member_id_app_user FOREIGN KEY (member_id) REFERENCES public.app_user(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.forum_news_dismissal
    ADD CONSTRAINT fk_forum_news_dismissal_topic_id_forum_topic FOREIGN KEY (topic_id) REFERENCES public.forum_topic(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.forum_post
    ADD CONSTRAINT fk_forum_post_author_id_app_user FOREIGN KEY (author_id) REFERENCES public.app_user(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.forum_post
    ADD CONSTRAINT fk_forum_post_edited_by_app_user FOREIGN KEY (edited_by) REFERENCES public.app_user(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.forum_post
    ADD CONSTRAINT fk_forum_post_removed_by_app_user FOREIGN KEY (removed_by) REFERENCES public.app_user(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.forum_post
    ADD CONSTRAINT fk_forum_post_topic_id_forum_topic FOREIGN KEY (topic_id) REFERENCES public.forum_topic(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.forum_read_mark
    ADD CONSTRAINT fk_forum_read_mark_member_id_app_user FOREIGN KEY (member_id) REFERENCES public.app_user(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.forum_read
    ADD CONSTRAINT fk_forum_read_member_id_app_user FOREIGN KEY (member_id) REFERENCES public.app_user(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.forum_read
    ADD CONSTRAINT fk_forum_read_topic_id_forum_topic FOREIGN KEY (topic_id) REFERENCES public.forum_topic(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.forum_topic
    ADD CONSTRAINT fk_forum_topic_author_id_app_user FOREIGN KEY (author_id) REFERENCES public.app_user(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.forum_topic
    ADD CONSTRAINT fk_forum_topic_category_id_forum_category FOREIGN KEY (category_id) REFERENCES public.forum_category(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.hidden_suggestion
    ADD CONSTRAINT fk_hidden_suggestion_user_id_app_user FOREIGN KEY (user_id) REFERENCES public.app_user(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.inbox_notice
    ADD CONSTRAINT fk_inbox_notice_recipient_id_app_user FOREIGN KEY (recipient_id) REFERENCES public.app_user(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.instance_setting
    ADD CONSTRAINT fk_instance_setting_updated_by_id_app_user FOREIGN KEY (updated_by_id) REFERENCES public.app_user(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.log_entry
    ADD CONSTRAINT fk_log_entry_source_id_release_source FOREIGN KEY (source_id) REFERENCES public.release_source(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.login_challenge
    ADD CONSTRAINT fk_login_challenge_user_id_app_user FOREIGN KEY (user_id) REFERENCES public.app_user(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.member_label_assignment
    ADD CONSTRAINT fk_member_label_assignment_assigned_by_app_user FOREIGN KEY (assigned_by) REFERENCES public.app_user(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.member_label_assignment
    ADD CONSTRAINT fk_member_label_assignment_label_id_member_label FOREIGN KEY (label_id) REFERENCES public.member_label(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.member_label_assignment
    ADD CONSTRAINT fk_member_label_assignment_user_id_app_user FOREIGN KEY (user_id) REFERENCES public.app_user(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.outbox_delivery
    ADD CONSTRAINT fk_outbox_delivery_consumer_consumer FOREIGN KEY (consumer) REFERENCES public.consumer(name) ON DELETE CASCADE;

ALTER TABLE ONLY public.outbox_delivery
    ADD CONSTRAINT fk_outbox_delivery_event_id_outbox_event FOREIGN KEY (event_id) REFERENCES public.outbox_event(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.outbox_event
    ADD CONSTRAINT fk_outbox_event_claim_id_claim FOREIGN KEY (claim_id) REFERENCES public.claim(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.recovery_code
    ADD CONSTRAINT fk_recovery_code_user_id_app_user FOREIGN KEY (user_id) REFERENCES public.app_user(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.release_source
    ADD CONSTRAINT fk_release_source_created_by_id_app_user FOREIGN KEY (created_by_id) REFERENCES public.app_user(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.sighting
    ADD CONSTRAINT fk_sighting_claim_id_claim FOREIGN KEY (claim_id) REFERENCES public.claim(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.sighting
    ADD CONSTRAINT fk_sighting_confirmed_by_app_user FOREIGN KEY (confirmed_by) REFERENCES public.app_user(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.sighting
    ADD CONSTRAINT fk_sighting_release_id_release FOREIGN KEY (release_id) REFERENCES public.release(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.sighting
    ADD CONSTRAINT fk_sighting_source_id_release_source FOREIGN KEY (source_id) REFERENCES public.release_source(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.suggestion_removal_request
    ADD CONSTRAINT fk_suggestion_removal_request_requested_by_id_app_user FOREIGN KEY (requested_by_id) REFERENCES public.app_user(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.suggestion_removal_request
    ADD CONSTRAINT fk_suggestion_removal_request_restored_by_id_app_user FOREIGN KEY (restored_by_id) REFERENCES public.app_user(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.suggestion_removal_request
    ADD CONSTRAINT fk_suggestion_removal_request_reviewed_by_id_app_user FOREIGN KEY (reviewed_by_id) REFERENCES public.app_user(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.title_block
    ADD CONSTRAINT fk_title_block_blocked_by_app_user FOREIGN KEY (blocked_by) REFERENCES public.app_user(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.tool_ack
    ADD CONSTRAINT fk_tool_ack_member_id_app_user FOREIGN KEY (member_id) REFERENCES public.app_user(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.tool_ack
    ADD CONSTRAINT fk_tool_ack_release_id_tool_release FOREIGN KEY (release_id) REFERENCES public.tool_release(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.tool_ack
    ADD CONSTRAINT fk_tool_ack_tool_id_tool FOREIGN KEY (tool_id) REFERENCES public.tool(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.tool_release
    ADD CONSTRAINT fk_tool_release_author_id_app_user FOREIGN KEY (author_id) REFERENCES public.app_user(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.tool_release
    ADD CONSTRAINT fk_tool_release_edited_by_app_user FOREIGN KEY (edited_by) REFERENCES public.app_user(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.tool_release
    ADD CONSTRAINT fk_tool_release_tool_id_tool FOREIGN KEY (tool_id) REFERENCES public.tool(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.tracker_request
    ADD CONSTRAINT fk_tracker_request_dismissed_by_app_user FOREIGN KEY (dismissed_by) REFERENCES public.app_user(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.tracker_request
    ADD CONSTRAINT fk_tracker_request_fulfilled_release_id_release FOREIGN KEY (fulfilled_release_id) REFERENCES public.release(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.tracker_request
    ADD CONSTRAINT fk_tracker_request_source_id_release_source FOREIGN KEY (source_id) REFERENCES public.release_source(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.tracker_request
    ADD CONSTRAINT fk_tracker_request_title_set_by_app_user FOREIGN KEY (title_set_by) REFERENCES public.app_user(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.user_session
    ADD CONSTRAINT fk_user_session_user_id_app_user FOREIGN KEY (user_id) REFERENCES public.app_user(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.variant_profile
    ADD CONSTRAINT fk_variant_profile_created_by_id_app_user FOREIGN KEY (created_by_id) REFERENCES public.app_user(id) ON DELETE SET NULL;

-- Seed rows the Alembic migrations inserted.
INSERT INTO public.catalog_sync_state (id) VALUES (1);
SELECT pg_catalog.setval('public.catalog_sync_state_id_seq', 1, true);
INSERT INTO public.variant_profile (version, definition, created_at, created_by_id) VALUES
  (1, '{"variants": [{"res": "1080p"}, {"res": "2160p"}], "attributes": [{"key": "res", "label": "Resolution", "values": [{"key": "1080p", "label": "1080p"}, {"key": "2160p", "label": "2160p"}], "default": null}]}', now(), NULL);
