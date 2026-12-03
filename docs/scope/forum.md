# Scope: forum

Status: **draft** 2026-12-03, waiting on the owner's decisions below.

Owner's shape so far (2026-12-03):
- A **basic forum** as an optional module, per PROJECT_PLAN's "Optional site modules" table.
- **News is folded into the forum** as a category, not a module of its own.
- Announcements go out as **events to extensions** (like `tool.released`), not through a webhook in core.

## Problem

Groups talk in chat today, where decisions and how-tos scroll away. They need a place on the site for:
- threads that stay findable: encoding questions, release discussion, rules, guides;
- staff announcements (News), with drafts that stay private until published;
- moderation: pin what matters, lock what's settled, remove what breaks the rules.

PROJECT_PLAN's table:
- **Basic forum:** "Categories, topics, replies, and moderation permissions. Include locking and pinning topics." Works when "members can discuss a release and moderators can lock a topic. Permissions apply to both the page and API."
- **News** (now a forum category): "Authorized staff draft, preview, and publish announcements. Display published posts on the site with author and timestamp." Works when "a draft stays private until publication."

## Proposal

**Module.** The forum is optional and off by default.
- Setting: `forum.enabled` (default off).
- When it's off, the nav link is hidden and every route except settings answers 404 `module_disabled`. The data stays. Same pattern as Tools: `require_enabled`, plus `forum_enabled` on `GET /api/session` (through `auth._modules()`).

**Who can do what.**
- **Members** read every category they can see, start topics where the category allows it, reply to open topics, and edit their own posts.
- **Moderators** (decision 1) pin, lock, move and remove topics, remove posts, and start topics in staff-only categories.
- **Managers** do everything moderators do, plus manage categories and the module's settings.

**Categories (managers).** A category has:
- a name: unique, 1–60 characters, and a slug that follows it (`/forum/<slug>`);
- a description: plain text, at most 300 characters;
- a position (Up/Down buttons, as with labels and tools);
- **who can start topics:** members, or moderators only (decision 2);
- **replies:** on or off (a News category might want comments off);
- **announce:** whether new topics publish an event (decision 4).

Deleting a category needs it to be empty: move or delete its topics first. That avoids an accidental cascade over years of threads.

