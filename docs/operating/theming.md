# Theming and custom CSS

How a group (managers) and its members change the look of the site, and which hooks stay stable between versions.

## Layers

Stylesheets apply in this order. A later layer wins over an earlier one when selectors have the same specificity.

1. **Built-in styles** (`frontend/src/app.css` and each component's styles).
2. **Site CSS:** Settings → Themes and CSS → Site CSS. Applies to everyone, under every theme.
3. **Theme:** the theme's palette, then its CSS. Visitors get the default theme; members can pick another on their Account page.
4. **Personal CSS:** a member's own CSS, seen only by them. Managers can turn this off for everyone.

The built-in theme, "Default", has a palette (Settings → Themes and CSS → Default → Edit colours) and no CSS of its own; use site CSS for that.

Dark and light are a separate choice from the theme. Every palette has a value for each, and a member's choice of scheme is stored on their account. The scheme in use is on the root element, `html[data-scheme='dark']` or `html[data-scheme='light']`, if a rule should apply to one only.

### Why custom CSS wins

All the built-in styles sit in CSS cascade layers: the global ones in `base`, each component's own in `components`, and the utility classes on menus, dialogs and drop-down lists in `utilities` (under them, Tailwind's `properties` and `theme`). Site, theme and personal CSS are not layered, and unlayered CSS beats layered CSS whatever the selector. So `button { border-radius: 0 }` in site CSS restyles every native button, and `.work-card { border-radius: 0 }` restyles every work card, with no need for `!important` or a more specific selector.

