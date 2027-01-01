// Thin client for the core's JSON API (/api). Unsafe requests carry the
// session's CSRF token, or a placeholder before login (see core/src/web/session.rs).

export interface User {
	id: number;
	username: string;
	role: Role;
	avatar_url: string | null;
}

export interface InboxNotice {
	id: number;
	kind: string;
	title: string;
	message: string;
	created_at: string;
	read_at: string | null;
}

export interface InboxCounts {
	unread: number;
	pending_removals: number;
}

export type RemovalDecision = 'approved' | 'dismissed';

export interface SuggestionRemoval {
	id: number;
	tmdb_id: number;
	title: string;
	reason: string;
	requested_by: string | null;
	created_at: string;
	reviewed_at: string | null;
}

export type DateFormat = 'ymd' | 'dmy' | 'mdy';

/** The member's display preferences. */
export interface Appearance {
	/** null: the site default; 0: the built-in theme; otherwise a theme id. */
	theme_id: number | null;
	color_scheme: 'dark' | 'light' | null;
	/** Personal CSS stylesheet, or null when there is none or it is turned off. */
	css_url: string | null;
	/** false: this member turned the site's seasonal effects off. */
	seasonal_effects: boolean;
	/** null follows the device time zone. */
	time_zone: string | null;
	/** null follows the browser’s regional date format. */
	date_format: DateFormat | null;
}

/** Site-wide seasonal effects: "auto" snows from December 1 to January 1. */
export type Seasonal = 'off' | 'snow' | 'auto';

export interface SessionInfo {
	user: User | null;
	appearance: Appearance | null;
	csrf_token: string | null;
	needs_setup: boolean;
	group_name: string;
	/** The contribution module is on (decision 0004). */
	contribution_enabled: boolean;
	/** The Tools module is on (docs/scope/tools.md). */
	tools_enabled: boolean;
	/** Members tick "I'm up to date" per tool. */
	tools_acknowledgments: boolean;
	/** Tools whose newest release the member hasn't confirmed, and how many of those are important. */
	tools_outdated: number;
	tools_important_outdated: number;
	/** The forum is on (docs/scope/forum.md). */
	forum_enabled: boolean;
	/** The member moderates the forum (a manager, or a label with "Forum moderator"). */
	forum_moderator: boolean;
	/** Topics with posts the member hasn't seen. */
	forum_unread: number;
	/** Two-factor login is on for this member (docs/scope/two-factor.md). */
	two_factor_enabled: boolean;
	/** The group requires two-factor of this member and it's off: only setup is open. */
	two_factor_setup_required: boolean;
	/** A source has sent tracker requests: the Requests link shows (docs/scope/request-sources.md). */
	requests_enabled: boolean;
	/** Open requests, for the nav count. */
	requests_open: number;
	/** Browse shows the strip of the top open requests. */
	requests_strip: boolean;
	/** Header links a manager hid from members (the header ignores it for managers). */
	nav_hidden: NavItem[];
	/** Admins: members waiting for a password reset link they asked for at sign-in. */
	reset_requests: number;
}

/** Header links a manager can hide from members (Settings → Navigation). */
export type NavItem =
	| 'suggestions'
	| 'requests'
	| 'history'
	| 'contribution'
	| 'releases'
	| 'stats'
	| 'forum'
	| 'lists'
	| 'tools'
	| 'docs';

/** The password was right; the member has two-factor on and must send a code. */
export interface TwoFactorChallenge {
	two_factor: true;
	challenge: string;
}

export type LoginResult = SessionInfo | TwoFactorChallenge;

export function isChallenge(result: LoginResult): result is TwoFactorChallenge {
	return 'two_factor' in result && result.two_factor === true;
}

export interface TwoFactorStatus {
	enabled: boolean;
	enabled_at: string | null;
	recovery_codes_left: number;
	/** Warn below this many unused recovery codes. */
	recovery_codes_low: number;
	/** The group requires it of this member, so it can't be turned off. */
	required: boolean;
}

export interface TwoFactorEnrolment {
	secret: string;
	uri: string;
	qr_svg: string;
}

export interface RecoveryCodes {
	recovery_codes: string[];
	status: TwoFactorStatus;
}

export type TwoFactorLevel = 'off' | 'managers' | 'everyone';

// ---------------------------------------------------------------- forum

export type ForumAudience = 'members' | 'moderators';

export interface ForumCategoryBrief {
	id: number;
	name: string;
	slug: string;
	description: string;
	/** Who may start topics. */
	topic_policy: ForumAudience;
	/** "moderators": a staff room, hidden from members. */
	visibility: ForumAudience;
	replies_enabled: boolean;
	/** Its newest topics show on the home page. */
	is_news: boolean;
	/** New topics are sent to announcers (forum.topic_published carries it). */
	announce: boolean;
	/** The caller may start a topic here. */
	can_start: boolean;
}

export interface ForumCategory extends ForumCategoryBrief {
	position: number;
	topic_count: number;
	post_count: number;
	unread: number;
	last: { topic_id: number; topic_title: string; author: string | null; at: string } | null;
}

export type ForumCategoryFields = Pick<
	ForumCategoryBrief,
	'name' | 'description' | 'topic_policy' | 'visibility' | 'replies_enabled' | 'is_news' | 'announce'
>;

export interface ForumLimits {
	categories: number;
	category_name: number;
	category_description: number;
	title: number;
	body: number;
	topics_per_page: number;
	posts_per_page: number;
}

export interface ForumCategories {
	categories: ForumCategory[];
	moderator: boolean;
	unread: number;
	limits: ForumLimits;
}

export interface ForumLinkFields {
	media_type: 'movie' | 'tv';
	tmdb_id: number;
	season: number | null;
}

export interface ForumLink extends ForumLinkFields {
	title: string | null;
	year: number | null;
}

export interface ForumTopicRow {
	id: number;
	title: string;
	category: { id: number; name: string; slug: string };
	author: string | null;
	state: 'draft' | 'published';
	pinned: boolean;
	locked: boolean;
	created_at: string;
	published_at: string | null;
	reply_count: number;
	last_post_id: number | null;
	last_post_at: string;
	last_author: string | null;
	unread: boolean;
	link: ForumLink | null;
}

export interface ForumTopics {
	category: ForumCategoryBrief;
	topics: ForumTopicRow[];
	page: number;
	pages: number;
	total: number;
	moderator: boolean;
}

export interface ForumPost {
	id: number;
	author: string | null;
	/** Markdown source; empty for a removed post unless the caller moderates. */
	body: string;
	body_html: string;
	created_at: string;
	edited_at: string | null;
	edited_by: string | null;
	removed: boolean;
	removed_at: string | null;
	removed_by: string | null;
	/** The topic's first post. */
	first: boolean;
	can_edit: boolean;
	can_remove: boolean;
	can_restore: boolean;
}

export interface ForumTopicPage {
	topic: ForumTopicRow;
	category: ForumCategoryBrief;
	posts: ForumPost[];
	page: number;
	pages: number;
	total: number;
	first_unread_post_id: number | null;
	rights: { reply: boolean; edit: boolean; moderate: boolean; delete: boolean; publish: boolean };
}

export interface ForumTopicFields {
	title: string;
	body: string;
	draft?: boolean;
	link?: ForumLinkFields | null;
}

export interface ForumTopicPatch {
	title?: string;
	link?: ForumLinkFields | null;
	pinned?: boolean;
	locked?: boolean;
	category_id?: number;
}

export interface ForumPostSaved {
	id: number;
	topic_id: number;
	/** The page the post is on. */
	page: number;
}

export interface ForumSearchHit {
	post_id: number;
	topic_id: number;
	topic_title: string;
	category_name: string;
	category_slug: string;
	author: string | null;
	created_at: string;
	/** Escaped text with <mark> around the matches. */
	snippet_html: string;
}

export interface ForumSearch {
	results: ForumSearchHit[];
	page: number;
	pages: number;
	total: number;
}

export interface ForumNewsItem {
	topic_id: number;
	title: string;
	category: { id: number; name: string; slug: string };
	author: string | null;
	published_at: string | null;
	/** The first paragraph, rendered. */
	excerpt_html: string;
}

// ---------------------------------------------------------------- tools

export interface ToolsSettings {
	enabled: boolean;
	acknowledgments: boolean;
}

/** A file of a release, or one just uploaded that a release may take. */
export interface ToolFile {
	id: number;
	name: string;
	size: number;
	sha256: string;
	/** A ZIP that holds a plugin: the app it is for and what its manifest says. */
	plugin: { app: string; id: string; name: string; version: string; python: string; platform: string } | null;
}

export interface ToolRelease {
	files: ToolFile[];
	id: number;
	version: string;
	changelog: string;
	/** Rendered and cleaned by the server. */
	changelog_html: string;
	important: boolean;
	announce: boolean;
	author: string | null;
	created_at: string;
	edited_by: string | null;
	edited_at: string | null;
}

export interface ToolInfo {
	id: number;
	name: string;
	description: string;
	description_html: string;
	download_url: string | null;
	position: number;
	/** Newest first. */
	releases: ToolRelease[];
	up_to_date: boolean;
	/** Managers only: active members who confirmed the newest release. */
	up_to_date_count: number;
}

