// Every component's <style> sits in `@layer components` (docs/operating/theming.md).
//
// Site, theme and personal CSS are unlayered, so they beat any built-in rule
// that is layered, whatever its selector. A component style left outside the
// layer would carry Svelte's extra class of specificity and beat custom CSS
// again. Run by `pnpm run check`.

import { readFileSync, readdirSync, statSync } from 'node:fs';
import { join, relative } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = fileURLToPath(new URL('..', import.meta.url));
const SRC = join(ROOT, 'src');
const STYLE = /<style([^>]*)>([\s\S]*?)<\/style>/g;
const LAYER_ORDER = '@layer properties, theme, base, components, utilities;';

/** The top-level rules of a stylesheet, comments and quoted text ignored. */
function topLevel(css) {
	css = css.replace(/\/\*[\s\S]*?\*\//g, '');
	const rules = [];
	let depth = 0;
	let start = 0;
	let quote = '';
	for (let i = 0; i < css.length; i++) {
		const ch = css[i];
		if (quote) {
			if (ch === quote) quote = '';
		} else if (ch === '"' || ch === "'") {
			quote = ch;
		} else if (ch === '{') {
			depth++;
		} else if (ch === '}') {
			depth--;
			if (depth === 0) {
				rules.push(css.slice(start, i + 1).trim());
				start = i + 1;
			}
		} else if (ch === ';' && depth === 0) {
			rules.push(css.slice(start, i + 1).trim());
			start = i + 1;
		}
	}
	const rest = css.slice(start).trim();
	return rest ? [...rules, rest] : rules;
}

function problems(svelte) {
	const out = [];
	for (const [, attrs, css] of svelte.matchAll(STYLE)) {
		const rules = topLevel(css);
		if (attrs.trim()) out.push(`<style${attrs}> has attributes`);
		if (rules.length !== 1 || !/^@layer\s+components\s*\{/.test(rules[0])) {
			out.push('rules outside `@layer components { … }`');
		}
	}
	return out;
}

function svelteFiles(dir) {
	return readdirSync(dir).flatMap((name) => {
		const path = join(dir, name);
		if (statSync(path).isDirectory()) return svelteFiles(path);
		return name.endsWith('.svelte') ? [path] : [];
	});
}

// The check itself catches what it should.
const selfTest = [
	['<style>\n\t/* note */\n\t@layer components {\n\t\t.a { color: red; }\n\t\t@media (x) { .b { top: 0 } }\n\t}\n</style>', false],
	['<style>\n\t.a { color: red; }\n</style>', true],
	['<style>\n\t@layer components { .a { top: 0 } }\n\t.b { top: 0 }\n</style>', true],
	['<style>\n\t:global(body) { margin: 0 }\n</style>', true],
	["<style lang='scss'>\n\t@layer components { .a { top: 0 } }\n</style>", true],
	['<p>no styles here</p>', false]
];
for (const [text, bad] of selfTest) {
	if ((problems(text).length > 0) !== bad) {
		console.error(`check-style-layers: self-test failed for ${JSON.stringify(text)}`);
		process.exit(1);
	}
}

const bad = {};
let styled = 0;
for (const path of svelteFiles(SRC).sort()) {
	const text = readFileSync(path, 'utf8');
	if (text.includes('<style')) styled++;
	const found = problems(text);
	if (found.length) bad[relative(ROOT, path)] = found;
}
let failed = false;
if (!styled) {
	console.error('check-style-layers: found no component styles; is the path right?');
	failed = true;
}
if (Object.keys(bad).length) {
	console.error(
		"Put each <style> block's rules inside `@layer components { … }` " +
			"(docs/operating/theming.md, 'Writing styles inside the app'):"
	);
	for (const [file, found] of Object.entries(bad)) console.error(`  ${file}: ${found.join('; ')}`);
	failed = true;
}
if (!readFileSync(join(SRC, 'app.html'), 'utf8').includes(LAYER_ORDER)) {
	console.error(`check-style-layers: src/app.html must declare "${LAYER_ORDER}" before any stylesheet`);
	failed = true;
}
if (failed) process.exit(1);
console.log(`check-style-layers: ${styled} component styles, all in @layer components`);
