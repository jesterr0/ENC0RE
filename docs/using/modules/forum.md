# Forum

The forum is the group's discussion space: categories, topics and posts — including the title-page discussions and the home page's **News**. It is **off by default**; an Admin turns it on under **Settings → Modules**.

## For members

- **Forum** (`/forum`) lists the categories you can see, with topic and post counts and unread markers (the nav badge counts topics with new posts).
- **Topics** live in categories; each shows its posts, and you reply inline. **New topic** (`/forum/new`) starts one; **search** (`/forum/search`) finds old ones.
- **Title pages** carry their own discussion: topics about that title, linked from the title view.
- **News** is the forum's job: the newest topics appear in the home page's News section. Groups that want announcements fold them into a news category rather than run a separate module.

## For staff

Moderators — members with the group's **forum moderator label** ([member labels](../managers/members.md#member-labels)), plus staff — get delete and edit controls on posts and topics.

## Settings

**Settings → Modules → Forum**: the module switch (Admin), and the forum's own options (staff, once it's on). Turning it off hides its pages, navigation, the News notice and its endpoints, and blocks them — categories, topics and posts are kept.

## Integration

Completion consumers can receive `forum.topic_published` events (categories with Announce on) to announce new topics elsewhere — e.g. a chat room. See the [completion consumer contract](../../reference/contracts/completion-event.md) and [guide](../../extensions/completion-consumer.md).