export interface ToolCounts {
	outdated: number;
	important_outdated: number;
}

export interface ToolsPage extends ToolCounts {
	tools: ToolInfo[];
	acknowledgments: boolean;
	/** Managers only: active members. */
	member_count: number;
	limits: Record<
		'tools' | 'name' | 'description' | 'download_url' | 'version' | 'changelog' | 'files' | 'file_bytes',
		number
	>;
}

export interface ToolFields {
	name: string;
	description: string;
	download_url: string | null;
}

export interface ReleaseFields {
	version: string;
	changelog: string;
	important: boolean;
	announce: boolean;
	/** Its files, all of them: one left out is removed. */
	file_ids: number[];
}

// ---------------------------------------------------------------- contribution

export type ContributionStatus = 'on_track' | 'at_risk' | 'below' | 'new';

export interface ContributionRule {
	label: string;
	/** Variant key pairs the claim must contain, e.g. { res: '2160p' }; {} matches all. */
	match: Record<string, string>;
	movie: number | null;
	episode: number | null;
}

export interface ContributionSettings {
	enabled: boolean;
	window_days: number;
	rules: ContributionRule[];
	round_up_seasons: boolean;
	minimum: number | null;
	grace_days: number;
	warning_days: number;
	unbackfilled: number;
	backfilled: number | null;
}

export interface ContributionSummary {
	member_id: number;
	username: string;
	joined_at: string;
	active_points: number;
	all_time_points: number;
	falling_points: number;
	last_completion: string | null;
	needs_value: number;
	status: ContributionStatus;
	/** The member's own minimum (a member label's override, else the site's); null when none or exempt. */
	minimum: number | null;
	/** A member label makes them exempt: always on track. */
	exempt: boolean;
}

export interface ContributionClaim {
	id: number;
	title: string;
	media_type: 'movie' | 'tv';
	tmdb_id: number;
	season_number: number | null;
	variant_label: string;
}

export type ContributionCategory = 'bonus' | 'correction' | 'carry_over' | 'other';

export interface ContributionEntry {
	id: number;
	kind: 'claim' | 'adjustment';
	/** null: needs a value from a manager. */
	points: number | null;
	episodes: number | null;
	rule: string | null;
	earned_at: string;
	falls_off_at: string;
	active: boolean;
	reason: string | null;
	category: ContributionCategory | null;
	actor: string | null;
	claim: ContributionClaim | null;
}

export interface ContributionMember {
	summary: ContributionSummary;
	minimum: number | null;
	window_days: number;
	warning_days: number;
	entries: ContributionEntry[];
	pending: { claim: ContributionClaim; points: number | null; episodes: number | null; rule: string }[];
	notice: { status: 'at_risk' | 'below'; since: string } | null;
}

export interface BrowseItem {
	media_type: 'movie' | 'tv';
	tmdb_id: number;
	title: string | null;
	release_date: string | null;
	popularity: number | null;
	poster_path: string | null;
	season_number: number | null;
	season_name: string | null;
	episode_count: number | null;
	/** The season's own air date (TV); release_date is the series' first air date. */
	air_date: string | null;
	/** False for a season TMDB doesn't list that has a claim or a release; null for movies. */
	listed: boolean | null;
	state: 'open' | 'claimed' | 'released';
	claimed_by: string | null;
	/** A manager's block on new claims for the title or this season; null when not blocked. */
	blocked_reason: string | null;
	/** The best open tracker request for this unit and variant; null when there is none. */
	request: RequestedInfo | null;
	reason?: 'requested' | 'recent' | 'missing' | null;
	available_on?: string | null;
	evidence?: 'digital' | 'physical' | 'season' | null;
	requested_variant?: string | null;
}

export interface RequestedInfo {
	/** Open requests for this unit and variant. */
	count: number;
	source: string;
	reward_amount: number | null;
	reward_unit: string | null;
}

export type RequestState = 'open' | 'pending' | 'filled';

/** One tracker request as members see it. */
export interface TrackerRequest {
	id: number;
	source: string;
	source_label: string;
	source_item_id: string;
	name: string;
	url: string | null;
	requested_at: string;
	/** The tracker's status, or `filled` once a release was found. */
	state: RequestState;
	/** Enc0re found a release for it, whatever the tracker says. */
	fulfilled: boolean;
	claimed_on_tracker: boolean | null;
	/** A decimal string, e.g. "125000.00". */
	reward_amount: string | null;
	reward_unit: string | null;
	/** `matched`, or no title yet (`unresolved`, `pending`). */
	match_status: 'matched' | 'unresolved' | 'pending' | 'dismissed';
	match_reason: string | null;
	message: string | null;
	media_type: 'movie' | 'tv' | null;
	tmdb_id: number | null;
	title: string | null;
	season_number: number | null;
	episode_number: number | null;
	/** null: any variant of the title or season. */
	variant_key: string | null;
	variant_label: string | null;
	/** Someone in the group has an active claim on this unit. */
	claimed_by: string | null;
}

export interface RequestPage {
	total: number;
	page: number;
	page_size: number;
	items: TrackerRequest[];
	/** Sources that have requests, for the filter. */
	sources: { name: string; label: string }[];
}

export interface BrowsePage {
	readiness_available?: boolean | null;
	/** Browse knows it only on the last page; Suggestions always does. */
	total: number | null;
	has_more: boolean;
	page: number;
	page_size: number;
	items: BrowseItem[];
}

export interface Genre {
	id: number;
	name: string | null;
}

export interface Variant {
	key: string;
	label: string;
}

/** An optional qualifier (cut, extra) a claim may add to any variant (decision 0003). */
export interface Qualifier {
	key: string;
	label: string;
	values: (Variant & { aliases: string[]; custom: boolean })[];
}

export interface QueueSummary {
	count: number;
	oldest_at: string | null;
}

/** What the header tells staff, on every page. */
export interface Attention {
	/** Members waiting for a decision on their claim; 0 when this manager can't decide them. */
	completion_requests: number;
	sightings: number;
	/** Enabled sources and consumers that aren't working. */
	problems: { source: string; message: string }[];
}

export interface ReviewQueues {
	sightings: QueueSummary;
	requests: QueueSummary;
	claims: QueueSummary;
}

export interface CatalogStatus {
	next_at: string | null;
	configured: boolean;
	running: boolean;
	worker_checked_in: boolean;
	requested_at: string | null;
	last_started_at: string | null;
	last_success_at: string | null;
	last_error_at: string | null;
	last_error: string | null;
	title_count: number | null;
	season_count: number | null;
	duration_seconds: number | null;
}

export interface WorkerStatus {
	online: boolean;
	heartbeat_at: string | null;
	last_pass_at: string | null;
	tasks: {
		key: string;
		label: string;
		last_run: { finished_at: string; error: string | null } | null;
		requested_at: string | null;
	}[];
}

export interface ExtensionStatusReport {
	/** The release source's or completion consumer's name and label. */
	source: string;
	source_label: string;
	kind: 'source' | 'consumer';
	key: string;
	label: string;
	state: 'ok' | 'degraded' | 'down';
	/** The report is older than it said it would stay current, so it reads "down". */
	stale: boolean;
	detail: string | null;
	reported_at: string;
}

export interface LogEntry {
	id: number;
	/** First and latest occurrence; identical entries within a minute share one row. */
	at: string;
	last_at: string;
	repeat_count: number;
	level: 'warning' | 'error' | 'critical';
	component: string;
	logger: string;
	message: string;
	traceback: string | null;
}

export interface LogPage {
	items: LogEntry[];
	next_before_id: number | null;
}

export interface LogConfig {
	retention_days: number;
	max_rows: number;
}

export interface PointsReportSchedule {
	enabled: boolean;
	/** Monday is 0. */
	weekday: number;
	/** UTC. */
	hour: number;
}

export type Role = 'admin' | 'manager' | 'member';
export type InviteRole = Exclude<Role, 'admin'>;

export interface Member {
	id: number;
	username: string;
	email?: string | null;
	role: Role;
	is_active: boolean;
	created_at: string;
	last_login_at: string | null;
	/** Last used the site or an API token (updated at most every 5 minutes). */
	last_seen_at: string | null;
	active_claims: number;
	avatar_url: string | null;
	api_tokens: number;
	/** Member labels in display order, with who added each (managers). */
	labels: LabelAssignment[];
	two_factor_enabled: boolean;
	/** The group requires two-factor of this member. */
	two_factor_required: boolean;
	/** Admins: when the member asked for a password reset from the sign-in page. */
	reset_requested_at?: string | null;
}

// ---------------------------------------------------------------- member labels

/** A manager-defined label shown next to usernames (docs/scope/member-labels.md). */
export interface MemberLabel {
	id: number;
	/** For custom CSS: data-labels / data-label. Follows the name. */
	slug: string;
	name: string;
	/** #rrggbb */
	color: string;
	/** A Lucide icon name from LABEL_ICONS, or null. */
	icon: string | null;
	colors_name: boolean;
	/** false: only managers see it. */
	visible: boolean;
	position: number;
	/** Contribution: the minimum for members with this label (lowest wins), or null. */
	min_points: number | null;
	/** Contribution: always on track. */
	exempt: boolean;
	/** Forum: members with this label moderate it. */
	forum_moderator: boolean;
	/** Managers only; 0 for members. */
	member_count: number;
}

