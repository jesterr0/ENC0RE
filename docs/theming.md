# Theming and custom CSS

How a group (managers) and its members change the look of the site, and which hooks stay stable between versions.

## Layers

Stylesheets apply in this order. A later layer wins over an earlier one when selectors have the same specificity.

1. **Built-in styles** (`frontend/src/app.css` and each component's styles).
2. **Site CSS:** Settings → Themes and CSS → Site CSS. Applies to everyone, under every theme.
3. **Theme:** the theme's palette, then its CSS. Visitors get the default theme; members can pick another on their Account page.
4. **Personal CSS:** a member's own CSS, seen only by them. Managers can turn this off for everyone.

The built-in theme, "Default", has a palette (Settings → Themes and CSS → Default → Edit colours) and no CSS of its own; use site CSS for that.

Dark and light are a separate choice from the theme. Every palette has a value for each, and a member's choice of scheme is stored on their account.

## Limits

Every stylesheet is checked when it is saved, and again when it is previewed:

- At most 100 KB.
- No `@import` or `@namespace`.
- `url()`, `src()` and the addresses in `image-set()` may point only at a file uploaded under **Files for CSS** (`/media/asset-…`), at the logo or favicon, at `data:`, or at a fragment such as `url(#blur)`. Nothing loads from other sites. This keeps visitors' IP addresses, and anything a selector could reveal about the page, on this site.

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
| `--accent` | Buttons, links, focus rings, the current nav tab |
| `--accent-text` | Text on an accent background |
| `--danger` | Errors and warnings |

Read a token with `var(--accent)`. It already resolves to the current scheme. To write a value for both schemes in one rule, use `light-dark()`:

```css
.site-header {
	border-block-end: 2px solid light-dark(#2f5f2f, #7fb07f);
}
```

Text tokens should keep at least 4.5:1 contrast with the surfaces they sit on. The palette editor warns when they don't.

## Type, spacing and shape tokens

| Token | Default |
| --- | --- |
| `--font-sans`, `--font-mono` | System font stacks |
| `--text-xs` … `--text-2xl` | 0.8rem … 1.75rem |
| `--space-1` … `--space-6` | 0.25rem … 2rem |
| `--radius-sm`, `--radius-md`, `--radius-lg` | 6px, 10px, 14px |
| `--page-width` | 72rem; some pages set their own |

## Stable hooks

These stay stable between versions. A change to one is called out in the release notes.

**Pages:** `<body data-page="…">` names the page: `browse`, `suggestions`, `claims`, `history`, `title`, `releases`, `members`, `settings`, `account`, `login`, `setup`, `join`, `reset`.

```css
body[data-page='browse'] main {
	--page-width: 90rem;
}
```

**Classes:**

| Selector | What it is |
| --- | --- |
| `.site-header`, `.site-brand`, `.site-nav`, `.site-account` | The header, the site name and logo, the main navigation, the link to the Account page |
| `.site-footer` | The footer with the TMDB notice (the notice itself must stay visible) |
| `main` | Each page's content |
| `.card` | A panel |
| `.field` | A label with its input and hint |
| `.muted`, `.subtle`, `.error` | Secondary text, hint text, error text |
| `button`, `button.secondary` | Primary and outlined buttons |
| `.table-wrapper` | Wraps every data table |
| `.work-card` | A movie or series card on Browse and Suggestions |
| `.poster` | A poster image or its placeholder |
| `.state`, `.state-open`, `.state-claimed`, `.state-released` | A work's claim state |
| `.title-head` | The poster header on a title page |
| `dialog` | Dialogs, such as the claim dialog |

Anything not listed here, including the generated `svelte-…` classes, may change in any version.

## Specificity of component styles

Styles written inside components carry one extra class of specificity (`.work-card.svelte-abc123`), so `.work-card { … }` in custom CSS loses to them. Prefer changing a token, which reaches every component. To restyle a component's own rule, repeat the class once, or add `!important`:

```css
.work-card.work-card {
	border-radius: 0;
}
```