**Topics.** A topic has:
- a title: 1–150 characters;
- a first post (the topic's body);
- an author, a category, `pinned`, `locked`;
- a state, draft or published (decision 3);
- an optional linked title: a movie, or a series with an optional season, from the catalog (decision 5).

Lists show pinned topics first, then the rest by last activity, 30 per page.

**Posts.** A post has:
- a body: Markdown, 1–20,000 characters, rendered and cleaned by `enc0re/markdown.py` (the Tools renderer: raw HTML and images off, links get `rel`);
- the author, the time, and who edited it last and when (shown as "edited").

Rules:
- Authors edit their own posts in topics that aren't locked. Moderators can edit any post.
- **Removing** a post (author or moderator) keeps the row and shows "Removed by …" in its place, so replies that quote it still make sense. Moderators can restore it.
- A topic's first post can't be removed on its own: removing it means deleting the topic (moderators, after a confirmation, or the author while the topic has no replies).
- A locked topic takes no new replies and no edits, except from moderators.
- "Quote" on a post inserts `> @user wrote:` and the quoted text into the reply box. No other mention or notification machinery.

**Unread.** Per member and topic, the last post they've seen is stored when they open a page of it.
- A topic with newer posts shows "New" and links to the first unread post.
- Category lists show how many topics have new posts.
- "Mark all read" per category and for the whole forum.
- A member who joins later starts with everything read, so a new member's first visit isn't a wall of "New".

**Search.** One box on `/forum` searches topic titles and post bodies (PostgreSQL full-text, `simple` config, so it works for any language). Results list the topic and the matching post. Removed posts and drafts are never found by others.

**News on the site (decision 3).** A category marked "News" gets its latest 3 published topics shown above Browse, each with title, author, time and the first paragraph; a "Dismiss" per member hides one until the next. Without such a category nothing shows.

**Events (consumer contract 1.3, decision 4).**
- Publishing a topic in a category with "announce" on writes `forum.topic_published` through the outbox, in the same transaction.
- Consumers opt in by naming the type in `events`, as with `tool.released`.
- Payload, version 1:

```json
{
  "event_id": "…",
  "type": "forum.topic_published",
  "version": 1,
  "occurred_at": "…",
  "category": {"id": 2, "name": "News", "slug": "news"},
  "topic": {"id": 41, "title": "…", "path": "/forum/news/41",
            "author": "…", "published_at": "…", "body": "<Markdown source>"}
}
```

  - `path` is relative, as in `tool.released`.
  - Replies, edits, moves and deletions publish nothing.
- The test kit's `sample_event` and rules follow, and `test_testkit.py` checks they agree.

**Storage.** Migration `0010`:
- `forum_category`: id, name (unique, case-insensitive), slug unique, description, position, topic_policy (`members` | `moderators`), replies_enabled, announce, is_news, created_at.
- `forum_topic`: id, category_id → `forum_category` (RESTRICT), title, author_id → `app_user` SET NULL, pinned, locked, state (`draft` | `published`), media_type / tmdb_id / season (nullable, checked together), created_at, published_at, last_post_at, last_post_id, reply_count. Index on (category_id, pinned desc, last_post_at desc).
- `forum_post`: id, topic_id → `forum_topic` CASCADE, author_id SET NULL, body, search vector (generated), created_at, edited_at, edited_by SET NULL, removed_at, removed_by SET NULL. Index on (topic_id, id); GIN on the search vector.
- `forum_read`: member_id → `app_user` CASCADE, topic_id CASCADE, last_post_id; primary key (member_id, topic_id).
- `forum_news_dismissal` (if decision 3 takes the site notice): member_id, topic_id.
- Decision 1 adds `member_label.forum_moderator` (bool, default false).

**API (browser), under `/api/forum`.**
- Settings (managers; work while the module is off): `GET /settings`, `PATCH /settings`.
- Categories: `GET /categories` (with unread counts); managers `POST`, `PATCH /categories/{id}`, `DELETE /categories/{id}`, `PUT /categories/order`.
- Topics: `GET /categories/{slug}/topics?page=`, `POST /categories/{slug}/topics` (with `draft`), `GET /topics/{id}?page=` (or `?post={id}` to land on that post's page), `PATCH /topics/{id}` (title, and for moderators `pinned`, `locked`, `category_id`), `POST /topics/{id}/publish`, `DELETE /topics/{id}`.
- Posts: `POST /topics/{id}/posts`, `PATCH /posts/{id}`, `POST /posts/{id}/remove`, `POST /posts/{id}/restore`.
- Reading: `POST /topics/{id}/read` (`{post_id}`), `POST /read-all` (optional `category_id`).
- `GET /search?q=&page=`, `POST /preview` (any member, for the editor).
- Every rule above is enforced in these routes, not only hidden in the page (PROJECT_PLAN: "permissions apply to both the page and API").
- `GET /api/session` gains `forum_enabled` and `forum_unread` (topics with new posts), for the nav badge.

**Frontend.**
- `/forum`: categories with descriptions, topic and post counts, last post, unread count; search box.
- `/forum/<slug>`: topic list (pinned first, "New" markers, pages), "New topic" where allowed.
- `/forum/<slug>/<id>`: posts with avatars and `MemberName` (labels show), quote, edit, remove; moderator bar (pin, lock, move, delete); reply box with Write/Preview (`MarkdownField` from Tools).
- Settings → Forum: the switch and the category list (after Tools).
- Title page: "Discussion" with topics linked to that title, and "Start a topic" (decision 5).
- Nav link "Forum" with the unread count.

## Decisions for the owner

1. **Who moderates.** There are two roles, manager and member.
   - *Recommended:* a "Forum moderator" tick on member labels (G10). Members with such a label moderate every category; managers always do. No new role.
   - Alternative: managers only.
   - Alternative: moderators per category (a label per category). More flexible, about half a day more.
2. **Staff-only categories.**
   - *Recommended:* per category, "who can start topics" (members or moderators only) and "replies on/off". Everyone sees every category. News is a moderators-only category.
   - Alternative: also a "visible to moderators only" category, for a staff room. About half a day more.
3. **News.**
   - *Recommended:* drafts for any topic (only the author and moderators see them until published), plus a per-category "News" tick that shows its latest 3 topics above Browse, dismissable per member.
   - Alternative: drafts only, no notice outside the forum; members find News in its category.
4. **Announcing topics.**
   - *Recommended:* `forum.topic_published` for categories with "announce" on (consumer contract 1.3), so the group's chat announcer can post News. Replies never announce.
   - Alternative: no forum events in the first version.
5. **Linking topics to titles** (PROJECT_PLAN: "members can discuss a release").
   - *Recommended:* an optional linked title (movie, or series with an optional season) on a topic; the title page lists its topics and has "Start a topic".
   - Alternative: no link; members paste the title's URL.
6. **Read API.**
   - *Recommended:* nothing in the first version.
   - Alternative: `GET /api/v1/forum/news` for an external tool or bot. Read API 1.7.

## Out of scope

- Mentions and notifications (beyond unread markers), subscriptions, email.
- Reactions, polls, signatures, user titles (labels cover that).
- Images and attachments (links only, as in Tools).
- Private messages.
- Per-label category visibility (beyond decision 2's alternative).
- Post history (only "edited by … at …").
- Rate limits and spam filters (members are invited).
- Importing an old forum (G8's import format could add it later).

## Tests

- **Module:** off answers 404 `module_disabled` on every route except settings and keeps the data; session flags follow.
- **Permissions, on the API:** a member gets 403 for pin, lock, move, delete, restore, category edits, and starting a topic in a moderators-only category; a reply to a locked topic or to a category with replies off answers 409; editing someone else's post answers 403; anonymous gets 401. Moderator rights come from the label and go when the label is removed.
- **Drafts:** invisible to other members in lists, topic pages, search, unread counts and events; publishing writes one event in an announcing category and none elsewhere.
- **Posts:** removed posts show the placeholder and drop out of search; restore brings them back; the first post can't be removed alone.
- **Unread:** new posts mark the topic; opening a page records the last post; mark-all; a new member starts read; counts on the session.
- **Validation:** lengths, unique category names, slugs follow renames, a category with topics can't be deleted.
- **Markdown:** raw HTML and `javascript:` links stripped (shared renderer).
- **Events:** exact keys; only consumers that name the type get it; the test kit agrees.
- **Lists:** pinned first, then last activity; pagination; `?post=` lands on the right page.

## Estimate

About 6 days with the recommendations:
- backend and tests: 2.5 days;
- events, contract and test kit: half a day;
- frontend: 2.5 days (three pages, editor, moderator bar, settings, title-page link, News notice);
- browser pass: half a day.