export interface LabelsInfo {
	labels: MemberLabel[];
	/** Username → label IDs in display order. */
	members: Record<string, number[]>;
	icons: string[];
	max_labels: number;
	max_per_member: number;
}

export interface LabelAssignment {
	label_id: number;
	assigned_by: string | null;
	assigned_at: string;
}

export type LabelFields = Pick<
	MemberLabel,
	'name' | 'color' | 'icon' | 'colors_name' | 'visible' | 'min_points' | 'exempt' | 'forum_moderator'
>;

/** A personal API token for the read API (/api/v1). The token itself is shown once. */
export type ApiTokenScope = 'read' | 'write';

export interface ApiToken {
	id: number;
	name: string;
	scope: ApiTokenScope;
	created_at: string;
	last_used_at: string | null;
}

export interface CreatedApiToken extends ApiToken {
	token: string;
}

export interface Invite {
	id: number;
	role: InviteRole;
	note: string | null;
	status: 'pending' | 'used' | 'revoked' | 'expired';
	created_at: string;
	expires_at: string;
	created_by: string | null;
	used_by: string | null;
}

export interface IssuedLink {
	id: number;
	path: string;
	expires_at: string;
}

export interface LinkInfo {
	kind: 'invite' | 'password_reset';
	role: InviteRole | null;
	username: string | null;
	group_name: string;
}

/** A value of an attribute or a qualifier. The parser finds it by its label or
 * an alias, as whole words, ignoring case and punctuation. */
export interface ValueDef {
	key: string;
	label: string;
	/** Release-name spellings the parser matches, besides the label. */
	aliases: string[];
	/** Attribute values only: other values of the attribute this one also is
	 * (Dolby Vision carries HDR10). Evidence naming both reads as the one that
	 * carries the other. */
	carries?: string[];
}

export interface AttributeDef {
	key: string;
	label: string;
	values: ValueDef[];
	default: string | null;
}

export type QualifierValueDef = ValueDef;

/** How matching reads one release name against a profile (POST /variant-profile/try). */
export interface NameTrial {
	attributes: Record<string, string[]>;
	group: string | null;
	scope: string | null;
	season: number | null;
	outcome: 'ok' | 'ambiguous' | 'none' | 'missing';
	variants: ProfileVariant[];
	missing: string | null;
}

/** PATCH /claims/{id}: fields left out keep their value. */
export interface ClaimEdit {
	season_number?: number | null;
	/** The base variant; `qualifiers` go with it. */
	variant_key?: string;
	qualifiers?: Record<string, string>;
	/** The owner only; null clears them. */
	notes?: string | null;
	/** null clears it. */
	public_label?: string | null;
	confirm?: boolean;
	confirm_unlisted?: boolean;
}

export interface QualifierDef {
	key: string;
	label: string;
	values: QualifierValueDef[];
}

export interface ProfileDef {
	attributes: AttributeDef[];
	variants: Record<string, string>[];
	qualifiers: QualifierDef[];
}

export interface ProfileVariant {
	key: string;
	label: string;
	assignment: Record<string, string>;
}

export type Scope = 'movie' | 'season';

export type ManualCompletionRole = 'manager' | 'admin';

export interface Group {
	name: string;
	scopes: Scope[];
	active_limit: number | null;
	existing_release_rule: 'warn' | 'block';
	lifetime_days: number | null;
	reminder_days: number;
	group_tags: string[];
	/** A release name with no group tag: send it to review, or ignore it. */
	untagged: 'review' | 'ignore';
	tolerance_hours: number;
	manual_completion_role: ManualCompletionRole;
	catalog_refresh_hours: number;
	require_two_factor: TwoFactorLevel;
	nav_hidden: NavItem[];
	profile: {
		version: number;
		definition: ProfileDef;
		/** Cuts etc. members typed in while claiming, by qualifier key. */
		custom_values: Record<string, ValueDef[]>;
		variants: ProfileVariant[];
		attribute_presets: AttributeDef[];
		qualifier_presets: QualifierDef[];
	};
}

export interface ReviewItem {
	claim_id: number;
	variant_key: string;
	reason: 'collision' | 'not_in_profile';
	proposed_key: string | null;
	member: string | null;
	title: string | null;
	media_type: string | null;
	season_number: number | null;
}

export interface ProfileChange {
	version: number;
	rekeyed_claims: number;
	rekeyed_releases: number;
	review: ReviewItem[];
}

export interface ClaimEventInfo {
	kind:
		| 'created'
		| 'renewed'
		| 'extended'
		| 'canceled'
		| 'expired'
		| 'completed'
		| 'withdrawn'
		| 'edited';
	actor: string | null;
	reason: string | null;
	expires_at: string | null;
	at: string;
}

export interface ClaimDetail extends ClaimInfo {
	events: ClaimEventInfo[];
}

export interface HistoryPage {
	total: number;
	page: number;
	page_size: number;
	items: ClaimInfo[];
}

export interface TitleSeason {
	season_number: number;
	name: string | null;
	episode_count: number | null;
	air_date: string | null;
	/** False for a season TMDB doesn't list that has a claim or a release. */
	listed: boolean;
}

/** One part of a TMDB episode group; episodes are in TMDB's default numbering. */
export interface GroupPart {
	name: string | null;
	part_order: number | null;
	episode_count: number | null;
	first_season_number: number | null;
	first_episode_number: number | null;
	last_season_number: number | null;
	last_episode_number: number | null;
	air_date: string | null;
}

/** Another way TMDB splits a series into seasons (decision 0002). Display only. */
export interface EpisodeGroup {
	id: string;
	name: string | null;
	/** 1 original air date, 2 absolute, 3 DVD, 4 digital, 5 story arc, 6 production, 7 TV. */
	type: number | null;
	parts: GroupPart[];
}

/** One tracker's copy of a release. */
export interface SeenOn {
	source: string;
	source_label: string;
	/** What this tracker calls the release. */
	name: string;
	url: string | null;
	/** Its source withdrew it. */
	withdrawn: boolean;
}

/** A release in columns. Display only; null: neither its variant nor its name says. */
export interface ReleaseDetails {
	resolution: string | null;
	/** As the name writes it ("DV HDR10"), else the variant's label. */
	dynamic_range: string | null;
	source: string | null;
	/** The name's own word: "x265" is an encode, "HEVC" an untouched stream. */
	video: string | null;
	audio: string | null;
	/** Every qualifier of the variant: the cut, then extras such as IMAX. */
	cut: string | null;
	/** REPACK, PROPER... */
	version: string | null;
}

/** A release under a search result, with the sources that saw it. */
export interface SearchRelease {
	id: number;
	season_number: number | null;
	variant_label: string;
	name: string | null;
	details: ReleaseDetails;
	seen_on: SeenOn[];
}

/** One title search result (GET /search). */
export interface SearchHit {
	media_type: 'movie' | 'tv';
	tmdb_id: number;
	title: string | null;
	original_title: string | null;
	release_date: string | null;
	poster_path: string | null;
	/** Series only: TMDB's seasons, specials not counted. */
	season_count: number | null;
	/** Active claims on the title, any season or variant. */
	active_claims: number;
	/** Releases that count, any season or variant. */
	releases: number;
	/** A manager blocked new claims on the whole title. */
	blocked: boolean;
	/** Newest releases and where each was seen; only when searched with releases. */
	release_list: SearchRelease[];
}

export interface TitleHistory {
	media_type: 'movie' | 'tv';
	tmdb_id: number;
	title: string | null;
	original_title: string | null;
	release_date: string | null;
	poster_path: string | null;
	imdb_id: string | null;
	overview: string | null;
	tagline: string | null;
	/** TMDB's 0-10 average and the votes behind it. */
	vote_average: number | null;
	vote_count: number | null;
	/** TMDB's release status, e.g. "Returning Series". */
	status: string | null;
	/** Minutes; movies only. */
	runtime: number | null;
	/** Series only. */
	episode_count: number | null;
	popularity: number | null;
	/** ISO 639-1, e.g. "en". */
	original_language: string | null;
	/** ISO 3166-1 codes, e.g. ["US", "GB"]. */
	origin_countries: string[];
	/** Series only: TMDB's type ("Scripted", "Miniseries", …) and last air date. */
	series_type: string | null;
	last_air_date: string | null;
	genres: string[];
	/** False once the title left the catalog. */
	in_catalog: boolean;
	seasons: TitleSeason[];
	episode_groups: EpisodeGroup[];
	claims: ClaimDetail[];
	releases: {
		id: number;
		season_number: number | null;
		variant_key: string;
		variant_label: string;
		title: string;
		name: string | null;
		first_seen_at: string;
		details: ReleaseDetails;
		seen_on: SeenOn[];
	}[];
	/** Managers' blocks on new claims, whole-title block first (docs/scope/blocked-titles.md). */
	blocks: TitleBlock[];
	/** Tracker requests for the title, open first. */
	requests: TrackerRequest[];
}