A few things still win over your CSS; see [When a rule still loses](#when-a-rule-still-loses).

## Limits

Every stylesheet is checked when it is saved, and again when it is previewed:

- At most 100 KB.
- No `@import` or `@namespace`.
- `url()`, `src()` and the addresses in `image-set()` may point only at a file uploaded under **Files for CSS** (`/media/asset-…`), at the logo, favicon or sign-in background, at `data:`, or at a fragment such as `url(#blur)`. Nothing loads from other sites. This keeps visitors' IP addresses, and anything a selector could reveal about the page, on this site.

Errors name the line and column.

## Fonts and images

Upload WOFF2 or WOFF fonts and PNG, JPEG, WebP, GIF or SVG images (up to 1 MB each, 50 files) under **Files for CSS**, then use the address it shows:

```css
@font-face {
	font-family: 'Group Sans';
	src: url(/media/asset-0123456789abcdef.woff2) format('woff2');
	font-display: swap;
}
:root {
	--font-sans: 'Group Sans', system-ui, sans-serif;
}
```

## Colour tokens

Each token has a light and a dark value. Set those raw values to change one scheme (`--accent-dark: #7fb07f`). The palette editor writes these for you.

| Token | Used for |
| --- | --- |
| `--bg` | Page background |
| `--surface` | Cards, panels, the header |
| `--raised` | Dialogs and menus |
| `--row` | Alternate table rows, list rows |
| `--input` | Form fields |
| `--text` | Body text |
| `--muted` | Secondary text |
| `--subtle` | Hints and metadata |
| `--border` | Borders |
| `--accent` | Links, focus rings, the current nav tab |
| `--button` | Filled buttons and checked boxes |
| `--button-text` | Text on `--button` |
| `--danger` | Errors and warnings |

`--accent-text` is kept only for palettes saved before buttons had their own tokens. A scheme that sets `accent` or `accent-text` but neither button token keeps its buttons in its accent (`--button-dark: var(--accent-dark)`). Set either button token to stop that.

Read a token with `var(--accent)`. It already resolves to the current scheme. To write a value for both schemes in one rule, use `light-dark()`:

```css
.site-header {
	border-block-end: 2px solid light-dark(#2f5f2f, #7fb07f);
}
```

Text tokens should keep at least 4.5:1 contrast with the surfaces they sit on. The palette editor warns when they don't.

### Snow colour

Seasonal snow (`branding.seasonal`) draws in `--snow-color`: white in the dark scheme and a cool grey (`#9fb3c8`) in the light one, where white would vanish. Set it in a theme or site CSS to change both, or under `[data-scheme='light']` for one.

### Sign-in background

With a **Sign-in background** uploaded (**Settings → Branding**), the sign-in page and the invite and reset pages show it behind a scrim in the page colour, and their `<main>` gets the class `on-picture`, a translucent panel. Restyle them with `.app-sign-in-backdrop` (the picture; its `::after` is the scrim) and `main.on-picture`.

## Type, spacing and shape tokens

| Token | Default |
| --- | --- |
| `--font-sans`, `--font-mono` | System font stacks |
| `--text-xs` … `--text-2xl` | 0.8rem … 1.75rem |
| `--space-1` … `--space-6` | 0.25rem … 2rem |
| `--radius-sm`, `--radius-md`, `--radius-lg`, `--radius-xl` | 6px, 8px, 10px, 14px. Controls and panels use `lg`, dialogs `xl`. |
| `--control-height` | 2rem. Height of text fields, drop-downs and the file button, and of the shadcn-style buttons. Plain buttons size to their text, about 2px taller at this value. |
| `--page-width` | 72rem; some pages set their own |

## Stable hooks

These stay stable between versions. A change to one is called out in the release notes.

**Pages:** `<body data-page="…">` names the page: `home` (the page after sign-in), `browse`, `search`, `suggestions`, `claims`, `history`, `title`, `releases`, `members`, `settings`, `account`, `login`, `setup`, `join`, `reset`.

```css
body[data-page='browse'] main {
	--page-width: 90rem;
}
```

**Classes:**

| Selector | What it is |
| --- | --- |
| `.site-header`, `.site-brand`, `.site-nav` | The header, the site name and logo (it links home), the main navigation |
| `.home`, `.home-columns`, `.home-status`, `.home-activity`, `.home-suggestions` | The home page, its two columns, and its My status, Recent activity and Suggestions sections (News and open requests use `.forum-news` and `.request-strip`) |
| `.site-nav-menu` | A drop-down menu of the main navigation (Browse, Claims, Releases, Manage) and its submenus, in the portal |
| `.site-menu-button`, `.site-drawer` | Below 64rem: the menu button that replaces `.site-nav`, and the side drawer it opens with the same links |
| `.site-search`, `.site-search-list` | The header's title search box, and its list of suggestions (`[role='option'][aria-selected='true']` is the highlighted one) |
| `.site-search-link` | Below 40rem: the search button that replaces `.site-search` and opens the search page |
| `.search-page`, `.search-hit` | The search page (`/search`) and one result |
| `.seen-badges`, `.seen-badge` | The row of tracker badges wherever releases are listed: title pages, the releases page, search and the home page. `.seen-badge[data-source="slug"]` is one source (colour it per tracker), and `[data-state="seen"\|"missing"\|"withdrawn"]` says whether that source has the release |
| `.release-table` | The table of releases on a title page. Narrow screens hide it and show one line per release instead |
| `.release-line` | A release on one line ("2160p · DV HDR10 · x265 · …") |
| `.release-names` | The Names row under a release, with every tracker's name for it |
| `.site-scheme` | The sun and moon button that switches dark and light |
| `.site-account`, `.site-account-menu` | The avatar and name button in the header, and the menu it opens (Account, Sign out) |
| `.site-footer` | The footer with the TMDB notice (the notice itself must stay visible) and the version. Signed-in members only |
| `main` | Each page's content |
| `.card` | A panel |
| `.field` | A label with its input and hint |
| `.file-button` | The button that opens a file picker (logo, favicon, sign-in background, avatar, files for CSS). It is a `button.secondary`; the picker itself is a hidden input next to it |
| `.muted`, `.subtle`, `.error`, `.ok` | Secondary text, hint text, error text, success text |
| `.member-name`, `.avatar` | A username with its avatar in front (claim owners, history); the avatar or initial circle itself |
| `.member-name[data-labels]`, `.member-name-text`, `.member-name-icon[data-label]` | A username's member labels: `data-labels` holds the slugs of the labels the viewer can see (`[data-labels~="encoder"]` selects one), `.member-name-text` is the name (coloured by a label that colours names), `.member-name-icon` each label's icon after it |
| `.member-label[data-label]` | A label shown as a chip (Members, Account, Contribution, Settings). The slug follows the label's name: renaming a label changes it |
| `.member-labels-menu` | The Members page's menu for picking a member's labels (in the portal) |
| `.feedback` | Where the result of a save appears, beside the button that was pressed |
| `button`, `button.secondary` | Filled (`--button`) and outlined buttons |
| `.app-select`, `.app-select-menu` | A drop-down list's button, and the list it opens |
| `.app-dialog`, `.app-dialog-title` | A dialog, such as the claim dialog, and its heading |
| `.app-segmented` | A view switch such as Cards / Table; the chosen option has `[aria-pressed='true']` |
| `.table-wrapper` | Wraps every data table |
| `.work-card` | A movie or series card on Browse and Suggestions |
| `.contribution-status`, `.contribution-notice` | A member's contribution status badge (with `.status-on_track`, `.status-at_risk`, `.status-below` or `.status-new`); the at-risk or below notice under the header |
| `.poster` | A poster image or its placeholder |
| `.state`, `.state-claimed`, `.state-released` | A work's claim state |
| `.season-unlisted` | The "not on TMDB" marker on a season TMDB doesn't list (it has a claim or a release) |
| `.title-head`, `.facts` | The poster header on a title page; its list of details (dates, status, language, rating, …) |
| `.copy-button` | A button that copies text (a title with its year, a TMDB or IMDb ID); `[data-copied]` or `[data-failed]` for two seconds after a click |
| `.external-id[data-site]` | A title page's TMDB or IMDb pill (`data-site` is `tmdb` or `imdb`): the label opens the site, the `.copy-button` beside it copies the ID |
| `.title-blocks`, `.title-blocked-badge`, `.title-blocked` | A title page's list of blocks on new claims; the "Blocked" badge on Browse, Suggestions and a title page's season; the block reason in the claim dialog |
| `.block-dialog` | The managers' dialog that blocks a title or edits a block |
| `.nav-count`, `.nav-count.important` | The count on a nav link or menu button (a menu button adds up the counts inside it): open Requests, Tools the member hasn't confirmed (`.important` while one of them is an important release), Forum topics with new posts, and for staff what waits under Review (`.important` while a member has asked for a completion) and source problems (always `.important`) |
| `.markdown` | Text written in Markdown and rendered by the server (tool descriptions, changelogs, forum posts, the editor's preview) |
| `.tools-page`, `.tool[data-tool]`, `.tool.outdated` | The Tools page; a tool's card (`data-tool` is its id, and `id="tool-<id>"` is its link target); a tool whose newest release the member hasn't confirmed |
| `.tools-important`, `.tool-important-badge` | The "Important updates" list at the top of Tools; the "Important" badge on a release |
| `.tool-dialog`, `.release-dialog` | The managers' dialogs that add or edit a tool and a release |
| `.button-link` | A link styled as the primary button ("New topic") |
| `.forum-page`, `.forum-category[data-category]`, `.forum-category.unread` | The forum's front page; a category's card (`data-category` is its slug); one with topics that have new posts |
| `.forum-category-page`, `.forum-topics`, `.forum-topic-row[data-topic]`, `.forum-topic-row.unread` | A category's page; its topic table; a topic's row (`data-topic` is its id); a row with new posts |
| `.forum-topic-page`, `.forum-post[data-post]`, `.forum-post.new-post`, `.forum-post.removed` | A topic's page; a post (`data-post` is its id, `id="post-<id>"` its link target); posts the member hadn't seen; a removed post's placeholder |
| `.forum-tag[data-tag]` | A forum tag: `pinned`, `locked`, `draft`, `new`, `staff` (moderators only), `news` |
| `.forum-new-page`, `.forum-search-page`, `.forum-search-hit` | Starting a topic; forum search and one result (matches are in `<mark>`) |
| `.forum-news`, `.forum-news-item` | The News topics on the home page |
| `.title-discussion` | A title page's forum topics |
| `.pager` | Page links under a paged list (`aria-current="page"` on the current one) |

Anything not listed here may change in any version. That includes the generated `svelte-…` classes, `data-slot` attributes, and utility classes such as `rounded-lg` or `px-2.5` on menus, dialogs and drop-down lists.

**Menus, drop-down lists, dialogs and tooltips open at the end of the page**, outside the element that opened them. A selector such as `.site-header .site-account-menu` finds nothing; use the menu's own class (`.site-account-menu`).

## When a rule still loses

Your CSS beats every built-in rule on its own. These are the exceptions:

- **Values computed per item and set inline**, which beat any stylesheet: the colour of a member's name and label icon, an avatar's size, the position of a pop-up (the Stats chart's tooltip, a combo box's list). Add `!important` to override one.
- **`[hidden]` elements** stay hidden, whatever display your CSS gives them.
- **Your own sheets against each other.** Site CSS comes first, then the theme, then personal CSS; a later sheet wins a tie, and inside one sheet the usual specificity applies.
- **A layer of your own.** Don't wrap your CSS in `@layer`. A layer named `base`, `components` or `utilities` joins the built-in one and competes with it on specificity instead of beating it.

Prefer changing a token where one exists; it reaches every component at once.

### Writing styles inside the app

Contributors: put each component's `<style>` rules inside `@layer components { … }`, so that custom CSS keeps winning over them.

```svelte
<style>
	@layer components {
		.work-card {
			border-radius: var(--radius-lg);
		}
	}
</style>
```

The layer order is declared at the top of `<head>` in `frontend/src/app.html`, ahead of every stylesheet. Without it, a component's stylesheet that loads before `app.css` would put `components` first, below `base`.