/** A block on new claims. season_number null blocks the whole title. */
export interface TitleBlock {
	id: number;
	season_number: number | null;
	reason: string;
	blocked_at: string;
}

export interface BlockRow extends TitleBlock {
	media_type: 'movie' | 'tv';
	tmdb_id: number;
	updated_at: string;
	title: string | null;
	blocked_by: string | null;
	/** Active claims the block covers; they stay. */
	active_claims: number;
}

export interface BlockPage {
	total: number;
	page: number;
	page_size: number;
	items: BlockRow[];
}

export interface BlockIn {
	media_type: 'movie' | 'tv';
	tmdb_id: number;
	season_number: number | null;
	reason: string;
}

export type SuggestionWork = Omit<WorkRef, 'variant_key'> & { variant_key?: string | null };

export interface HiddenWork extends SuggestionWork {
	title: string | null;
}

export const PALETTE_TOKENS = [
	'bg',
	'surface',
	'raised',
	'row',
	'input',
	'text',
	'muted',
	'subtle',
	'border',
	'accent',
	'accent-text',
	'button',
	'button-text',
	'danger'
] as const;
export type PaletteToken = (typeof PALETTE_TOKENS)[number];
export interface Palette {
	light: Partial<Record<PaletteToken, string>>;
	dark: Partial<Record<PaletteToken, string>>;
}

export type BrandingImage = 'logo' | 'favicon' | 'background';

export interface Branding {
	site_name: string;
	logo_url: string | null;
	favicon_url: string | null;
	/** The picture behind the sign-in page and invite and reset links. */
	background_url: string | null;
	/** The user guide's address when this server serves it (ENC0RE_DOCS_PATH). */
	docs_url: string | null;
	/** The built-in theme's palette. */
	palette: Palette;
	default_scheme: 'dark' | 'light' | 'system';
	/** Every theme a visitor can pick; the built-in one (id null) first. */
	themes: ThemeChoice[];
	default_theme_id: number | null;
	site_css_url: string | null;
	/** Whether members may add personal CSS. */
	personal_css: boolean;
	seasonal: Seasonal;
}

export interface ThemeChoice {
	id: number | null;
	name: string;
	css_url: string | null;
}

export interface Theme {
	id: number;
	name: string;
	palette: Palette;
	css: string;
}

export interface Asset {
	file: string;
	label: string;
	bytes: number;
	url: string;
}

/** Manager view of theming (GET /api/theming). */
export interface Theming {
	site_css: string;
	personal_css: boolean;
	default_theme_id: number | null;
	seasonal: Seasonal;
	themes: Theme[];
	assets: Asset[];
}

export interface AppearanceSettings extends Appearance {
	custom_css: string;
	personal_css: boolean;
}

export class ApiError extends Error {
	constructor(
		public status: number,
		message: string,
		/** Stable machine code for rule errors (e.g. `taken`, `confirm_release`). */
		public code: string | null = null,
		/** The full error detail, for extra fields such as `owner`. */
		public data: Record<string, unknown> = {}
	) {
		super(message);
	}
}

export interface WorkRef {
	media_type: 'movie' | 'tv';
	tmdb_id: number;
	season_number: number | null;
	variant_key: string;
}

export interface Eligibility {
	title: string;
	variant_label: string;
	owner: string | null;
	owner_since: string | null;
	releases: { id: number; title: string; first_seen_at: string }[];
	existing_release_rule: 'warn' | 'block';
	active_claims: number;
	claim_limit: number | null;
	blocked: string | null;
	blocked_message: string | null;
	needs_confirmation: boolean;
	/** Seasons: TMDB's season numbers, and whether it lists this one (null for movies). */
	listed_seasons: number[] | null;
	season_listed: boolean;
	/** Set when TMDB doesn't list the season: createClaim then needs confirmUnlisted. */
	unlisted_message: string | null;
	/** Open tracker requests this claim would answer, highest reward first. */
	requested_on: { source: string; url: string | null; reward_amount: number | null; reward_unit: string | null }[];
}

export interface ClaimCompletionRequest {
	claim_id: number;
	title: string;
	season_number: number | null;
	variant_label: string;
	member: string;
	requested_at: string;
	reason: string;
	release_url: string | null;
}

export interface ClaimInfo extends WorkRef {
	id: number;
	member: string;
	variant_label: string;
	title: string;
	state: 'active' | 'completed' | 'canceled' | 'expired';
	created_at: string;
	renewed_at: string | null;
	expires_at: string | null;
	expiring_soon: boolean;
	closed_at: string | null;
	close_reason: string | null;
	completion: Completion | null;
	completion_request_pending: boolean;
	/** The owner's private notes; null for everyone else. */
	notes: string | null;
	/** Free text every member sees ("REPACK"); it never affects matching. */
	public_label: string | null;
	/** The title's TMDB poster (a season's is its series'), when the catalog has one. */
	poster_path: string | null;
	/** The catalog's year: a movie's release, a series' first air date. */
	year: number | null;
}

/** What completed a claim (automatic: the matched release; manual: maybe nothing). */
export interface Completion {
	mode: 'automatic' | 'manual';
	release_id: number | null;
	release_name: string | null;
	source: string | null;
	source_item_id: string | null;
	published_at: string | null;
	url: string | null;
}

/** trusted: completes claims; review: waits for a manager; observe: records, never completes. */
export type SourceMode = 'trusted' | 'review' | 'observe';

export interface ReleaseSource {
	id: number;
	name: string;
	label: string;
	mode: SourceMode;
	enabled: boolean;
	created_at: string;
	last_batch_at: string | null;
	last_batch_size: number | null;
	checkpoint: string | null;
	sightings: number;
	pending: number;
	unresolved: number;
	ignored: number;
}

export interface ReleaseSourceCreated extends ReleaseSource {
	/** Shown once; the server keeps only its hash. */
	token: string;
}

/** One release of the group's, as members see it (Releases). */
export interface ReleaseItem {
	id: number;
	media_type: 'movie' | 'tv';
	tmdb_id: number;
	season_number: number | null;
	variant_key: string;
	variant_label: string;
	title: string;
	poster_path: string | null;
	name: string | null;
	group_tag: string | null;
	published_at: string | null;
	first_seen_at: string;
	details: ReleaseDetails;
	/** One entry per sighting, oldest first; several can share a source. */
	seen_on: (SeenOn & { published_at: string })[];
}

/** One manager action in the activity log (docs/scope/activity-log.md). */
export interface ActivityEntry {
	id: number;
	at: string;
	/** null when the account was deleted; actor_name keeps its name. */
	actor_id: number | null;
	actor_name: string;
	action: string;
	area: string;
	/** Follows the actor's name; "{target}" marks where the target goes. */
	sentence: string;
	target_type: string;
	target_id: number | null;
	target_label: string;
	/** `changes` maps a field to [before, after], or null for long text that changed. */
	details: Record<string, unknown> & { changes?: Record<string, [unknown, unknown] | null> };
}

export interface ActivityPage {
	total: number;
	page: number;
	page_size: number;
	items: ActivityEntry[];
	areas: { key: string; name: string }[];
	actors: { id: number; username: string }[];
	/** The filtered target's newest recorded name; null without a target filter. */
	target_label: string | null;
}

/** Group stats (docs/scope/stats.md). Months are YYYY-MM, in UTC. */
export interface StatsMonth {
	month: string;
	releases: number;
	movies: number;
	seasons: number;
	episodes: number;
}

export interface StatsMember {
	id: number;
	username: string;
	active: boolean;
	movies: number;
	seasons: number;
	episodes: number;
	last_completed_at: string | null;
	/** Only for managers with the contribution module on; otherwise null. */
	points: number | null;
	points_all_time: number | null;
}

export interface Stats {
	start: string;
	end: string;
	totals: {
		releases: number;
		movies: number;
		seasons: number;
		episodes: number;
		members_completed: number;
		active_claims: number;
		active_members: number;
	};
	months: StatsMonth[];
	members: StatsMember[];
	/** Years with a completion or a release, newest first. */
	years: number[];
	/** True when members carry points. */
	points: boolean;
}

export interface ReleasePage {
	items: ReleaseItem[];
	total: number;
	page: number;
	page_size: number;
	sources: { name: string; label: string }[];
	variants: { key: string; label: string }[];
	qualifiers: Qualifier[];
}

export type SightingStatus = 'pending' | 'matched' | 'unresolved' | 'ignored' | 'dismissed';

/** What a manager said a release is (POST /sightings/{id}/resolve). */
export interface SightingResolution {
	/** Attribute or qualifier key -> value key; null: no value of that qualifier. */
	attributes?: Record<string, string | null>;
	title?: { media_type: 'movie' | 'tv'; tmdb_id: number };
	season?: number;
}

export interface Sighting {
	id: number;
	source: string;
	source_label: string;
	source_mode: SourceMode;
	source_item_id: string;
	raw_name: string;
	url: string | null;
	published_at: string;
	ingested_at: string;
	updated_at: string;
	status: SightingStatus;
	reason: string | null;
	message: string | null;
	detail: string | null;
	evidence: Record<string, unknown>;
	external_ids: { tmdb?: { media_type: 'movie' | 'tv'; id: number }; imdb?: string; tvdb?: number };
	parsed: {
		group: string | null;
		scope: string | null;
		season: number | null;
		episode: number | null;
		attributes: Record<string, string[]>;
	} | null;
	release_id: number | null;
	release_name: string | null;
	/** The manager who confirmed a sighting from a review-mode source. */
	confirmed_by: string | null;
	confirmed_at: string | null;
	/** A manager's resolution, applied over the name, the adapter's evidence and
	 * the external IDs. */
	resolved: SightingResolution | null;
	resolved_by: string | null;
	claim: {
		id: number;
		title: string;
		member: string;
		state: ClaimInfo['state'];
		season_number: number | null;
		variant_key: string;
	} | null;
	attempts: number;
	last_error: string | null;
	/** Its source withdrew the item; it comes back if sent again. */
	withdrawn_at: string | null;
}

export interface SightingPage {
	items: Sighting[];
	total: number;
	page: number;
	page_size: number;
	unresolved: number;
	/** Reasons under the status, source and text filters, most common first. */
	reasons: { code: string; label: string; count: number }[];
}

/** One action on every sighting the review filters select. */
export interface SightingBulk {
	action: 'dismiss' | 'rematch' | 'resolve';
	status: string;
	source_id: number | null;
	q: string | null;
	reason: string | null;
	note?: string | null;
	attributes?: Record<string, string | null>;
}

/** A completion consumer (contract 2.0): a program that polls for events with its token. */
export interface ConsumerInfo {
	name: string;
	label: string;
	/** A disabled consumer is refused; its events wait until it is enabled again. */
	enabled: boolean;
	/** False for a consumer carried over from an older install, until a new token is made. */
	has_token: boolean;
	events: string[];
	first_seen_at: string | null;
	last_poll_at: string | null;
	last_success_at: string | null;
	last_error_at: string | null;
	/** The consumer's own words about its last failed delivery. */
	last_error: string | null;
	pending: number;
	failed: number;
	delivered: number;
}

export interface ConsumerCreated extends ConsumerInfo {
	/** Shown once. */
	token: string;
}

export interface Delivery {
	id: number;
	event_id: string;
	consumer: string;
	status: 'pending' | 'delivered' | 'failed';
	attempts: number;
	next_attempt_at: string;
	last_error: string | null;
	delivered_at: string | null;
	/** One of the event types in docs/reference/contracts/completion-event.md. */
	event_type: string;
	claim_id: number | null;
	title: string | null;
	created_at: string;
}

export type ChecklistVisibility = 'private' | 'group';

export interface ChecklistInfo {
	name: string;
	description: string;
}

export interface ChecklistSummary extends ChecklistInfo {
	id: number;
	owner: string | null;
	visibility: ChecklistVisibility;
	updated_at: string;
}

/** A list on the Lists page, with its progress. */
export interface ChecklistCard extends ChecklistSummary {
	item_count: number;
	done_count: number;
}

/** A GET that may answer "not modified" (null) when the ETag still matches. */
export interface Fresh<T> {
	data: T;
	etag: string | null;
}

export interface ChecklistItem {
	id: number;
	title: string;
	note: string;
	done: boolean;
}

export interface ChecklistDetail extends ChecklistSummary {
	can_edit: boolean;
	can_manage: boolean;
	items: ChecklistItem[];
	members: { user_id: number; username: string; can_edit: boolean }[];
}

let csrfToken: string | null = null;

export function setCsrfToken(token: string | null) {
	csrfToken = token;
}

async function failure(res: Response): Promise<ApiError> {
	const data = await res.json().catch(() => null);
	const detail = data?.detail;
	return new ApiError(res.status, typeof detail === 'string' ? detail : `Request failed (${res.status})`);
}

/** Upload a branding image as the raw request body (the server sniffs the type). */
async function uploadImage(kind: BrandingImage, file: File): Promise<Branding> {
	const res = await fetch(`/api/branding/${kind}`, {
		method: 'PUT',
		headers: { 'X-CSRF-Token': csrfToken ?? 'anonymous', Accept: 'application/json' },
		body: file,
		credentials: 'same-origin'
	});
	if (!res.ok) throw await failure(res);
	return res.json();
}

/** Upload the signed-in member's avatar as the raw request body. */
async function uploadAvatar(file: File): Promise<{ avatar_url: string | null }> {
	const res = await fetch('/api/account/avatar', {
		method: 'PUT',
		headers: { 'X-CSRF-Token': csrfToken ?? 'anonymous', Accept: 'application/json' },
		body: file,
		credentials: 'same-origin'
	});
	if (!res.ok) throw await failure(res);
	return res.json();
}

/** Upload a CSS asset (font or image) as the raw request body. */
async function uploadAsset(file: File): Promise<Asset> {
	const res = await fetch(`/api/theming/assets?label=${encodeURIComponent(file.name)}`, {
		method: 'POST',
		headers: { 'X-CSRF-Token': csrfToken ?? 'anonymous', Accept: 'application/json' },
		body: file,
		credentials: 'same-origin'
	});
	if (!res.ok) throw await failure(res);
	return res.json();
}

/** Send a file to a tool. A release takes it with `file_ids`; one no release takes is removed after a day. */
async function uploadToolFile(toolId: number, file: File): Promise<ToolFile> {
	const res = await fetch(`/api/tools/${toolId}/files?name=${encodeURIComponent(file.name)}`, {
		method: 'POST',
		headers: { 'X-CSRF-Token': csrfToken ?? 'anonymous', Accept: 'application/json' },
		body: file,
		credentials: 'same-origin'
	});
	const data = await res.json().catch(() => null);
	if (!res.ok) throw errorFrom(res.status, data);
	return data as ToolFile;
}

async function request<T>(
	method: string,
	path: string,
	body?: unknown,
	signal?: AbortSignal
): Promise<T> {
	const headers: Record<string, string> = { Accept: 'application/json' };
	if (method !== 'GET') headers['X-CSRF-Token'] = csrfToken ?? 'anonymous';
	if (body !== undefined) headers['Content-Type'] = 'application/json';

	const res = await fetch(`/api${path}`, {
		method,
		headers,
		body: body === undefined ? undefined : JSON.stringify(body),
		credentials: 'same-origin',
		signal
	});
	if (res.status === 204) return undefined as T;
	const data = await res.json().catch(() => null);
	if (!res.ok) throw errorFrom(res.status, data);
	return data as T;
}

/** GET `path`, or null when it hasn't changed since the response tagged `etag`. */
async function getIfChanged<T>(path: string, etag: string | null, signal?: AbortSignal): Promise<Fresh<T> | null> {
	const headers: Record<string, string> = { Accept: 'application/json' };
	if (etag) headers['If-None-Match'] = etag;
	// The browser keeps no copy of API answers (no-store), so the tag is ours to send.
	const res = await fetch(`/api${path}`, { headers, credentials: 'same-origin', cache: 'no-store', signal });
	if (res.status === 304) return null;
	const data = await res.json().catch(() => null);
	if (!res.ok) throw errorFrom(res.status, data);
	return { data: data as T, etag: res.headers.get('ETag') };
}

function errorFrom(status: number, data: { detail?: unknown } | null): ApiError {
	const detail = data?.detail as Record<string, unknown> | string | { msg?: string }[] | undefined;
	if (detail && typeof detail === 'object' && !Array.isArray(detail) && 'code' in detail) {
		return new ApiError(status, String(detail.message), String(detail.code), detail);
	}
	const message =
		typeof detail === 'string'
			? detail
			: Array.isArray(detail)
				? detail.map((d) => d.msg).join(' ')
				: `Request failed (${status})`;
	return new ApiError(status, message);
}

// Pages that only read the group (Browse, Suggestions, the claim form) need its
// scopes and variants before their own request. Keep them for a minute so
// moving between those pages skips that wait; a save in Settings clears it.
// Settings pages call api.group() and always get fresh values.
const GROUP_CACHE_MS = 60_000;
let groupCache: { at: number; value: Promise<Group> } | null = null;

function cachedGroup(): Promise<Group> {
	if (!groupCache || Date.now() - groupCache.at > GROUP_CACHE_MS) {
		const entry = { at: Date.now(), value: request<Group>('GET', '/group') };
		groupCache = entry;
		// Don't keep a failure: the next caller tries again.
		entry.value.catch(() => {
			if (groupCache === entry) groupCache = null;
		});
	}
	return groupCache.value;
}

function clearingGroup<T>(pending: Promise<T>): Promise<T> {
	return pending.finally(() => (groupCache = null));
}

export const api = {
	checklists: (etag: string | null = null) => getIfChanged<ChecklistCard[]>('/lists', etag),
	createChecklist: (body: ChecklistInfo & { visibility: ChecklistVisibility }) =>
		request<{ id: number }>('POST', '/lists', body),
	checklist: (id: number, etag: string | null = null, signal?: AbortSignal) =>
		getIfChanged<ChecklistDetail>(`/lists/${id}`, etag, signal),
	updateChecklist: (id: number, body: ChecklistInfo) =>
		request<void>('PATCH', `/lists/${id}`, body),
	deleteChecklist: (id: number) => request<void>('DELETE', `/lists/${id}`),
	addChecklistItems: (id: number, text: string) =>
		request<void>('POST', `/lists/${id}/items`, { text }),
	updateChecklistItem: (id: number, item: number, body: Partial<Omit<ChecklistItem, 'id'>>) =>
		request<void>('PATCH', `/lists/${id}/items/${item}`, body),
	deleteChecklistItem: (id: number, item: number) =>
		request<void>('DELETE', `/lists/${id}/items/${item}`),
	setChecklistVisibility: (id: number, visibility: ChecklistVisibility) =>
		request<void>('PUT', `/lists/${id}/visibility`, { visibility }),
	shareChecklist: (id: number, username: string, can_edit: boolean) =>
		request<void>('PUT', `/lists/${id}/members`, { username, can_edit }),
	unshareChecklist: (id: number, user: number) =>
		request<void>('DELETE', `/lists/${id}/members/${user}`),
	version: () => request<{ version: string; revision?: string; modified?: boolean }>('GET', '/version'),
	session: () => request<SessionInfo>('GET', '/session'),
	setup: (group_name: string, username: string, password: string, setup_token: string) =>
		request<SessionInfo>('POST', '/setup', { group_name, username, password, setup_token }),
	login: (username: string, password: string) =>
		request<LoginResult>('POST', '/auth/login', { username, password }),
	loginTwoFactor: (challenge: string, code: string) =>
		request<SessionInfo>('POST', '/auth/login/two-factor', { challenge, code }),
	contactEmail: () => request<{ email: string | null }>('GET', '/account/email'),
	updateContactEmail: (email: string | null, current_password: string) =>
		request<{ email: string | null }>('PUT', '/account/email', { email, current_password }),
	changePassword: (current_password: string, new_password: string) =>
		request<void>('PUT', '/account/password', { current_password, new_password }),
	twoFactor: () => request<TwoFactorStatus>('GET', '/account/two-factor'),
	startTwoFactor: (password: string) =>
		request<TwoFactorEnrolment>('POST', '/account/two-factor', { password }),
	confirmTwoFactor: (code: string) =>
		request<RecoveryCodes>('POST', '/account/two-factor/confirm', { code }),
	newRecoveryCodes: (password: string, code: string) =>
		request<RecoveryCodes>('POST', '/account/two-factor/recovery-codes', { password, code }),
	turnOffTwoFactor: (password: string, code: string) =>
		request<TwoFactorStatus>('DELETE', '/account/two-factor', { password, code }),
	resetMemberTwoFactor: (id: number) => request<void>('POST', `/members/${id}/two-factor/reset`),
	logout: () => request<void>('POST', '/auth/logout'),
	browse: (params: URLSearchParams) => request<BrowsePage>('GET', `/browse?${params}`),
	genres: (mediaType: string) =>
		request<Genre[]>('GET', `/genres?media_type=${encodeURIComponent(mediaType)}`),
	variants: () => request<Variant[]>('GET', '/variants'),
	qualifiers: () => request<Qualifier[]>('GET', '/qualifiers'),
	/** Add a cut (or other value) that is not on the list; a name already there returns that value. */
	addQualifierValue: (qualifier: string, label: string, aliases: string[] = []) =>
		request<Qualifier['values'][number]>('POST', `/qualifiers/${encodeURIComponent(qualifier)}/values`, {
			label,
			aliases
		}),

	contributionSettings: () => request<ContributionSettings>('GET', '/contribution/settings'),
	updateContributionSettings: (
		patch: Partial<Omit<ContributionSettings, 'unbackfilled' | 'backfilled'>> & { backfill?: boolean }
	) => request<ContributionSettings>('PATCH', '/contribution/settings', patch),
	myContribution: (all = false) =>
		request<ContributionMember>('GET', `/contribution/me${all ? '?all=true' : ''}`),
	dismissContributionNotice: () => request<void>('POST', '/contribution/notice/dismiss'),
	contributionMembers: (status?: ContributionStatus) =>
		request<ContributionSummary[]>('GET', `/contribution/members${status ? `?status=${status}` : ''}`),
	memberContribution: (id: number, all = false) =>
		request<ContributionMember>('GET', `/contribution/members/${id}${all ? '?all=true' : ''}`),
	adjustContribution: (
		id: number,
		points: number,
		reason: string,
		earnedOn: string | null = null,
		category: ContributionCategory | null = null
	) =>
		request<ContributionMember>('POST', `/contribution/members/${id}/adjustments`, {
			points,
			reason,
			earned_on: earnedOn,
			category
		}),
	setEntryPoints: (entryId: number, points: number, reason: string) =>
		request<ContributionMember>('PUT', `/contribution/entries/${entryId}/points`, { points, reason }),
	recomputeContribution: (id: number) =>
		request<{ changed: number }>('POST', `/contribution/members/${id}/recompute`),
	toolsSettings: () => request<ToolsSettings>('GET', '/tools/settings'),
	updateToolsSettings: (patch: Partial<ToolsSettings>) =>
		request<ToolsSettings>('PATCH', '/tools/settings', patch),
	tools: (q = '') => request<ToolsPage>('GET', `/tools${q ? `?q=${encodeURIComponent(q)}` : ''}`),
	createTool: (body: ToolFields) => request<ToolInfo>('POST', '/tools', body),
	updateTool: (id: number, patch: Partial<ToolFields>) =>
		request<ToolInfo>('PATCH', `/tools/${id}`, patch),
	deleteTool: (id: number) => request<void>('DELETE', `/tools/${id}`),
	orderTools: (ids: number[]) => request<void>('PUT', '/tools/order', { ids }),
	createToolRelease: (toolId: number, body: ReleaseFields) =>
		request<ToolRelease>('POST', `/tools/${toolId}/releases`, body),
	updateToolRelease: (id: number, patch: Partial<Omit<ReleaseFields, 'announce'>>) =>
		request<ToolRelease>('PATCH', `/tools/releases/${id}`, patch),
	uploadToolFile,
	discardToolFile: (id: number) => request<void>('DELETE', `/tools/files/${id}`),
	deleteToolRelease: (id: number) => request<void>('DELETE', `/tools/releases/${id}`),
	ackTool: (toolId: number, releaseId: number | null, acked: boolean) =>
		request<ToolCounts>('PUT', `/tools/${toolId}/ack`, { release_id: releaseId, acked }),
	ackAllTools: (releases: Record<number, number>) =>
		request<ToolCounts>('POST', '/tools/ack-all', { releases }),
	previewMarkdown: (text: string) => request<{ html: string }>('POST', '/tools/preview', { text }),
	forumSettings: () => request<{ enabled: boolean }>('GET', '/forum/settings'),
	updateForumSettings: (patch: { enabled?: boolean }) =>
		request<{ enabled: boolean }>('PATCH', '/forum/settings', patch),
	forumCategories: () => request<ForumCategories>('GET', '/forum/categories'),
	createForumCategory: (body: ForumCategoryFields) =>
		request<ForumCategoryBrief>('POST', '/forum/categories', body),
	updateForumCategory: (id: number, patch: Partial<ForumCategoryFields>) =>
		request<ForumCategoryBrief>('PATCH', `/forum/categories/${id}`, patch),
	deleteForumCategory: (id: number) => request<void>('DELETE', `/forum/categories/${id}`),
	orderForumCategories: (ids: number[]) => request<void>('PUT', '/forum/categories/order', { ids }),
	forumTopics: (slug: string, page = 1) =>
		request<ForumTopics>('GET', `/forum/categories/${encodeURIComponent(slug)}/topics?page=${page}`),
	createForumTopic: (slug: string, body: ForumTopicFields) =>
		request<{ id: number; post_id: number; category_slug: string; state: 'draft' | 'published' }>(
			'POST',
			`/forum/categories/${encodeURIComponent(slug)}/topics`,
			body
		),
	forumTopic: (id: number, params: URLSearchParams) =>
		request<ForumTopicPage>('GET', `/forum/topics/${id}?${params}`),
	updateForumTopic: (id: number, patch: ForumTopicPatch) =>
		request<ForumTopicRow>('PATCH', `/forum/topics/${id}`, patch),
	publishForumTopic: (id: number) => request<ForumTopicRow>('POST', `/forum/topics/${id}/publish`),
	deleteForumTopic: (id: number) => request<void>('DELETE', `/forum/topics/${id}`),
	replyForumTopic: (id: number, body: string) =>
		request<ForumPostSaved>('POST', `/forum/topics/${id}/posts`, { body }),
	editForumPost: (id: number, body: string) =>
		request<ForumPostSaved>('PATCH', `/forum/posts/${id}`, { body }),
	removeForumPost: (id: number) => request<ForumPostSaved>('POST', `/forum/posts/${id}/remove`),
	restoreForumPost: (id: number) => request<ForumPostSaved>('POST', `/forum/posts/${id}/restore`),
	markForumRead: (topicId: number, postId: number) =>
		request<{ unread: number }>('POST', `/forum/topics/${topicId}/read`, { post_id: postId }),
	markForumAllRead: (categoryId: number | null = null) =>
		request<{ unread: number }>('POST', '/forum/read-all', { category_id: categoryId }),
	forumSearch: (q: string, page = 1) =>
		request<ForumSearch>('GET', `/forum/search?q=${encodeURIComponent(q)}&page=${page}`),
	forumNews: () => request<{ items: ForumNewsItem[] }>('GET', '/forum/news'),
	dismissForumNews: (topicId: number) => request<void>('POST', `/forum/news/${topicId}/dismiss`),
	forumTitleTopics: (mediaType: string, tmdbId: number) =>
		request<{ topics: ForumTopicRow[] }>('GET', `/forum/titles/${mediaType}/${tmdbId}`),
	previewForumMarkdown: (text: string) => request<{ html: string }>('POST', '/forum/preview', { text }),
	catalogStatus: () => request<CatalogStatus>('GET', '/catalog/status'),
	attention: () => request<Attention>('GET', '/settings/overview/attention'),
	reviewQueues: () => request<ReviewQueues>('GET', '/settings/overview/review-queues'),
	requestCatalogRefresh: () => request<CatalogStatus>('POST', '/catalog/refresh'),
	workerStatus: () => request<WorkerStatus>('GET', '/worker-status'),
	extensionStatus: () =>
		request<ExtensionStatusReport[]>('GET', '/settings/overview/extension-status'),
	logs: (q: URLSearchParams) => request<LogPage>('GET', `/settings/logs?${q}`),
	logComponents: () => request<string[]>('GET', '/settings/logs/components'),
	logConfig: () => request<LogConfig>('GET', '/settings/logs/config'),
	updateLogConfig: (body: LogConfig) => request<LogConfig>('PUT', '/settings/logs/config', body),
	pointsReport: () => request<PointsReportSchedule>('GET', '/settings/points-report'),
	updatePointsReport: (body: PointsReportSchedule) =>
		request<PointsReportSchedule>('PUT', '/settings/points-report', body),
	requestCoreTask: (key: string) => request('POST', `/worker-status/tasks/${key}`),

	members: () => request<Member[]>('GET', '/members'),
	removeMemberAvatar: (id: number) => request<Member>('DELETE', `/members/${id}/avatar`),
	uploadAvatar,
	removeAvatar: () => request<{ avatar_url: null }>('DELETE', '/account/avatar'),
	/** Username to avatar URL, for members who have one. */
	avatars: () => request<Record<string, string>>('GET', '/avatars'),
	updateMember: (id: number, patch: { role?: Role; is_active?: boolean; username?: string; email?: string | null }) =>
		request<Member>('PATCH', `/members/${id}`, patch),
	setMemberLabels: (id: number, labelIds: number[]) =>
		request<LabelAssignment[]>('PUT', `/members/${id}/labels`, { label_ids: labelIds }),
	labels: () => request<LabelsInfo>('GET', '/labels'),
	createLabel: (body: LabelFields) => request<MemberLabel>('POST', '/labels', body),
	updateLabel: (id: number, patch: Partial<LabelFields>) =>
		request<MemberLabel>('PATCH', `/labels/${id}`, patch),
	deleteLabel: (id: number) => request<void>('DELETE', `/labels/${id}`),
	orderLabels: (ids: number[]) => request<void>('PUT', '/labels/order', { ids }),
	dismissResetRequest: (id: number) => request<void>('DELETE', `/members/${id}/reset-request`),
	/** Signed out: ask the Admins for a reset link. Answers the same for any username. */
	requestPasswordReset: (username: string) =>
		request<void>('POST', '/auth/reset-request', { username }),
	issuePasswordReset: (id: number, hours = 24) =>
		request<IssuedLink>('POST', `/members/${id}/password-reset`, { hours }),
	invites: () => request<Invite[]>('GET', '/invites'),
	createInvite: (role: InviteRole, days: number, note: string) =>
		request<IssuedLink>('POST', '/invites', { role, days, note: note || null }),
	revokeInvite: (id: number) => request<void>('POST', `/invites/${id}/revoke`),
	apiTokens: () => request<ApiToken[]>('GET', '/account/tokens'),
	createApiToken: (name: string, scope: ApiTokenScope = 'read') =>
		request<CreatedApiToken>('POST', '/account/tokens', { name, scope }),
	revokeApiToken: (id: number) => request<void>('DELETE', `/account/tokens/${id}`),
	memberApiTokens: (userId: number) => request<ApiToken[]>('GET', `/members/${userId}/tokens`),
	revokeMemberApiToken: (userId: number, id: number) =>
		request<void>('DELETE', `/members/${userId}/tokens/${id}`),

	group: () => request<Group>('GET', '/group'),
	/** The group, possibly a minute old: for pages that only read it. */
	cachedGroup,
	updateGroup: (patch: {
		name?: string;
		scopes?: Scope[];
		active_limit?: number | null;
		existing_release_rule?: 'warn' | 'block';
		lifetime_days?: number | null;
		reminder_days?: number;
		group_tags?: string[];
		untagged?: 'review' | 'ignore';
		tolerance_hours?: number;
		manual_completion_role?: ManualCompletionRole;
		catalog_refresh_hours?: number;
		require_two_factor?: TwoFactorLevel;
		nav_hidden?: NavItem[];
	}) =>
		clearingGroup(request<Group>('PATCH', '/group', patch)),
	previewProfile: (def: ProfileDef) =>
		request<ProfileChange>('POST', '/variant-profile/preview', def),
	applyProfile: (def: ProfileDef) =>
		clearingGroup(request<ProfileChange>('PUT', '/variant-profile', def)),
	profileReview: () => request<ReviewItem[]>('GET', '/variant-profile/review'),

	/** `qualifiers`: qualifier key -> value key; an empty value means none. */
	checkClaim: (work: WorkRef, qualifiers: Record<string, string> = {}) => {
		const q = new URLSearchParams({
			media_type: work.media_type,
			tmdb_id: String(work.tmdb_id),
			variant_key: work.variant_key
		});
		if (work.season_number !== null) q.set('season_number', String(work.season_number));
		for (const [k, v] of Object.entries(qualifiers)) if (v) q.append('qualifier', `${k}=${v}`);
		return request<Eligibility>('GET', `/claims/check?${q}`);
	},
	createClaim: (
		work: WorkRef,
		opts: {
			confirm?: boolean;
			confirmUnlisted?: boolean;
			qualifiers?: Record<string, string>;
			notes?: string | null;
			publicLabel?: string | null;
		} = {}
	) =>
		request<ClaimInfo>('POST', '/claims', {
			...work,
			qualifiers: Object.fromEntries(Object.entries(opts.qualifiers ?? {}).filter(([, v]) => v)),
			confirm: opts.confirm ?? false,
			confirm_unlisted: opts.confirmUnlisted ?? false,
			notes: opts.notes || null,
			public_label: opts.publicLabel || null
		}),
	editClaim: (id: number, edit: ClaimEdit) =>
		request<ClaimInfo>('PATCH', `/claims/${id}`, {
			...edit,
			...(edit.qualifiers && {
				qualifiers: Object.fromEntries(Object.entries(edit.qualifiers).filter(([, v]) => v))
			})
		}),
	deleteClaim: (id: number) => request<void>('DELETE', `/claims/${id}`),
	tryName: (name: string, definition?: ProfileDef) =>
		request<NameTrial>('POST', '/variant-profile/try', { name, definition: definition ?? null }),
	cancelClaim: (id: number, reason?: string) =>
		request<ClaimInfo>('POST', `/claims/${id}/cancel`, { reason: reason || null }),
	history: (q: URLSearchParams) => request<HistoryPage>('GET', `/claims/history?${q}`),
	/** Titles by name, TMDB link or ID, or IMDb ID, best first. */
	search: (q: string, limit = 10, signal?: AbortSignal, withReleases = false) =>
		request<SearchHit[]>(
			'GET',
			`/search?${new URLSearchParams({ q, limit: String(limit), ...(withReleases ? { with_releases: 'true' } : {}) })}`,
			undefined,
			signal
		),
	titleHistory: (mediaType: string, tmdbId: number) =>
		request<TitleHistory>('GET', `/titles/${mediaType}/${tmdbId}/history`),
	blocks: (page = 1, pageSize = 50) =>
		request<BlockPage>('GET', `/blocks?page=${page}&page_size=${pageSize}`),
	setBlock: (body: BlockIn) =>
		request<{ block: BlockRow; active_claims: number }>('PUT', '/blocks', body),
	deleteBlock: (id: number) => request<void>('DELETE', `/blocks/${id}`),
	suggestions: (q: URLSearchParams) => request<BrowsePage>('GET', `/suggestions?${q}`),
	hideSuggestion: (work: SuggestionWork[]) => request<void>('POST', '/suggestions/hide', work),
	unhideSuggestion: (work: SuggestionWork[]) => request<void>('POST', '/suggestions/unhide', work),
	hiddenSuggestions: () => request<HiddenWork[]>('GET', '/suggestions/hidden'),
	requestSuggestionRemoval: (tmdb_id: number, reason: string) =>
		request<void>('POST', '/suggestions/removals', { tmdb_id, reason }),
	suggestionRemovals: (view: 'pending' | 'removed', page: number, pageSize: number) =>
		request<{ total: number; items: SuggestionRemoval[] }>(
			'GET', `/suggestions/removals?view=${view}&page=${page}&page_size=${pageSize}`
		),
	decideSuggestionRemoval: (id: number, decision: RemovalDecision) =>
		request<void>('PUT', `/suggestions/removals/${id}/decision`, { decision }),
	restoreSuggestion: (id: number) => request<void>('PUT', `/suggestions/removals/${id}/restore`),
	inbox: (page: number, pageSize: number, signal?: AbortSignal) =>
		request<{ total: number; items: InboxNotice[] }>(
			'GET', `/inbox?page=${page}&page_size=${pageSize}`, undefined, signal
		),
	inboxCounts: (signal?: AbortSignal) => request<InboxCounts>('GET', '/inbox/counts', undefined, signal),
	markNoticeRead: (id: number) => request<InboxNotice>('PUT', `/inbox/${id}/read`),
	branding: () => request<Branding>('GET', '/branding'),
	updateBranding: (patch: {
		site_name?: string | null;
		palette?: Palette | null;
		default_scheme?: Branding['default_scheme'] | null;
	}) =>
		request<Branding>('PATCH', '/branding', patch),
	uploadBrandingImage: uploadImage,
	deleteBrandingImage: (kind: BrandingImage) =>
		request<Branding>('DELETE', `/branding/${kind}`),
	theming: () => request<Theming>('GET', '/theming'),
	updateTheming: (patch: {
		site_css?: string;
		personal_css?: boolean;
		default_theme_id?: number | null;
		seasonal?: Seasonal;
	}) =>
		request<Theming>('PATCH', '/theming', patch),
	createTheme: (body: { name: string; palette?: Palette; css?: string }) =>
		request<Theme>('POST', '/theming/themes', body),
	updateTheme: (id: number, patch: { name?: string; palette?: Palette; css?: string }) =>
		request<Theme>('PATCH', `/theming/themes/${id}`, patch),
	deleteTheme: (id: number) => request<void>('DELETE', `/theming/themes/${id}`),
	/** Resolves when the CSS would be accepted; throws ApiError (422) with the reason. */
	checkCss: (css: string) => request<void>('POST', '/theming/check-css', { css }),
	uploadAsset,
	deleteAsset: (file: string) => request<void>('DELETE', `/theming/assets/${encodeURIComponent(file)}`),
	appearance: () => request<AppearanceSettings>('GET', '/account/appearance'),
	updateAppearance: (patch: Partial<Pick<AppearanceSettings, 'theme_id' | 'color_scheme' | 'custom_css' | 'seasonal_effects' | 'time_zone' | 'date_format'>>) =>
		request<AppearanceSettings>('PATCH', '/account/appearance', patch),
	requestClaimCompletion: (id: number, reason: string, release_url: string | null) =>
		request<void>('POST', `/claims/${id}/completion-request`, { reason, release_url }),
	myClaims: () => request<ClaimInfo[]>('GET', '/me/claims'),
	activeClaims: () => request<ClaimInfo[]>('GET', '/claims/active'),
	renewClaim: (id: number) => request<ClaimInfo>('POST', `/claims/${id}/renew`),
	extendClaim: (id: number, days: number, reason: string) =>
		request<ClaimInfo>('POST', `/claims/${id}/extend`, { days, reason }),

	sources: () => request<ReleaseSource[]>('GET', '/sources'),
	sourceJobs: () => request<SourceJob[]>('GET', '/source-jobs'),
	queueSourceJob: (id: number, job: string) => request('POST', `/source-jobs/${id}/${job}`),
	createSource: (name: string, label: string, mode: SourceMode) =>
		request<ReleaseSourceCreated>('POST', '/sources', { name, label, mode }),
	updateSource: (id: number, patch: { label?: string; mode?: SourceMode; enabled?: boolean }) =>
		request<ReleaseSource>('PATCH', `/sources/${id}`, patch),
	rotateSourceToken: (id: number) =>
		request<ReleaseSourceCreated>('POST', `/sources/${id}/rotate-token`),
	requests: (q: URLSearchParams) => request<RequestPage>('GET', `/requests?${q}`),
	requestReview: (page = 1) => request<RequestPage>('GET', `/requests/review?page=${page}&page_size=25`),
	setRequestTitle: (
		id: number,
		body: { media_type: 'movie' | 'tv'; tmdb_id: number; season_number: number | null }
	) => request<TrackerRequest>('POST', `/requests/${id}/title`, body),
	dismissRequest: (id: number, reason: string) =>
		request<TrackerRequest>('POST', `/requests/${id}/dismiss`, { reason: reason || null }),
	requestSettings: () => request<{ strip: boolean }>('GET', '/requests/settings'),
	updateRequestSettings: (patch: { strip?: boolean }) =>
		request<{ strip: boolean }>('PATCH', '/requests/settings', patch),
	sightings: (q: URLSearchParams) => request<SightingPage>('GET', `/sightings?${q}`),
	releases: (q: URLSearchParams) => request<ReleasePage>('GET', `/releases?${q}`),
	activity: (q: URLSearchParams) => request<ActivityPage>('GET', `/activity?${q}`),
	stats: (q: URLSearchParams) => request<Stats>('GET', `/stats?${q}`),
	dismissSighting: (id: number, reason: string) =>
		request<Sighting>('POST', `/sightings/${id}/dismiss`, { reason: reason || null }),
	rematchSighting: (id: number) => request<Sighting>('POST', `/sightings/${id}/rematch`),
	/** Count what a bulk action would touch (changes nothing). */
	previewSightingBulk: (body: SightingBulk) =>
		request<{ count: number }>('POST', '/sightings/bulk', { ...body, dry_run: true }),
	/** Run it; refused (409) if the count is no longer `expected`. */
	sightingBulk: (body: SightingBulk, expected: number) =>
		request<{ count: number }>('POST', '/sightings/bulk', { ...body, expected }),
	confirmSighting: (id: number, updated_at: string) =>
		request<Sighting>('POST', `/sightings/${id}/confirm`, { updated_at }),
	/** Say what the release is (variant, title, season), then match it again. */
	resolveSighting: (id: number, updated_at: string, resolution: SightingResolution) =>
		request<Sighting>('POST', `/sightings/${id}/resolve`, { updated_at, ...resolution }),
	/** Forget a resolution and its confirmation, then match the sighting again. */
	clearResolution: (id: number, updated_at: string) =>
		request<Sighting>(
			'DELETE',
			`/sightings/${id}/resolve?updated_at=${encodeURIComponent(updated_at)}`
		),
	completionRequests: () => request<ClaimCompletionRequest[]>('GET', '/completion-requests'),
	reviewCompletionRequest: (item: ClaimCompletionRequest, decision: 'approve' | 'decline', reason: string) =>
		request<void>('POST', `/claims/${item.claim_id}/completion-decision`, {
			requested_at: item.requested_at,
			decision,
			reason: reason || null
		}),
	completeClaim: (id: number, reason: string, sighting: Sighting | null) =>
		request<{ id: number; state: string }>('POST', `/claims/${id}/complete`, {
			reason,
			sighting_id: sighting?.id ?? null,
			sighting_updated_at: sighting?.updated_at ?? null
		}),
	consumers: () => request<ConsumerInfo[]>('GET', '/consumers'),
	createConsumer: (name: string, label: string, events: string[]) =>
		request<ConsumerCreated>('POST', '/consumers', { name, label, events }),
	updateConsumer: (name: string, patch: { label?: string; events?: string[]; enabled?: boolean }) =>
		request<ConsumerInfo>('PATCH', `/consumers/${encodeURIComponent(name)}`, patch),
	rotateConsumerToken: (name: string) =>
		request<ConsumerCreated>('POST', `/consumers/${encodeURIComponent(name)}/rotate-token`),
	deleteConsumer: (name: string) => request<void>('DELETE', `/consumers/${encodeURIComponent(name)}`),
	deliveries: (status: Delivery['status'] = 'failed') =>
		request<Delivery[]>('GET', `/deliveries?status=${status}`),
	retryDelivery: (id: number) => request<void>('POST', `/deliveries/${id}/retry`),

	linkInfo: (token: string) => request<LinkInfo>('GET', `/links/${encodeURIComponent(token)}`),
	acceptInvite: (token: string, username: string, password: string) =>
		request<SessionInfo>('POST', `/invites/accept/${encodeURIComponent(token)}`, {
			username,
			password
		}),
	resetPassword: (token: string, password: string) =>
		request<LoginResult>('POST', `/password-reset/${encodeURIComponent(token)}`, { password })
};

export interface SourceJob {
	source_id: number;
	source: string;
	job: string;
	label: string;
	enabled: boolean;
	online: boolean;
	queued?: { at: string } | null;
	result?: 'running' | 'succeeded' | 'failed' | 'interrupted' | null;
	started_at?: string | null;
	finished_at?: string | null;
	next_at?: string | null;
	duration?: number | null;
	error?: string | null;
}
